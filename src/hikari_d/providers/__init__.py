"""Web search providers registry."""

from __future__ import annotations

from .base import USER_AGENT, Provider, ProviderContext, ProviderError, resolve_secret
from .brave import BraveProvider
from .google_news import GoogleNewsProvider
from .searxng import SearxngProvider
from .tavily import TavilyProvider
from .wikipedia import WikipediaProvider

__all__ = [
    "USER_AGENT",
    "Provider",
    "ProviderContext",
    "ProviderError",
    "providers",
    "resolve_secret",
]


def providers() -> dict[str, Provider]:
    """Return the ordered registry of built-in providers (stateless singletons)."""
    items: list[Provider] = [
        WikipediaProvider("ja"),
        WikipediaProvider("en"),
        GoogleNewsProvider(),
        BraveProvider(),
        TavilyProvider(),
        SearxngProvider(),
    ]
    return {p.id: p for p in items}
