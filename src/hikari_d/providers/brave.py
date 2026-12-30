"""Brave Search API provider (requires an API key)."""

from __future__ import annotations

import httpx

from ..config import ProviderConfig
from ..models import SearchResult
from ..util import strip_tags
from .base import Provider, ProviderContext, ProviderError, resolve_secret


class BraveProvider(Provider):
    id = "brave"
    name = "Brave Search"
    description = "Brave Search API の Web 検索（APIキーが必要）"
    default_enabled = False
    env_key = "HIKARI_BRAVE_API_KEY"

    def available(self, cfg: ProviderConfig) -> tuple[bool, str | None]:
        if not resolve_secret(cfg, self.env_key):
            return False, "APIキー未設定 (providers.brave.api_key か環境変数 HIKARI_BRAVE_API_KEY)"
        return True, None

    async def search(
        self, query: str, limit: int, cfg: ProviderConfig, ctx: ProviderContext
    ) -> list[SearchResult]:
        key = resolve_secret(cfg, self.env_key)
        if not key:
            raise ProviderError("Brave APIキーが設定されていません")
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
            raise ProviderError(f"Brave Search への接続に失敗しました: {exc}") from exc
        if resp.status_code in (401, 403):
            raise ProviderError(f"Brave APIキーが無効、または権限がありません (HTTP {resp.status_code})")
        if resp.status_code == 429:
            raise ProviderError("Brave Search のレート制限またはクォータ超過です (HTTP 429)")
        if resp.status_code != 200:
            raise ProviderError(f"Brave Search が HTTP {resp.status_code} を返しました")
        try:
            data = resp.json()
        except ValueError as exc:
            raise ProviderError("Brave Search の応答が JSON ではありません") from exc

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
