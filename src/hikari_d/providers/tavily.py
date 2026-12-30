"""Tavily Search API provider (requires an API key)."""

from __future__ import annotations

import httpx

from ..config import ProviderConfig
from ..models import SearchResult
from .base import Provider, ProviderContext, ProviderError, resolve_secret


class TavilyProvider(Provider):
    id = "tavily"
    name = "Tavily"
    description = "Tavily Search API（LLM/エージェント向け Web 検索、APIキーが必要）"
    default_enabled = False
    env_key = "HIKARI_TAVILY_API_KEY"

    def available(self, cfg: ProviderConfig) -> tuple[bool, str | None]:
        if not resolve_secret(cfg, self.env_key):
            return False, "APIキー未設定 (providers.tavily.api_key か環境変数 HIKARI_TAVILY_API_KEY)"
        return True, None

    async def search(
        self, query: str, limit: int, cfg: ProviderConfig, ctx: ProviderContext
    ) -> list[SearchResult]:
        key = resolve_secret(cfg, self.env_key)
        if not key:
            raise ProviderError("Tavily APIキーが設定されていません")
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
            raise ProviderError(f"Tavily への接続に失敗しました: {exc}") from exc
        if resp.status_code == 401:
            raise ProviderError("Tavily APIキーが無効です (HTTP 401)")
        if resp.status_code == 429:
            raise ProviderError("Tavily のレート制限です (HTTP 429)")
        if resp.status_code in (432, 433):
            raise ProviderError(f"Tavily の利用上限に達しました (HTTP {resp.status_code})")
        if resp.status_code != 200:
            detail = ""
            try:
                err = resp.json().get("detail")
                detail = f": {err}" if err else ""
            except ValueError:
                pass
            raise ProviderError(f"Tavily が HTTP {resp.status_code} を返しました{detail}")
        try:
            data = resp.json()
        except ValueError as exc:
            raise ProviderError("Tavily の応答が JSON ではありません") from exc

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
