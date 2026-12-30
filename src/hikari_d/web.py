"""Readable page fetching: local HTML extraction with an optional Jina Reader fallback."""

from __future__ import annotations

import ipaddress
import json
import os
import re
import socket
from urllib.parse import urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup

from . import i18n
from .config import AppConfig
from .models import ReadResult
from .providers.base import USER_AGENT
from .util import collapse_ws, utc_now_iso

MAX_BYTES = 2_000_000
_STRIP_SELECTORS = (
    "script", "style", "noscript", "svg", "template", "iframe", "canvas",
    "nav", "footer", "aside", "form", "header",
    "[role=navigation]", "[role=banner]", "[role=complementary]", "[role=search]",
    ".mw-editsection", ".navbox", ".vertical-navbox", ".catlinks", ".printfooter",
    ".mw-jump-link", ".sistersitebox", ".side-box", ".metadata",
    "#p-lang-btn", ".vector-page-toolbar", ".vector-header-container", ".vector-sitenotice-container",
)
_HTML_TYPES = ("text/html", "application/xhtml+xml")


class FetchError(RuntimeError):
    """A user-presentable page fetch failure."""


def _validate_url(url: str) -> tuple[str, str, int]:
    raw = (url or "").strip()
    if not raw:
        raise FetchError(i18n.t("err_url_empty"))
    try:
        parsed = urlsplit(raw)
        port = parsed.port
    except ValueError as exc:
        raise FetchError(i18n.t("err_url_invalid", exc=exc)) from exc
    if parsed.scheme not in ("http", "https"):
        raise FetchError(i18n.t("err_url_scheme"))
    if not parsed.hostname:
        raise FetchError(i18n.t("err_url_no_host"))
    return parsed.scheme, parsed.hostname, port or (443 if parsed.scheme == "https" else 80)


def _check_public(host: str, port: int) -> None:
    """Best-effort SSRF guard: every resolved address must be globally routable."""
    host_l = host.strip("[]").lower()
    if host_l in ("localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback") or host_l.endswith(".localhost"):
        raise FetchError(i18n.t("err_local_host", host=host))
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise FetchError(i18n.t("err_dns", host=host)) from exc
    if not infos:
        raise FetchError(i18n.t("err_dns", host=host))
    for info in infos:
        ip_text = str(info[4][0]).split("%")[0]
        try:
            addr = ipaddress.ip_address(ip_text)
        except ValueError:
            raise FetchError(i18n.t("err_ip", ip=ip_text)) from None
        if not addr.is_global:
            raise FetchError(i18n.t("err_private_ip", ip=ip_text))


def _decode(raw: bytes, encoding: str | None) -> str:
    for enc in (encoding, "utf-8", "cp932"):
        if not enc:
            continue
        try:
            return raw.decode(enc)
        except (LookupError, UnicodeDecodeError):
            continue
    return raw.decode("utf-8", errors="replace")


def _clean_text(text: str) -> str:
    lines = [line.rstrip() for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    out: list[str] = []
    blank = 0
    for line in lines:
        if line.strip():
            blank = 0
            out.append(line.strip())
        else:
            blank += 1
            if blank <= 1 and out:
                out.append("")
    return "\n".join(out).strip()


def _truncate(text: str, max_chars: int) -> tuple[str, bool]:
    if len(text) <= max_chars:
        return text, False
    suffix = "\n…[truncated]"
    return text[: max(0, max_chars - len(suffix))].rstrip() + suffix, True


def _html_to_text(raw: bytes) -> tuple[str | None, str]:
    soup = BeautifulSoup(raw, "html.parser")
    title: str | None = None
    if soup.title and soup.title.get_text(strip=True):
        title = collapse_ws(soup.title.get_text(" "))
    for selector in _STRIP_SELECTORS:
        for tag in soup.select(selector):
            tag.decompose()
    root = None
    for selector in ("article", "#mw-content-text", "main", "[role=main]"):
        root = soup.select_one(selector)
        if root is not None:
            break
    if root is None:
        root = soup.body or soup
    if not title:
        h1 = soup.find("h1")
        if h1 and h1.get_text(strip=True):
            title = collapse_ws(h1.get_text(" "))
    return title, _clean_text(root.get_text("\n"))


def _extract_body(content_type: str, raw: bytes, encoding: str | None) -> tuple[str | None, str]:
    ctype = (content_type or "").lower()
    if any(t in ctype for t in _HTML_TYPES) or (not ctype and raw.lstrip()[:15].lower().startswith((b"<!doctype", b"<html"))):
        return _html_to_text(raw)
    text = _decode(raw, encoding)
    if "json" in ctype:
        try:
            text = json.dumps(json.loads(text), ensure_ascii=False, indent=2)
        except ValueError:
            pass
    return None, _clean_text(text)


async def _fetch_local(url: str, cfg: AppConfig, check_private: bool) -> ReadResult:
    max_chars = cfg.fetch.max_chars
    timeout = httpx.Timeout(cfg.timeouts.fetch_sec)
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/json,text/plain;q=0.9,*/*;q=0.5",
        "Accept-Language": "ja,en;q=0.8",
    }
    current = url
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False, headers=headers) as client:
        for _ in range(6):
            _, host, port = _validate_url(current)
            if check_private:
                _check_public(host, port)
            try:
                async with client.stream("GET", current) as resp:
                    if resp.status_code in (301, 302, 303, 307, 308) and resp.headers.get("location"):
                        current = urljoin(current, resp.headers["location"])
                        continue
                    if resp.status_code >= 400:
                        raise FetchError(
                            i18n.t("err_http_status", status=resp.status_code, reason=resp.reason_phrase or "").strip()
                        )
                    ctype = resp.headers.get("content-type", "")
                    ctype_l = ctype.lower()
                    if ctype_l and not any(
                        t in ctype_l for t in ("text/", "html", "xml", "json", "markdown")
                    ):
                        raise FetchError(i18n.t("err_content_type", ctype=ctype))
                    chunks: list[bytes] = []
                    total = 0
                    too_big = False
                    async for chunk in resp.aiter_bytes():
                        chunks.append(chunk)
                        total += len(chunk)
                        if total >= MAX_BYTES:
                            too_big = True
                            break
                    raw = b"".join(chunks)
                    if too_big:
                        raw = raw[:MAX_BYTES]
                    encoding = resp.encoding
                    final_url = str(resp.url)
            except httpx.HTTPError as exc:
                raise FetchError(i18n.t("err_fetch_failed", exc=exc)) from exc

            title, text = _extract_body(ctype, raw, encoding)
            content, truncated = _truncate(text, max_chars)
            if too_big:
                truncated = True
            return ReadResult(
                url=url,
                final_url=final_url,
                title=title,
                content=content,
                content_type=ctype or None,
                truncated=truncated,
                engine="local",
                fetched_at=utc_now_iso(),
            )
    raise FetchError(i18n.t("err_too_many_redirects"))


async def _fetch_jina(url: str, cfg: AppConfig) -> ReadResult:
    endpoint = (cfg.fetch.jina_endpoint or "https://r.jina.ai/").rstrip("/") + "/" + url
    headers = {"User-Agent": USER_AGENT, "Accept": "text/plain"}
    key = (os.environ.get("HIKARI_JINA_API_KEY") or "").strip() or (cfg.fetch.jina_api_key or "").strip()
    if key:
        headers["Authorization"] = f"Bearer {key}"
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(cfg.timeouts.fetch_sec), follow_redirects=True) as client:
            resp = await client.get(endpoint, headers=headers)
    except httpx.HTTPError as exc:
        raise FetchError(i18n.t("err_jina_connect", exc=exc)) from exc
    if resp.status_code == 401:
        raise FetchError(i18n.t("err_jina_key"))
    if resp.status_code == 429:
        raise FetchError(i18n.t("err_jina_rate"))
    if resp.status_code != 200:
        raise FetchError(i18n.t("err_jina_status", code=resp.status_code))

    try:
        title, final_url, content, truncated = parse_jina_text(resp.text, url, cfg.fetch.max_chars)
    except FetchError as exc:
        raise FetchError(i18n.t("err_jina_error", exc=exc)) from exc
    return ReadResult(
        url=url,
        final_url=final_url,
        title=title,
        content=content,
        content_type="text/markdown",
        truncated=truncated,
        engine="jina",
        fetched_at=utc_now_iso(),
    )


def parse_jina_text(text: str, url: str, max_chars: int) -> tuple[str | None, str, str, bool]:
    """Parse a Jina Reader response into (title, final_url, content, truncated)."""
    text = (text or "").strip()
    title: str | None = None
    final_url = url
    body = text
    match = re.match(r"^(?P<head>(?:[A-Za-z][A-Za-z ]*:.*\n)+\s*\n)?Markdown Content:\s*\n?(?P<body>.*)$", text, re.DOTALL)
    if match:
        for line in (match.group("head") or "").splitlines():
            if line.startswith("Title:"):
                title = collapse_ws(line[len("Title:") :]) or None
            elif line.startswith("URL Source:"):
                final_url = line[len("URL Source:") :].strip() or url
        body = match.group("body").strip()
    content, truncated = _truncate(_clean_text(body), max_chars)
    if not content:
        raise FetchError(i18n.t("err_empty_body"))
    return title, final_url, content, truncated


async def fetch_readable(url: str, cfg: AppConfig) -> ReadResult:
    """Fetch ``url`` and return readable text. Respects ``cfg.fetch.reader`` (auto|local|jina)."""
    _, host, port = _validate_url(url)
    if not cfg.fetch.allow_private:
        _check_public(host, port)
    reader = (cfg.fetch.reader or "auto").strip().lower()
    if reader == "jina":
        return await _fetch_jina(url, cfg)
    if reader == "local":
        return await _fetch_local(url, cfg, check_private=not cfg.fetch.allow_private)

    local_result: ReadResult | None = None
    local_error: FetchError | None = None
    try:
        local_result = await _fetch_local(url, cfg, check_private=not cfg.fetch.allow_private)
    except FetchError as exc:
        local_error = exc
    if local_result is not None and len(local_result.content) >= 80:
        return local_result
    # Fall back to Jina Reader for short/JS-heavy pages or failed local fetches.
    jina_error: FetchError | None = None
    if cfg.fetch.allow_private and not _is_public_host(host, port):
        # Never send private URLs to an external reader.
        if local_result is not None:
            return local_result
        raise local_error or FetchError(i18n.t("err_no_body"))
    try:
        return await _fetch_jina(url, cfg)
    except FetchError as exc:
        jina_error = exc
    if local_result is not None:
        return local_result
    raise FetchError(
        i18n.t("err_no_body_both", local=local_error, jina=jina_error)
    )


def _is_public_host(host: str, port: int) -> bool:
    try:
        _check_public(host, port)
        return True
    except FetchError:
        return False
