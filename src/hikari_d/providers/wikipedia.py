"""Wikipedia search provider (MediaWiki Action API, no key required)."""

from __future__ import annotations

from urllib.parse import quote

import httpx

from .. import i18n
from ..config import ProviderConfig
from ..models import SearchResult
from ..util import strip_tags
from .base import Provider, ProviderContext, ProviderError


class WikipediaProvider(Provider):
    default_enabled = True

    def __init__(self, lang: str = "ja"):
        self.default_lang = lang
        self.id = f"wikipedia-{lang}"

    @property
    def name(self) -> str:
        if self.default_lang == "ja":
            return i18n.t("wp_name_ja")
        if self.default_lang == "en":
            return "Wikipedia (English)"
        return f"Wikipedia ({self.default_lang})"

    @property
    def description(self) -> str:
        return i18n.t("wp_desc", lang=self.default_lang)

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
            raise ProviderError(i18n.t("wp_connect", exc=exc)) from exc
        if resp.status_code == 429:
            raise ProviderError(i18n.t("wp_rate"))
        if resp.status_code != 200:
            raise ProviderError(i18n.t("wp_status", code=resp.status_code))
        try:
            data = resp.json()
        except ValueError as exc:
            raise ProviderError(i18n.t("wp_not_json")) from exc
        if isinstance(data, dict) and data.get("error"):
            err = data["error"]
            raise ProviderError(i18n.t("wp_api_error", err=err.get("info") or err.get("code")))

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
