"""Pydantic models shared by the core, the REST API, the MCP server and the TUI."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class SourceInfo(BaseModel):
    id: str
    name: str
    kind: Literal["manual", "web"]
    enabled: bool
    available: bool = True
    reason: str | None = None
    description: str = ""
    item_count: int | None = None
    file: str | None = None
    provider: str | None = None


class SourceError(BaseModel):
    source: str
    message: str


class SearchResult(BaseModel):
    id: str
    source: str
    source_name: str
    kind: Literal["manual", "web"]
    title: str
    snippet: str = ""
    content: str | None = None
    url: str | None = None
    tags: list[str] = Field(default_factory=list)
    score: float = 0.0
    retrieved_at: str
    published_at: str | None = None
    meta: dict[str, Any] = Field(default_factory=dict)


class SearchResponse(BaseModel):
    query: str
    sources: list[str] = Field(default_factory=list)
    results: list[SearchResult] = Field(default_factory=list)
    errors: list[SourceError] = Field(default_factory=list)
    took_ms: int = 0
    retrieved_at: str
    cached: bool = False


class ManualItem(BaseModel):
    id: str
    source: str
    title: str
    content: str
    tags: list[str] = Field(default_factory=list)
    url: str | None = None
    updated_at: str | None = None


class ReadResult(BaseModel):
    url: str
    final_url: str
    title: str | None = None
    content: str
    content_type: str | None = None
    truncated: bool = False
    engine: str = "local"
    fetched_at: str


def source_to_dict(source: SourceInfo) -> dict[str, Any]:
    return source.model_dump()
