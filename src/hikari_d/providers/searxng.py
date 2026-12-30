"""SearXNG provider (self-hosted / trusted instance with JSON API enabled)."""

from __future__ import annotations

import os

import httpx

from ..config import ProviderConfig
from ..models import SearchResult
from ..util import strip_tags
from .base import Provider, ProviderContext, ProviderError


class SearxngProvider(Provider):
    id = "searxng"
    name = "SearXNG"
    description = "SearXNG インスタンスの検索 API（base_url が必要。settings.yml で json 形式の有効化が必要）"
    default_enabled = False
    env_key = "HIKARI_SEARXNG_URL"

    @staticmethod
    def _base_url(cfg: ProviderConfig) -> str:
        return ((os.environ.get("HIKARI_SEARXNG_URL") or "").strip() or (cfg.base_url or "").strip()).rstrip("/")

    def available(self, cfg: ProviderConfig) -> tuple[bool, str | None]:
        base = self._base_url(cfg)
        if not base:
            return False, "base_url 未設定 (providers.searxng.base_url か環境変数 HIKARI_SEARXNG_URL)"
        if not base.startswith(("http://", "https://")):
            return False, "base_url は http:// または https:// で始まる必要があります"
        return True, None

    async def search(
        self, query: str, limit: int, cfg: ProviderConfig, ctx: ProviderContext
    ) -> list[SearchResult]:
        base = self._base_url(cfg)
        if not base:
            raise ProviderError("SearXNG の base_url が設定されていません")
        params: dict[str, object] = {"q": query, "format": "json", "pageno": 1}
        if cfg.lang:
            params["language"] = cfg.lang
        try:
            resp = await ctx.http.get(f"{base}/search", params=params, headers={"Accept": "application/json"})
        except httpx.HTTPError as exc:
            raise ProviderError(f"SearXNG への接続に失敗しました: {exc}") from exc
        if resp.status_code == 403:
            raise ProviderError(
                "SearXNG が JSON 形式を拒否しました (HTTP 403)。インスタンスの settings.yml の search.formats に json を追加してください"
            )
        if resp.status_code == 429:
            raise ProviderError("SearXNG にレート制限されました (HTTP 429)")
        if resp.status_code != 200:
            raise ProviderError(f"SearXNG が HTTP {resp.status_code} を返しました")
        try:
            data = resp.json()
        except ValueError as exc:
            raise ProviderError("SearXNG の応答が JSON ではありません") from exc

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
