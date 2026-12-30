"""Wikipedia search provider (MediaWiki Action API, no key required)."""

from __future__ import annotations

from urllib.parse import quote

import httpx

from ..config import ProviderConfig
from ..models import SearchResult
from ..util import strip_tags
from .base import Provider, ProviderContext, ProviderError


class WikipediaProvider(Provider):
    default_enabled = True

    def __init__(self, lang: str = "ja"):
        self.default_lang = lang
        self.id = f"wikipedia-{lang}"
        if lang == "ja":
            self.name = "Wikipedia (日本語)"
        elif lang == "en":
            self.name = "Wikipedia (English)"
        else:
            self.name = f"Wikipedia ({lang})"
        self.description = f"{lang}.wikipedia.org の記事検索（APIキー不要）"

    async def search(
        self, query: str, limit: int, cfg: ProviderConfig, ctx: ProviderContext
    ) -> list[SearchResult]:
        lang = (cfg.lang or self.default_lang).strip() or self.default_lang
        api_url = f"https://{lang}.wikipedia.org/w/api.php"
        params = {
            "action": "query",
            "list": "search",
            "srsearch": query,
            "srlimit": max(1, min(limit, 50)),
            "srprop": "snippet|timestamp|wordcount",
            "format": "json",
            "utf8": 1,
        }
        try:
            resp = await ctx.http.get(api_url, params=params, headers={"Accept": "application/json"})
        except httpx.HTTPError as exc:
            raise ProviderError(f"Wikipedia への接続に失敗しました: {exc}") from exc
        if resp.status_code == 429:
            raise ProviderError("Wikipedia にレート制限されました (HTTP 429)。少し待って再試行してください")
        if resp.status_code != 200:
            raise ProviderError(f"Wikipedia が HTTP {resp.status_code} を返しました")
        try:
            data = resp.json()
        except ValueError as exc:
            raise ProviderError("Wikipedia の応答が JSON ではありません") from exc
        if isinstance(data, dict) and data.get("error"):
            err = data["error"]
            raise ProviderError(f"Wikipedia API エラー: {err.get('info') or err.get('code')}")

        hits = ((data.get("query") or {}).get("search") or []) if isinstance(data, dict) else []
        results: list[SearchResult] = []
        for rank, hit in enumerate(hits[:limit]):
            title = str(hit.get("title") or "").strip()
            if not title:
                continue
            pageid = hit.get("pageid")
            page_url = f"https://{lang}.wikipedia.org/wiki/{quote(title.replace(' ', '_'), safe='/@')}"
            snippet = strip_tags(str(hit.get("snippet") or ""))
            results.append(
                self.result(
                    url=page_url,
                    title=title,
                    snippet=snippet or title,
                    rank=rank,
                    local_id=str(pageid) if pageid is not None else None,
                    published_at=str(hit.get("timestamp")) if hit.get("timestamp") else None,
                    meta={
                        "lang": lang,
                        "pageid": pageid,
                        "wordcount": hit.get("wordcount"),
                    },
                )
            )
        return results
