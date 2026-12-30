from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from hikari_d.config import ProviderConfig, default_config
from hikari_d.providers import ProviderContext, ProviderError, providers, resolve_secret
from hikari_d.providers.brave import BraveProvider
from hikari_d.providers.google_news import GoogleNewsProvider
from hikari_d.providers.searxng import SearxngProvider
from hikari_d.providers.tavily import TavilyProvider
from hikari_d.providers.wikipedia import WikipediaProvider


async def _call(
    provider: Any,
    query: str,
    limit: int,
    cfg: ProviderConfig,
    handler: Callable[[httpx.Request], httpx.Response],
) -> list[Any]:
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        return await provider.search(query, limit, cfg, ProviderContext(http=client))


def _provider_cfg(pid: str, **overrides: Any) -> ProviderConfig:
    return default_config().providers[pid].model_copy(update=overrides)


# ---------------------------------------------------------------------- registry
def test_registry_ids_and_availability(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("HIKARI_BRAVE_API_KEY", "HIKARI_TAVILY_API_KEY", "HIKARI_SEARXNG_URL"):
        monkeypatch.delenv(name, raising=False)
    registry = providers()
    assert list(registry) == [
        "wikipedia-ja",
        "wikipedia-en",
        "google-news",
        "brave",
        "tavily",
        "searxng",
    ]
    assert registry["wikipedia-ja"].name == "Wikipedia (日本語)"
    assert registry["wikipedia-en"].name == "Wikipedia (English)"
    assert registry["google-news"].name == "Google News"

    assert registry["brave"].available(ProviderConfig())[0] is False
    assert registry["tavily"].available(ProviderConfig())[0] is False
    assert registry["searxng"].available(ProviderConfig())[0] is False
    assert registry["wikipedia-ja"].available(ProviderConfig())[0] is True

    assert registry["brave"].available(ProviderConfig(api_key="k"))[0] is True
    assert registry["tavily"].available(ProviderConfig(api_key="k"))[0] is True
    assert registry["searxng"].available(ProviderConfig(base_url="ftp://x"))[0] is False
    assert registry["searxng"].available(ProviderConfig(base_url="https://searx.example"))[0] is True

    monkeypatch.setenv("HIKARI_BRAVE_API_KEY", "from-env")
    monkeypatch.setenv("HIKARI_SEARXNG_URL", "https://env.example")
    assert resolve_secret(ProviderConfig(api_key="from-config"), "HIKARI_BRAVE_API_KEY") == "from-env"
    assert registry["brave"].available(ProviderConfig())[0] is True
    assert registry["searxng"].available(ProviderConfig())[0] is True


# ---------------------------------------------------------------------- wikipedia
def test_wikipedia_parses_search_results() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "ja.wikipedia.org"
        assert request.url.path == "/w/api.php"
        assert request.url.params["srsearch"] == "MCP"
        assert request.url.params["srlimit"] == "2"
        assert request.url.params["format"] == "json"
        return httpx.Response(
            200,
            json={
                "query": {
                    "search": [
                        {
                            "title": "Model Context Protocol",
                            "pageid": 123,
                            "snippet": '<span class="searchmatch">MCP</span> は &quot;オープン&quot; な規格',
                            "timestamp": "2026-01-02T03:04:05Z",
                            "wordcount": 42,
                        },
                        {"title": "C++", "pageid": 9, "snippet": "C++ &amp; stuff"},
                    ]
                }
            },
        )

    provider = WikipediaProvider("ja")
    results = asyncio.run(_call(provider, "MCP", 2, _provider_cfg("wikipedia-ja"), handler))
    assert len(results) == 2
    first = results[0]
    assert first.id == "wikipedia-ja:123"
    assert first.source == "wikipedia-ja" and first.source_name == "Wikipedia (日本語)"
    assert first.kind == "web"
    assert first.url == "https://ja.wikipedia.org/wiki/Model_Context_Protocol"
    assert first.snippet == 'MCP は "オープン" な規格'
    assert first.published_at == "2026-01-02T03:04:05Z"
    assert first.meta == {"lang": "ja", "pageid": 123, "wordcount": 42}
    assert first.score == 95.0
    assert results[1].url == "https://ja.wikipedia.org/wiki/C%2B%2B"
    assert results[1].score == 87.0


def test_wikipedia_uses_configured_lang_and_reports_errors() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.host)
        return httpx.Response(200, json={"query": {"search": []}})

    provider = WikipediaProvider("ja")
    asyncio.run(
        _call(provider, "x", 3, _provider_cfg("wikipedia-ja", lang="en"), handler)
    )
    assert seen == ["en.wikipedia.org"]

    def failing(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="oops")

    with pytest.raises(ProviderError, match="HTTP 500"):
        asyncio.run(_call(provider, "x", 3, _provider_cfg("wikipedia-ja"), failing))

    def api_error(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"error": {"code": "bad", "info": "bad language"}})

    with pytest.raises(ProviderError, match="bad language"):
        asyncio.run(_call(provider, "x", 3, _provider_cfg("wikipedia-ja"), api_error))


# ---------------------------------------------------------------------- google news
def test_google_news_parses_rss() -> None:
    xml = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel><title>news</title>
      <item>
        <title>Headline One - Example News</title>
        <link>https://news.google.com/rss/articles/abc</link>
        <pubDate>Mon, 28 Dec 2026 02:37:53 GMT</pubDate>
        <description>&lt;a href="https://news.google.com/rss/articles/abc"&gt;Headline One&lt;/a&gt;&amp;nbsp;&amp;nbsp;&lt;font&gt;Example News&lt;/font&gt;</description>
        <source url="https://example.com">Example News</source>
      </item>
      <item>
        <title>Headline Two — Other Publisher</title>
        <link>https://news.google.com/rss/articles/def</link>
        <pubDate>not a date</pubDate>
        <description>Second description</description>
        <source url="https://other.example">Other Publisher</source>
      </item>
    </channel></rss>""".encode()

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "news.google.com"
        assert request.url.path == "/rss/search"
        assert request.url.params["q"] == "MCP"
        assert request.url.params["hl"] == "ja"
        assert request.url.params["gl"] == "JP"
        assert request.url.params["ceid"] == "JP:ja"
        return httpx.Response(200, content=xml, headers={"content-type": "application/xml"})

    provider = GoogleNewsProvider()
    results = asyncio.run(_call(provider, "MCP", 5, _provider_cfg("google-news"), handler))
    assert len(results) == 2
    first, second = results
    assert first.id.startswith("google-news:") and len(first.id) == len("google-news:") + 12
    assert first.title == "Headline One"
    assert first.url == "https://news.google.com/rss/articles/abc"
    assert first.meta["publisher"] == "Example News"
    assert first.published_at == "2026-12-28T02:37:53Z"
    assert "Example News" in first.snippet
    assert second.title == "Headline Two"
    assert second.meta["publisher"] == "Other Publisher"
    assert second.snippet == "Second description"
    assert second.published_at is None


# ---------------------------------------------------------------------- brave
def test_brave_parses_results_and_sends_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HIKARI_BRAVE_API_KEY", raising=False)

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "api.search.brave.com"
        assert request.url.path == "/res/v1/web/search"
        assert request.headers["X-Subscription-Token"] == "secret-key"
        assert request.url.params["q"] == "MCP"
        assert request.url.params["count"] == "3"
        assert request.url.params["text_decorations"] == "false"
        assert request.url.params["search_lang"] == "jp"
        return httpx.Response(
            200,
            json={
                "web": {
                    "results": [
                        {
                            "title": "Brave Result",
                            "url": "https://brave.example/a",
                            "description": "A <strong>snippet</strong>",
                            "age": "2 days ago",
                        }
                    ]
                }
            },
        )

    provider = BraveProvider()
    cfg = ProviderConfig(enabled=True, api_key="secret-key", search_lang="jp", country="JP")
    results = asyncio.run(_call(provider, "MCP", 3, cfg, handler))
    assert len(results) == 1
    assert results[0].id.startswith("brave:")
    assert results[0].url == "https://brave.example/a"
    assert results[0].snippet == "A snippet"
    assert results[0].meta["age"] == "2 days ago"


def test_brave_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HIKARI_BRAVE_API_KEY", raising=False)
    provider = BraveProvider()
    cfg = ProviderConfig(enabled=True, api_key="bad")

    def unauthorized(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": "unauthorized"})

    with pytest.raises(ProviderError, match="APIキーが無効"):
        asyncio.run(_call(provider, "x", 3, cfg, unauthorized))

    def rate_limited(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, text="slow down")

    with pytest.raises(ProviderError, match="レート制限"):
        asyncio.run(_call(provider, "x", 3, cfg, rate_limited))

    with pytest.raises(ProviderError, match="設定されていません"):
        asyncio.run(_call(provider, "x", 3, ProviderConfig(), unauthorized))


# ---------------------------------------------------------------------- tavily
def test_tavily_parses_results_and_sends_bearer(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HIKARI_TAVILY_API_KEY", raising=False)

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url.host == "api.tavily.com"
        assert request.url.path == "/search"
        assert request.headers["Authorization"] == "Bearer tvly-test"
        body = json.loads(request.content)
        assert body["query"] == "MCP"
        assert body["max_results"] == 4
        assert body["search_depth"] == "basic"
        assert body["include_answer"] is False
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "title": "Tavily Hit",
                        "url": "https://tavily.example/1",
                        "content": "Long content about MCP",
                        "score": 0.8,
                        "published_date": "Mon, 28 Dec 2026 00:00:00 GMT",
                    }
                ]
            },
        )

    provider = TavilyProvider()
    cfg = ProviderConfig(enabled=True, api_key="tvly-test")
    results = asyncio.run(_call(provider, "MCP", 4, cfg, handler))
    assert len(results) == 1
    hit = results[0]
    assert hit.id.startswith("tavily:")
    assert hit.title == "Tavily Hit" and hit.url == "https://tavily.example/1"
    assert hit.score == pytest.approx(60.0 + 35.0 * 0.8)
    assert hit.content == "Long content about MCP"
    assert hit.published_at == "Mon, 28 Dec 2026 00:00:00 GMT"
    assert hit.meta["provider_score"] == 0.8


def test_tavily_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HIKARI_TAVILY_API_KEY", raising=False)
    provider = TavilyProvider()
    cfg = ProviderConfig(enabled=True, api_key="tvly-bad")

    for status, words in ((401, "APIキーが無効"), (429, "レート制限"), (432, "利用上限")):
        def handler(request: httpx.Request, status: int = status) -> httpx.Response:
            return httpx.Response(status, json={"detail": {"error": "x"}})

        with pytest.raises(ProviderError, match=words):
            asyncio.run(_call(provider, "x", 3, cfg, handler))

    with pytest.raises(ProviderError, match="設定されていません"):
        asyncio.run(_call(provider, "x", 3, ProviderConfig(), lambda request: httpx.Response(200)))


# ---------------------------------------------------------------------- searxng
def test_searxng_parses_results(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HIKARI_SEARXNG_URL", raising=False)

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "searx.example"
        assert request.url.path == "/search"
        assert request.url.params["q"] == "MCP"
        assert request.url.params["format"] == "json"
        assert request.url.params["language"] == "ja"
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "title": "SearX Hit",
                        "url": "https://searx-hit.example/",
                        "content": "<b>snippet</b> text",
                        "engine": "duckduckgo",
                        "publishedDate": "2026-12-01T00:00:00",
                    }
                ]
            },
        )

    provider = SearxngProvider()
    cfg = ProviderConfig(enabled=True, base_url="https://searx.example/", lang="ja")
    results = asyncio.run(_call(provider, "MCP", 3, cfg, handler))
    assert len(results) == 1
    hit = results[0]
    assert hit.id.startswith("searxng:")
    assert hit.title == "SearX Hit" and hit.url == "https://searx-hit.example/"
    assert hit.snippet == "snippet text"
    assert hit.published_at == "2026-12-01T00:00:00"
    assert hit.meta["engine"] == "duckduckgo"


def test_searxng_403_explains_json_format(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HIKARI_SEARXNG_URL", raising=False)
    provider = SearxngProvider()
    cfg = ProviderConfig(enabled=True, base_url="https://searx.example")
    with pytest.raises(ProviderError, match="JSON 形式"):
        asyncio.run(
            _call(provider, "x", 3, cfg, lambda request: httpx.Response(403, text="forbidden"))
        )

    monkeypatch.setenv("HIKARI_SEARXNG_URL", "https://env-searx.example")
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.host)
        return httpx.Response(200, json={"results": []})

    asyncio.run(_call(provider, "x", 3, cfg, handler))
    assert seen == ["env-searx.example"]
