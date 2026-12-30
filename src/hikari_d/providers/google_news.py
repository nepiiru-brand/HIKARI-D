"""Google News RSS search provider (no key required)."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import UTC
from email.utils import parsedate_to_datetime

import httpx

from ..config import ProviderConfig
from ..models import SearchResult
from ..util import collapse_ws, short_hash, strip_tags
from .base import Provider, ProviderContext, ProviderError


class GoogleNewsProvider(Provider):
    id = "google-news"
    name = "Google News"
    description = "Google News RSS のニュース検索（APIキー不要）"
    default_enabled = True

    async def search(
        self, query: str, limit: int, cfg: ProviderConfig, ctx: ProviderContext
    ) -> list[SearchResult]:
        params = {
            "q": query,
            "hl": cfg.hl or "ja",
            "gl": cfg.gl or "JP",
            "ceid": cfg.ceid or "JP:ja",
        }
        try:
            resp = await ctx.http.get("https://news.google.com/rss/search", params=params)
        except httpx.HTTPError as exc:
            raise ProviderError(f"Google News への接続に失敗しました: {exc}") from exc
        if resp.status_code == 429:
            raise ProviderError("Google News にレート制限されました (HTTP 429)")
        if resp.status_code != 200:
            raise ProviderError(f"Google News が HTTP {resp.status_code} を返しました")
        try:
            root = ET.fromstring(resp.content)
        except ET.ParseError as exc:
            raise ProviderError("Google News の RSS を解析できませんでした") from exc

        results: list[SearchResult] = []
        for rank, item in enumerate(root.findall("./channel/item")[:limit]):
            title = collapse_ws(item.findtext("title") or "")
            link = (item.findtext("link") or "").strip()
            if not title or not link:
                continue
            source_el = item.find("source")
            publisher = collapse_ws(source_el.text or "") if source_el is not None and source_el.text else ""
            if publisher:
                for sep in (" - ", " — ", " – "):
                    if title.endswith(sep + publisher):
                        title = title[: -(len(publisher) + len(sep))].rstrip()
                        break

            description_html = item.findtext("description") or ""
            description = strip_tags(description_html)
            if description == title or (publisher and description == f"{title} {publisher}"):
                description = ""
            snippet = description or (f"{publisher}" if publisher else title)

            published_at: str | None = None
            pub_raw = item.findtext("pubDate")
            if pub_raw:
                try:
                    dt = parsedate_to_datetime(pub_raw)
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=UTC)
                    published_at = dt.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
                except (TypeError, ValueError):
                    published_at = None

            results.append(
                self.result(
                    url=link,
                    title=title,
                    snippet=snippet,
                    rank=rank,
                    published_at=published_at,
                    local_id=short_hash(link),
                    meta={"publisher": publisher, "feed": f"hl={params['hl']}&gl={params['gl']}&ceid={params['ceid']}"},
                )
            )
        return results
