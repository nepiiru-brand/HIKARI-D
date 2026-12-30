from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from conftest import manual_only_config

from hikari_d import web
from hikari_d.models import ReadResult
from hikari_d.web import FetchError, fetch_readable, parse_jina_text

PAGE_HTML = """<!doctype html>
<html><head><title>Test Page</title><script>console.log("SECRET_SCRIPT")</script></head>
<body>
<header>HEADER_TEXT</header>
<nav>NAVIGATION_TEXT</nav>
<main>
  <h1>Heading One</h1>
  <p>Main article text about MCP and knowledge hubs.</p>
  <p>Second paragraph with more details.</p>
</main>
<footer>FOOTER_TEXT</footer>
</body></html>"""


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        pass

    def _send(self, status: int, content_type: str, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if self.path == "/page":
            self._send(200, "text/html; charset=utf-8", PAGE_HTML.encode("utf-8"))
        elif self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "/page")
            self.end_headers()
        elif self.path == "/plain":
            self._send(200, "text/plain; charset=utf-8", "hello プレーンテキスト\n".encode())
        elif self.path == "/json":
            self._send(200, "application/json", json.dumps({"b": 1, "a": "日本語"}).encode("utf-8"))
        elif self.path == "/big":
            body = "<html><head><title>Big</title></head><body><p>" + ("word " * 400) + "</p></body></html>"
            self._send(200, "text/html; charset=utf-8", body.encode("utf-8"))
        elif self.path == "/short":
            self._send(200, "text/html; charset=utf-8", b"<html><head><title>Short</title></head><body><p>tiny</p></body></html>")
        elif self.path == "/binary":
            self._send(200, "application/octet-stream", b"\x00\x01\x02\x03")
        else:
            self._send(404, "text/plain", b"missing")


@pytest.fixture
def server() -> Iterator[str]:
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}"
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=3)


def _cfg(**fetch_overrides: object):
    cfg = manual_only_config()
    cfg.fetch.allow_private = True
    cfg.fetch.reader = "local"
    cfg.timeouts.fetch_sec = 5.0
    for key, value in fetch_overrides.items():
        setattr(cfg.fetch, key, value)
    return cfg


def test_local_html_extraction(server: str) -> None:
    result = asyncio.run(fetch_readable(f"{server}/page", _cfg()))
    assert result.engine == "local"
    assert result.title == "Test Page"
    assert result.final_url == f"{server}/page"
    assert "Main article text about MCP" in result.content
    assert "Second paragraph" in result.content
    for excluded in ("SECRET_SCRIPT", "HEADER_TEXT", "NAVIGATION_TEXT", "FOOTER_TEXT"):
        assert excluded not in result.content
    assert result.truncated is False
    assert result.fetched_at.endswith("Z")
    assert "text/html" in (result.content_type or "")


def test_redirect_plain_json_and_truncation(server: str) -> None:
    redirected = asyncio.run(fetch_readable(f"{server}/redirect", _cfg()))
    assert redirected.final_url == f"{server}/page"
    assert "Main article text" in redirected.content

    plain = asyncio.run(fetch_readable(f"{server}/plain", _cfg()))
    assert plain.title is None
    assert "hello プレーンテキスト" in plain.content

    as_json = asyncio.run(fetch_readable(f"{server}/json", _cfg()))
    assert '"a": "日本語"' in as_json.content
    assert "\n" in as_json.content  # pretty printed

    truncated = asyncio.run(fetch_readable(f"{server}/big", _cfg(max_chars=220)))
    assert truncated.truncated is True
    assert len(truncated.content) <= 220
    assert truncated.content.endswith("[truncated]")


def test_fetch_errors(server: str) -> None:
    with pytest.raises(FetchError, match="HTTP 404"):
        asyncio.run(fetch_readable(f"{server}/missing", _cfg()))
    with pytest.raises(FetchError, match="Content-Type"):
        asyncio.run(fetch_readable(f"{server}/binary", _cfg()))
    with pytest.raises(FetchError, match="http:// または https://"):
        asyncio.run(fetch_readable("ftp://example.com/x", _cfg()))
    with pytest.raises(FetchError, match="URL が空"):
        asyncio.run(fetch_readable("   ", _cfg()))


def test_private_address_guard(server: str) -> None:
    cfg = _cfg()
    cfg.fetch.allow_private = False
    with pytest.raises(FetchError, match="ローカル/プライベート"):
        asyncio.run(fetch_readable(f"{server}/page", cfg))
    with pytest.raises(FetchError, match="ローカルアドレス"):
        asyncio.run(fetch_readable("http://localhost:9/page", cfg))
    with pytest.raises(FetchError, match="ローカル/プライベート"):
        asyncio.run(fetch_readable("http://[::1]:9/page", cfg))


def test_parse_jina_text() -> None:
    text = (
        "Title: Example Domain\n\n"
        "URL Source: https://example.com/final\n\n"
        "Published Time: Thu, 24 Dec 2026 19:13:32 GMT\n\n"
        "Markdown Content:\n"
        "This is the body.\n\nSecond paragraph.\n"
    )
    title, final_url, content, truncated = parse_jina_text(text, "https://example.com", 1000)
    assert title == "Example Domain"
    assert final_url == "https://example.com/final"
    assert content == "This is the body.\n\nSecond paragraph."
    assert truncated is False

    # without headers the whole text is the body
    title, final_url, content, _ = parse_jina_text("Just text", "https://x.example", 100)
    assert title is None and final_url == "https://x.example" and content == "Just text"

    _, _, truncated_content, truncated_flag = parse_jina_text("x" * 500, "https://x.example", 200)
    assert truncated_flag is True and len(truncated_content) <= 200

    with pytest.raises(FetchError):
        parse_jina_text("   ", "https://x.example", 100)


def _result(content: str, engine: str = "local") -> ReadResult:
    return ReadResult(
        url="https://example.test/x",
        final_url="https://example.test/x",
        title="T",
        content=content,
        engine=engine,
        fetched_at="2026-01-01T00:00:00Z",
    )


def test_auto_reader_falls_back_to_jina(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = _cfg(reader="auto")
    monkeypatch.setattr(web, "_validate_url", lambda url: ("https", "example.test", 443))
    monkeypatch.setattr(web, "_check_public", lambda host, port: None)
    monkeypatch.setattr(web, "_is_public_host", lambda host, port: True)

    calls: list[str] = []

    async def short_local(url: str, cfg: object, check_private: bool) -> ReadResult:
        calls.append("local")
        return _result("tiny")

    async def jina(url: str, cfg: object) -> ReadResult:
        calls.append("jina")
        return _result("full jina body " * 10, engine="jina")

    monkeypatch.setattr(web, "_fetch_local", short_local)
    monkeypatch.setattr(web, "_fetch_jina", jina)
    result = asyncio.run(fetch_readable("https://example.test/x", cfg))
    assert result.engine == "jina" and calls == ["local", "jina"]

    # long local content is used directly; Jina is not called
    calls.clear()

    async def long_local(url: str, cfg: object, check_private: bool) -> ReadResult:
        calls.append("local")
        return _result("x" * 200)

    monkeypatch.setattr(web, "_fetch_local", long_local)
    result = asyncio.run(fetch_readable("https://example.test/x", cfg))
    assert result.engine == "local" and calls == ["local"]

    # local failure -> Jina succeeds
    calls.clear()

    async def failing_local(url: str, cfg: object, check_private: bool) -> ReadResult:
        calls.append("local")
        raise FetchError("HTTP 403")

    monkeypatch.setattr(web, "_fetch_local", failing_local)
    result = asyncio.run(fetch_readable("https://example.test/x", cfg))
    assert result.engine == "jina" and calls == ["local", "jina"]

    # both fail -> FetchError mentions both causes
    async def failing_jina(url: str, cfg: object) -> ReadResult:
        raise FetchError("HTTP 429")

    monkeypatch.setattr(web, "_fetch_jina", failing_jina)
    with pytest.raises(FetchError, match="local: HTTP 403; jina: HTTP 429"):
        asyncio.run(fetch_readable("https://example.test/x", cfg))


def test_auto_reader_short_local_kept_when_jina_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = _cfg(reader="auto")
    monkeypatch.setattr(web, "_validate_url", lambda url: ("https", "example.test", 443))
    monkeypatch.setattr(web, "_check_public", lambda host, port: None)
    monkeypatch.setattr(web, "_is_public_host", lambda host, port: True)

    async def short_local(url: str, cfg: object, check_private: bool) -> ReadResult:
        return _result("tiny")

    async def failing_jina(url: str, cfg: object) -> ReadResult:
        raise FetchError("HTTP 429")

    monkeypatch.setattr(web, "_fetch_local", short_local)
    monkeypatch.setattr(web, "_fetch_jina", failing_jina)
    result = asyncio.run(fetch_readable("https://example.test/x", cfg))
    assert result.engine == "local" and result.content == "tiny"
