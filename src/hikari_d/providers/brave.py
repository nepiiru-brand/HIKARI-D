"""Brave Search API provider (requires an API key)."""

from __future__ import annotations

import httpx

from .. import i18n
from ..config import ProviderConfig
from ..models import SearchResult
from ..util import strip_tags
from .base import Provider, ProviderContext, ProviderError, resolve_secret


class BraveProvider(Provider):
    id = "brave"
    name = "Brave Search"
    default_enabled = False
    env_key = "HIKARI_BRAVE_API_KEY"

    @property
    def description(self) -> str:
        return i18n.t("brave_desc")

    def available(self, cfg: ProviderConfig) -> tuple[bool, str | None]:
        if not resolve_secret(cfg, self.env_key):
            return False, i18n.t("brave_avail")
        return True, None

    async def search(
        self, query: str, limit: int, cfg: ProviderConfig, ctx: ProviderContext
    ) -> list[SearchResult]:
        key = resolve_secret(cfg, self.env_key)
        if not key:
            raise ProviderError(i18n.t("brave_no_key"))
        params: dict[str, object] = {
            "q": query,
            "count": max(1, min(limit, 20)),
            "text_decorations": "false",
            "extra_snippets": "false",
        }
        if cfg.search_lang:
            params["search_lang"] = cfg.search_lang
        if cfg.country:
            params["country"] = cfg.country
        headers = {"Accept": "application/json", "X-Subscription-Token": key}
        try:
            resp = await ctx.http.get(
                "https://api.search.brave.com/res/v1/web/search", params=params, headers=headers
            )
        except httpx.HTTPError as exc:
            raise ProviderError(i18n.t("brave_connect", exc=exc)) from exc
        if resp.status_code in (401, 403):
            raise ProviderError(i18n.t("brave_auth", code=resp.status_code))
        if resp.status_code == 429:
            raise ProviderError(i18n.t("brave_rate"))
        if resp.status_code != 200:
            raise ProviderError(i18n.t("brave_status", code=resp.status_code))
        try:
            data = resp.json()
        except ValueError as exc:
            raise ProviderError(i18n.t("brave_not_json")) from exc

        items = ((data.get("web") or {}).get("results") or []) if isinstance(data, dict) else []
        results: list[SearchResult] = []
        for rank, item in enumerate(items[:limit]):
            url = str(item.get("url") or "").strip()
            title = str(item.get("title") or "").strip()
            if not url:
                continue
            description = strip_tags(str(item.get("description") or ""))
            results.append(
                self.result(
                    url=url,
                    title=title,
                    snippet=description or title,
                    rank=rank,
                    meta={"age": item.get("age"), "page_age": item.get("page_age")},
                )
            )
        return results
