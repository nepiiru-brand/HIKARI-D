"""Tavily Search API provider (requires an API key)."""

from __future__ import annotations

import httpx

from .. import i18n
from ..config import ProviderConfig
from ..models import SearchResult
from .base import Provider, ProviderContext, ProviderError, resolve_secret


class TavilyProvider(Provider):
    id = "tavily"
    name = "Tavily"
    default_enabled = False
    env_key = "HIKARI_TAVILY_API_KEY"

    @property
    def description(self) -> str:
        return i18n.t("tavily_desc")

    def available(self, cfg: ProviderConfig) -> tuple[bool, str | None]:
        if not resolve_secret(cfg, self.env_key):
            return False, i18n.t("tavily_avail")
        return True, None

    async def search(
        self, query: str, limit: int, cfg: ProviderConfig, ctx: ProviderContext
    ) -> list[SearchResult]:
        key = resolve_secret(cfg, self.env_key)
        if not key:
            raise ProviderError(i18n.t("tavily_no_key"))
        body = {
            "query": query,
            "max_results": max(1, min(limit, 20)),
            "search_depth": cfg.search_depth or "basic",
            "topic": "general",
            "include_answer": False,
        }
        headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
        try:
            resp = await ctx.http.post("https://api.tavily.com/search", json=body, headers=headers)
        except httpx.HTTPError as exc:
            raise ProviderError(i18n.t("tavily_connect", exc=exc)) from exc
        if resp.status_code == 401:
            raise ProviderError(i18n.t("tavily_auth"))
        if resp.status_code == 429:
            raise ProviderError(i18n.t("tavily_rate"))
        if resp.status_code in (432, 433):
            raise ProviderError(i18n.t("tavily_limit", code=resp.status_code))
        if resp.status_code != 200:
            detail = ""
            try:
                err = resp.json().get("detail")
                detail = f": {err}" if err else ""
            except ValueError:
                pass
            raise ProviderError(i18n.t("tavily_status", code=resp.status_code, detail=detail))
        try:
            data = resp.json()
        except ValueError as exc:
            raise ProviderError(i18n.t("tavily_not_json")) from exc

        items = data.get("results") or [] if isinstance(data, dict) else []
        results: list[SearchResult] = []
        for rank, item in enumerate(items[:limit]):
            url = str(item.get("url") or "").strip()
            title = str(item.get("title") or "").strip()
            if not url:
                continue
            content = str(item.get("content") or "").strip()
            raw_score = item.get("score")
            try:
                score = 60.0 + 35.0 * max(0.0, min(1.0, float(raw_score)))
            except (TypeError, ValueError):
                score = None
            results.append(
                self.result(
                    url=url,
                    title=title,
                    snippet=content or title,
                    content=content or None,
                    rank=rank,
                    score=score,
                    published_at=str(item.get("published_date")) if item.get("published_date") else None,
                    meta={"provider_score": raw_score},
                    snippet_width=400,
                )
            )
        return results
