from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from conftest import manual_only_config

from hikari_d.config import ProviderConfig
from hikari_d.core import Core, UnknownSourceError
from hikari_d.providers.base import Provider, ProviderContext, ProviderError
from hikari_d.store import ItemNotFoundError, SourceNotFoundError


class FakeProvider(Provider):
    def __init__(
        self,
        id: str = "fake",
        *,
        items: list[tuple[str, str, float]] | None = None,
        error: Exception | None = None,
        delay: float = 0.0,
        score_override: float | None = None,
    ) -> None:
        self.id = id
        self.name = f"Fake {id}"
        self.description = "fake provider"
        self.default_enabled = True
        self._items = items or []
        self._error = error
        self._delay = delay
        self._score_override = score_override
        self.calls: list[tuple[str, int]] = []

    async def search(
        self, query: str, limit: int, cfg: ProviderConfig, ctx: ProviderContext
    ) -> list[Any]:
        self.calls.append((query, limit))
        if self._delay:
            await asyncio.sleep(self._delay)
        if self._error is not None:
            raise self._error
        results = []
        for rank, (title, url, score) in enumerate(self._items[:limit]):
            results.append(
                self.result(
                    url=url,
                    title=title,
                    snippet=f"snippet for {title}",
                    rank=rank,
                    score=score if self._score_override is None else self._score_override,
                )
            )
        return results


def _fake_core(home: Path, *providers: FakeProvider, cfg=None) -> Core:
    cfg = cfg or manual_only_config()
    for provider in providers:
        cfg.providers[provider.id] = ProviderConfig(enabled=True, limit=5)
    core = Core(home, config=cfg)
    core.providers = {provider.id: provider for provider in providers}
    return core


# ---------------------------------------------------------------------- sources / config
def test_list_sources_and_toggle_persists(core: Core, home: Path) -> None:
    sources = core.list_sources()
    ids = [s.id for s in sources]
    assert ids[:2] == ["manual:glossary", "manual:notes"]
    assert {"wikipedia-ja", "wikipedia-en", "google-news", "brave", "tavily", "searxng"} <= set(ids)

    glossary = next(s for s in sources if s.id == "manual:glossary")
    assert glossary.kind == "manual" and glossary.enabled and glossary.available
    assert glossary.item_count == 2 and glossary.name == "用語集" and glossary.file == "data/glossary.json"

    brave = next(s for s in sources if s.id == "brave")
    assert brave.kind == "web" and not brave.available and not brave.enabled
    assert "APIキー" in (brave.reason or "")

    # toggling a manual source persists to config.json
    core.set_source_enabled("manual:glossary", False)
    saved = json.loads((home / "config.json").read_text(encoding="utf-8"))
    assert saved["manual"]["disabled"] == ["manual:glossary"]
    assert not next(s for s in core.list_sources() if s.id == "manual:glossary").enabled

    core.set_source_enabled("manual:glossary", True)
    assert json.loads((home / "config.json").read_text(encoding="utf-8"))["manual"]["disabled"] == []

    core.set_source_enabled("wikipedia-ja", True)
    saved = json.loads((home / "config.json").read_text(encoding="utf-8"))
    assert saved["providers"]["wikipedia-ja"]["enabled"] is True
    assert next(s for s in core.list_sources() if s.id == "wikipedia-ja").enabled

    with pytest.raises(UnknownSourceError):
        core.set_source_enabled("nope", True)


def test_broken_manual_file_is_reported_not_fatal(core: Core, home: Path) -> None:
    (home / "data" / "broken.json").write_text("{oops", encoding="utf-8")
    broken = next(s for s in core.list_sources() if s.id == "manual:broken")
    assert not broken.available and not broken.enabled
    assert broken.reason and "JSON" in broken.reason

    response = asyncio.run(core.search("MCP"))
    assert response.sources == ["manual:glossary", "manual:notes"]
    assert all(r.source != "manual:broken" for r in response.results)


# ---------------------------------------------------------------------- search
def test_search_uses_enabled_sources_and_include_content(core: Core) -> None:
    response = asyncio.run(core.search("mcp"))
    assert response.sources == ["manual:glossary", "manual:notes"]
    assert [r.id for r in response.results] == [
        "manual:glossary:mcp",
        "manual:glossary:streamable-http",
        "manual:notes:welcome",
    ]
    top = response.results[0]
    assert top.kind == "manual" and top.source_name == "用語集"
    assert top.content is None and "オープンプロトコル" in top.snippet
    assert top.meta["file"] == "data/glossary.json"

    full = asyncio.run(core.search("mcp", include_content=True))
    assert full.results[0].content and "オープンプロトコル" in full.results[0].content

    # disabling a source removes it from the default search set
    core.set_source_enabled("manual:glossary", False)
    only_notes = asyncio.run(core.search("MCP"))
    assert only_notes.sources == ["manual:notes"]
    assert [r.id for r in only_notes.results] == ["manual:notes:welcome"]


def test_search_explicit_sources_and_unknown_source_errors(core: Core) -> None:
    limited = asyncio.run(core.search("MCP", sources=["manual:glossary"], limit=1))
    assert limited.sources == ["manual:glossary"]
    assert len(limited.results) == 1

    # disabled manual source can still be requested explicitly
    core.set_source_enabled("manual:notes", False)
    explicit = asyncio.run(core.search("MCP", sources="manual:glossary,manual:notes"))
    assert explicit.sources == ["manual:glossary", "manual:notes"]

    with pytest.raises(UnknownSourceError) as excinfo:
        asyncio.run(core.search("x", sources=["nope", "brave"]))
    err = excinfo.value
    assert err.unknown == ["nope"]
    # "brave" is available in principle but unusable without an API key;
    # wikipedia-ja is merely disabled in this config, so it stays requestable.
    assert err.unavailable == ["brave"]
    assert "manual:glossary" in err.available and "wikipedia-ja" in err.available
    assert "存在しないソース" in str(err) and "利用できないソース" in str(err)


def test_search_validation_and_no_enabled_sources(home: Path) -> None:
    with pytest.raises(ValueError):
        asyncio.run(Core(home, config=manual_only_config()).search("   "))
    with pytest.raises(ValueError):
        asyncio.run(Core(home, config=manual_only_config()).search("x", limit=0))

    cfg = manual_only_config()
    cfg.manual.disabled = ["manual:glossary", "manual:notes"]
    core = Core(home, config=cfg)
    response = asyncio.run(core.search("mcp"))
    assert response.results == [] and response.sources == []
    assert response.errors[0].source == "*"


def test_provider_results_dedupe_and_manual_wins(home: Path) -> None:
    fake = FakeProvider(
        "fake",
        items=[
            ("Same URL", "https://modelcontextprotocol.io/", 200.0),
            ("Other", "https://other.example/page", 80.0),
        ],
    )
    core = _fake_core(home, fake)
    response = asyncio.run(core.search("MCP"))
    by_id = {r.id: r for r in response.results}
    assert "manual:glossary:mcp" in by_id
    assert by_id["manual:glossary:mcp"].score == 120.0
    assert "fake" in by_id["manual:glossary:mcp"].meta.get("also_from", [])
    web_titles = [r.title for r in response.results if r.kind == "web"]
    assert web_titles == ["Other"]  # the duplicate "Same URL" was merged away
    assert "fake" in response.sources

    # explicit source selection excludes manual data
    only_fake = asyncio.run(core.search("MCP", sources=["fake"]))
    assert only_fake.sources == ["fake"]
    assert [r.title for r in only_fake.results] == ["Same URL", "Other"]
    assert only_fake.results[0].kind == "web"
    assert only_fake.results[0].id.startswith("fake:")


def test_provider_errors_and_timeouts_are_reported_per_source(home: Path) -> None:
    cfg = manual_only_config()
    cfg.timeouts.search_sec = 1.0
    broken = FakeProvider("broken", error=ProviderError("APIキーが無効です"))
    slow = FakeProvider("slow", items=[("Slow", "https://slow.example/", 90.0)], delay=1.5)
    good = FakeProvider("good", items=[("Good", "https://good.example/", 90.0)])
    core = _fake_core(home, broken, slow, good, cfg=cfg)

    response = asyncio.run(core.search("anything"))
    assert [r.title for r in response.results] == ["Good"]
    errors = {e.source: e.message for e in response.errors}
    assert errors["broken"] == "APIキーが無効です"
    assert "タイムアウト" in errors["slow"]
    assert "good" not in errors


def test_provider_cache_memory_and_disk(home: Path) -> None:
    cfg = manual_only_config()
    cfg.cache.enabled = True
    cfg.cache.ttl_sec = 300
    fake = FakeProvider("fake", items=[("Cached", "https://cache.example/", 90.0)])
    core = _fake_core(home, fake, cfg=cfg)

    first = asyncio.run(core.search("hello"))
    assert first.cached is False
    assert len(fake.calls) == 1

    second = asyncio.run(core.search("hello"))
    assert second.cached is True
    assert len(fake.calls) == 1
    assert second.results[0].meta.get("cached") is True
    assert second.results[0].title == "Cached"

    # A new Core on the same home reuses the on-disk cache.
    fake2 = FakeProvider("fake", items=[("Cached", "https://cache.example/", 90.0)])
    core2 = _fake_core(home, fake2, cfg=cfg)
    third = asyncio.run(core2.search("hello"))
    assert third.cached is True
    assert fake2.calls == []

    core2.cache.clear()
    fourth = asyncio.run(core2.search("hello"))
    assert fourth.cached is False
    assert len(fake2.calls) == 1


def test_cache_disabled_always_calls_provider(home: Path) -> None:
    cfg = manual_only_config()
    cfg.cache.enabled = False
    fake = FakeProvider("fake", items=[("Fresh", "https://fresh.example/", 90.0)])
    core = _fake_core(home, fake, cfg=cfg)
    asyncio.run(core.search("x"))
    second = asyncio.run(core.search("x"))
    assert second.cached is False
    assert len(fake.calls) == 2


# ---------------------------------------------------------------------- manual CRUD via Core
def test_item_crud_and_validation(core: Core, home: Path) -> None:
    with pytest.raises(ValueError):
        core.add_item("wikipedia-ja", title="x", content="y")  # provider id is reserved
    with pytest.raises(ValueError):
        core.add_item("notes", title="  ", content="y")
    with pytest.raises(ValueError):
        core.add_item("notes", title="x", content="  ")
    with pytest.raises(ValueError):
        core.add_item("../evil", title="x", content="y")

    item = core.add_item(
        "extra",
        title="Rust Ownership",
        content="Ownership and borrowing rules",
        tags=["rust", "lang"],
        url="https://doc.rust-lang.org/book/",
    )
    assert item.id == "manual:extra:rust-ownership"
    assert item.source == "manual:extra"
    assert (home / "data" / "extra.json").exists()
    extra_source = next(s for s in core.list_sources() if s.id == "manual:extra")
    assert extra_source.item_count == 1 and extra_source.enabled

    assert [i.id for i in core.list_items("extra")] == [item.id]
    assert [i.id for i in core.list_items("manual:extra")] == [item.id]
    assert item.id in [i.id for i in core.list_items()]
    assert core.get_item(item.id).title == "Rust Ownership"
    assert core.get_item("rust-ownership").id == item.id

    kept = core.update_item(item.id, content="Updated body")
    assert kept.content == "Updated body" and kept.url == "https://doc.rust-lang.org/book/"
    cleared = core.update_item(item.id, url="")
    assert cleared.url is None
    tags_changed = core.update_item(item.id, tags=["only"])
    assert tags_changed.tags == ["only"] and tags_changed.url is None

    with pytest.raises(ValueError):
        core.list_items("wikipedia-ja")
    with pytest.raises(SourceNotFoundError):
        core.list_items("manual:does-not-exist")
    with pytest.raises(ItemNotFoundError):
        core.get_item("manual:extra:nope")
    with pytest.raises(ItemNotFoundError):
        core.update_item("manual:extra:nope", content="x")
    with pytest.raises(ItemNotFoundError):
        core.delete_item("manual:extra:nope")

    deleted = core.delete_item(item.id)
    assert deleted.id == item.id
    assert core.list_items("extra") == []


# ---------------------------------------------------------------------- skill
def test_skill_markdown_is_rendered_and_valid(core: Core) -> None:
    markdown = core.skill_markdown()
    assert markdown.startswith("---\nname: hikari-info\n")
    assert "{{" not in markdown and "}}" not in markdown
    assert core.api_base() in markdown
    assert core.mcp_url() in markdown
    frontmatter = markdown.split("---", 2)[1]
    lines = {line.split(":", 1)[0]: line.split(":", 1)[1].strip() for line in frontmatter.strip().splitlines() if ":" in line}
    assert lines["name"] == "hikari-info"
    assert 0 < len(lines["description"]) <= 1024
    assert "<" not in lines["description"] and ">" not in lines["description"]
