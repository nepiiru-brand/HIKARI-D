"""Provider base class and shared helpers."""

from __future__ import annotations

import os
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

import httpx

from ..config import ProviderConfig
from ..models import SearchResult
from ..util import collapse_ws, make_snippet, short_hash, utc_now_iso

USER_AGENT = "HIKARI-D/0.1 (local knowledge hub; Python httpx)"


class ProviderError(RuntimeError):
    """A user-presentable provider failure."""


@dataclass
class ProviderContext:
    http: httpx.AsyncClient
    timeout: float = 8.0


def resolve_secret(cfg: ProviderConfig, env_name: str | None) -> str:
    """Environment variable wins over config.json."""
    if env_name:
        value = (os.environ.get(env_name) or "").strip()
        if value:
            return value
    return (cfg.api_key or "").strip()


class Provider(ABC):
    id: str = ""
    name: str = ""
    description: str = ""
    default_enabled: bool = True
    env_key: str | None = None

    def available(self, cfg: ProviderConfig) -> tuple[bool, str | None]:
        """Return (available, reason)."""
        return True, None

    def enabled(self, cfg: ProviderConfig) -> bool:
        if cfg.enabled is None:
            return self.default_enabled
        return bool(cfg.enabled)

    @abstractmethod
    async def search(
        self, query: str, limit: int, cfg: ProviderConfig, ctx: ProviderContext
    ) -> list[SearchResult]:
        raise NotImplementedError

    def result(
        self,
        *,
        url: str,
        title: str,
        snippet: str,
        rank: int = 0,
        score: float | None = None,
        content: str | None = None,
        published_at: str | None = None,
        meta: dict[str, Any] | None = None,
        local_id: str | None = None,
        snippet_width: int = 220,
    ) -> SearchResult:
        title_clean = collapse_ws(title) or url
        text = collapse_ws(snippet)
        if score is None:
            score = max(20.0, 95.0 - 8.0 * rank)
        return SearchResult(
            id=f"{self.id}:{local_id or short_hash(url or title_clean)}",
            source=self.id,
            source_name=self.name,
            kind="web",
            title=title_clean,
            snippet=make_snippet(text, "", width=snippet_width),
            content=content,
            url=url or None,
            tags=[],
            score=float(score),
            retrieved_at=utc_now_iso(),
            published_at=published_at,
            meta=dict(meta or {}),
        )
