"""FastAPI application: REST API + MCP Streamable HTTP endpoint on one port."""

from __future__ import annotations

import time
from contextlib import asynccontextmanager
from typing import Any

from fastapi import APIRouter, FastAPI, Query, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from .. import __version__
from ..core import Core, UnknownSourceError
from ..models import ManualItem, ReadResult, SearchResponse, SourceInfo
from ..store import ItemNotFoundError, SourceNotFoundError
from ..util import utc_now_iso
from ..web import FetchError
from .mcp_server import build_mcp


class AddItemRequest(BaseModel):
    source: str = Field(default="notes", description="保存先の手動ソース名 (data/<source>.json)")
    title: str = Field(min_length=1, max_length=200)
    content: str = Field(min_length=1)
    tags: list[str] = Field(default_factory=list)
    url: str | None = None


class UpdateItemRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    content: str | None = Field(default=None, min_length=1)
    tags: list[str] | None = None
    url: str | None = Field(default=None, description="省略すると変更しない。空文字 '' で削除")


class FetchRequest(BaseModel):
    url: str = Field(min_length=1)
    max_chars: int | None = Field(default=None, ge=200, le=50000)


def _normalize_prefix(value: str) -> str:
    stripped = (value or "").strip().strip("/")
    return f"/{stripped}" if stripped else ""


def _normalize_path(value: str, default: str = "/mcp") -> str:
    raw = (value or "").strip() or default
    return raw if raw.startswith("/") else "/" + raw


def create_app(core: Core) -> FastAPI:
    """Build the ASGI app. REST routes come first, then the MCP app is mounted at ``/``."""
    cfg = core.config
    prefix = _normalize_prefix(cfg.server.api_prefix)
    mcp_path = _normalize_path(cfg.server.mcp_path)

    mcp = build_mcp(core)
    mcp_asgi = mcp.streamable_http_app(streamable_http_path=mcp_path, host=cfg.server.host)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # A mounted Starlette app's lifespan never runs, so the host app must run the
        # MCP session manager (see MCP Python SDK docs: "Add to an existing app").
        async with mcp.session_manager.run():
            yield

    app = FastAPI(
        title="HIKARI-D",
        version=__version__,
        description=(
            "Local knowledge hub: curated manual data (data/*.json) + live web sources. "
            "REST endpoints live under the API prefix; the MCP Streamable HTTP endpoint is at "
            f"'{mcp_path}'."
        ),
        lifespan=lifespan,
    )
    app.state.core = core
    app.state.mcp_path = mcp_path

    # ------------------------------------------------------------------ error handlers
    def _json_error(status_code: int, code: str, message: str, **extra: Any) -> JSONResponse:
        return JSONResponse(status_code=status_code, content={"error": message, "code": code, **extra})

    @app.exception_handler(UnknownSourceError)
    async def _on_unknown_source(request: Request, exc: UnknownSourceError) -> JSONResponse:
        return _json_error(
            400,
            "unknown_source",
            str(exc),
            unknown_sources=exc.unknown,
            unavailable_sources=exc.unavailable,
            available_sources=exc.available,
        )

    @app.exception_handler(ItemNotFoundError)
    async def _on_item_not_found(request: Request, exc: ItemNotFoundError) -> JSONResponse:
        return _json_error(404, "item_not_found", str(exc))

    @app.exception_handler(SourceNotFoundError)
    async def _on_source_not_found(request: Request, exc: SourceNotFoundError) -> JSONResponse:
        return _json_error(404, "source_not_found", str(exc))

    @app.exception_handler(FetchError)
    async def _on_fetch_error(request: Request, exc: FetchError) -> JSONResponse:
        return _json_error(400, "fetch_failed", str(exc))

    @app.exception_handler(ValueError)
    async def _on_value_error(request: Request, exc: ValueError) -> JSONResponse:
        return _json_error(400, "bad_request", str(exc))

    # ------------------------------------------------------------------ REST API
    api = APIRouter(prefix=prefix, tags=["hikari"])

    @api.get("/health", summary="ヘルスチェック")
    def health() -> dict[str, Any]:
        servers = core.list_sources()
        return {
            "status": "ok",
            "name": "HIKARI-D",
            "version": __version__,
            "time": utc_now_iso(),
            "uptime_sec": int(time.time() - core.started_at),
            "mcp_endpoint": mcp_path,
            "sources_available": sum(1 for s in servers if s.available),
            "sources_enabled": sum(1 for s in servers if s.enabled),
        }

    @api.get("/sources", response_model=None, summary="ソース一覧")
    def get_sources() -> dict[str, Any]:
        return {"sources": [SourceInfo.model_validate(s).model_dump() for s in core.list_sources()]}

    @api.get("/search", response_model=SearchResponse, summary="手動＋Web を横断検索")
    async def api_search(
        q: str = Query(..., min_length=1, description="検索クエリ"),
        sources: str | None = Query(
            None, description="カンマ区切りのソースID（省略時は有効なソース全体）"
        ),
        limit: int | None = Query(None, ge=1, le=50, description="最大件数"),
        include_content: bool = Query(False, description="手動アイテムの全文を含める"),
    ) -> SearchResponse:
        source_list = sources if sources is not None and sources.strip() else None
        return await core.search(q, sources=source_list, limit=limit, include_content=include_content)

    @api.get("/items", response_model=None, summary="手動アイテム一覧")
    def api_list_items(
        source: str | None = Query(None, description="手動ソースID（例: manual:notes）"),
    ) -> dict[str, Any]:
        items = core.list_items(source)
        return {"source": source, "items": [item.model_dump() for item in items]}

    @api.post("/items", response_model=ManualItem, status_code=201, summary="手動アイテム追加")
    def api_add_item(req: AddItemRequest) -> ManualItem:
        return core.add_item(
            req.source, title=req.title, content=req.content, tags=req.tags, url=req.url
        )

    @api.get("/items/{item_id}", response_model=ManualItem, summary="手動アイテム取得")
    def api_get_item(item_id: str) -> ManualItem:
        return core.get_item(item_id)

    @api.put("/items/{item_id}", response_model=ManualItem, summary="手動アイテム更新")
    def api_update_item(item_id: str, req: UpdateItemRequest) -> ManualItem:
        kwargs: dict[str, Any] = {}
        if req.title is not None:
            kwargs["title"] = req.title
        if req.content is not None:
            kwargs["content"] = req.content
        if req.tags is not None:
            kwargs["tags"] = req.tags
        if req.url is not None:
            kwargs["url"] = req.url
        return core.update_item(item_id, **kwargs)

    @api.delete("/items/{item_id}", response_model=None, summary="手動アイテム削除")
    def api_delete_item(item_id: str) -> dict[str, Any]:
        deleted = core.delete_item(item_id)
        return {"deleted": True, "id": deleted.id, "source": deleted.source}

    @api.get("/fetch", response_model=ReadResult, summary="URL 本文取得 (GET)")
    async def api_fetch_get(
        url: str = Query(..., min_length=1, description="http(s) URL"),
        max_chars: int | None = Query(None, ge=200, le=50000),
    ) -> ReadResult:
        return await core.read_url(url, max_chars)

    @api.post("/fetch", response_model=ReadResult, summary="URL 本文取得 (POST)")
    async def api_fetch_post(req: FetchRequest) -> ReadResult:
        return await core.read_url(req.url, req.max_chars)

    @api.get(
        "/skill",
        summary="SKILL.md を取得",
        responses={200: {"content": {"text/markdown": {}}, "description": "SKILL.md"}},
    )
    def api_skill() -> Response:
        return Response(content=core.skill_markdown(), media_type="text/markdown; charset=utf-8")

    app.include_router(api)

    @app.get("/", include_in_schema=False)
    def root() -> dict[str, Any]:
        return {
            "name": "HIKARI-D",
            "version": __version__,
            "docs": "/docs",
            "openapi": "/openapi.json",
            "api": prefix or "/",
            "mcp": mcp_path,
            "skill": f"{prefix}/skill",
        }

    # Mount LAST: Mount("/") matches every path, so all REST routes must be registered first.
    app.mount("/", mcp_asgi)
    return app
