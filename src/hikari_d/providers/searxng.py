"""SearXNG provider (self-hosted / trusted instance with JSON API enabled)."""

from __future__ import annotations

import os

import httpx

from .. import i18n
from ..config import ProviderConfig
from ..models import SearchResult
from ..util import strip_tags
from .base import Provider, ProviderContext, ProviderError


class SearxngProvider(Provider):
    id = "searxng"
    name = "SearXNG"
    default_enabled = False
    env_key = "HIKARI_SEARXNG_URL"

    @property
    def description(self) -> str:
        return i18n.t("searx_desc")

    @staticmethod
    def _base_url(cfg: ProviderConfig) -> str:
        return ((os.environ.get("HIKARI_SEARXNG_URL") or "").strip() or (cfg.base_url or "").strip()).rstrip("/")

    def available(self, cfg: ProviderConfig) -> tuple[bool, str | None]:
        base = self._base_url(cfg)
        if not base:
            return False, i18n.t("searx_avail_unset")
        if not base.startswith(("http://", "https://")):
            return False, i18n.t("searx_avail_scheme")
        return True, None

    async def search(
        self, query: str, limit: int, cfg: ProviderConfig, ctx: ProviderContext
    ) -> list[SearchResult]:
        base = self._base_url(cfg)
        if not base:
            raise ProviderError(i18n.t("searx_no_url"))
        params: dict[str, object] = {"q": query, "format": "json", "pageno": 1}
        if cfg.lang:
            params["language"] = cfg.lang
        try:
            resp = await ctx.http.get(f"{base}/search", params=params, headers={"Accept": "application/json"})
        except httpx.HTTPError as exc:
            raise ProviderError(i18n.t("searx_connect", exc=exc)) from exc
        if resp.status_code == 403:
            raise ProviderError(i18n.t("searx_json_403"))
        if resp.status_code == 429:
            raise ProviderError(i18n.t("searx_rate"))
        if resp.status_code != 200:
            raise ProviderError(i18n.t("searx_status", code=resp.status_code))
        try:
            data = resp.json()
        except ValueError as exc:
            raise ProviderError(i18n.t("searx_not_json")) from exc

        items = data.get("results") or [] if isinstance(data, dict) else []
        results: list[SearchResult] = []
        for rank, item in enumerate(items[:limit]):
            url = str(item.get("url") or "").strip()
            title = str(item.get("title") or "").strip()
            if not url:
                continue
            content = strip_tags(str(item.get("content") or ""))
            meta = {
                "engine": item.get("engine"),
                "engines": item.get("engines"),
                "provider_score": item.get("score"),
            }
            results.append(
                self.result(
                    url=url,
                    title=title,
                    snippet=content or title,
                    content=content or None,
                    rank=rank,
                    published_at=str(item.get("publishedDate")) if item.get("publishedDate") else None,
                    meta=meta,
                )
            )
        return results
