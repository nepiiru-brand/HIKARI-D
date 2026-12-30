"""Core service: combines manual data and web providers behind one async API."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import time
from collections.abc import Iterable
from importlib import resources
from pathlib import Path
from typing import Any

import httpx

from . import __version__, i18n
from .cache import SearchCache
from .config import AppConfig, ConfigManager, ProjectPaths, ProviderConfig
from .models import (
    ManualItem,
    ReadResult,
    SearchResponse,
    SearchResult,
    SourceError,
    SourceInfo,
)
from .providers import USER_AGENT, Provider, ProviderContext, ProviderError
from .providers import providers as get_providers
from .store import (
    UNSET,
    ManualRecord,
    ManualStore,
    SourceNotFoundError,
    normalize_source_id,
    validate_source_stem,
)
from .util import utc_now_iso
from .web import fetch_readable

_SECRET_ENV_VARS = (
    "HIKARI_BRAVE_API_KEY",
    "HIKARI_TAVILY_API_KEY",
    "HIKARI_SEARXNG_URL",
    "HIKARI_JINA_API_KEY",
)


class UnknownSourceError(ValueError):
    """Raised when a caller explicitly requests sources that do not exist / are unavailable."""

    def __init__(
        self,
        message: str,
        *,
        unknown: list[str] | None = None,
        unavailable: list[str] | None = None,
        available: list[str] | None = None,
    ):
        super().__init__(message)
        self.unknown = unknown or []
        self.unavailable = unavailable or []
        self.available = available or []


class Core:
    def __init__(
        self,
        root: str | Path | None = None,
        *,
        config: AppConfig | None = None,
        config_manager: ConfigManager | None = None,
    ):
        self.paths = ProjectPaths.resolve(root)
        self.config_manager = config_manager or ConfigManager(self.paths.config_path, config)
        i18n.set_language(self.config.ui.language)
        self.store = ManualStore(self.paths.data_dir)
        self.cache = SearchCache(self.paths.search_cache_dir)
        self.providers: dict[str, Provider] = get_providers()
        self.started_at = time.time()

    # ------------------------------------------------------------------ config
    @property
    def config(self) -> AppConfig:
        return self.config_manager.config

    def replace_config(self, config: AppConfig, *, persist: bool = True) -> AppConfig:
        validated = self.config_manager.replace(config, persist=persist)
        i18n.set_language(validated.ui.language)
        return validated

    def public_base_url(self) -> str:
        cfg = self.config.server
        host = "127.0.0.1" if cfg.host in ("0.0.0.0", "::", "") else cfg.host
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        return f"http://{host}:{cfg.port}"

    def api_base(self) -> str:
        cfg = self.config.server
        prefix = "/" + cfg.api_prefix.strip("/") if cfg.api_prefix.strip("/") else ""
        return f"{self.public_base_url()}{prefix}"

    def mcp_url(self) -> str:
        path = self.config.server.mcp_path if self.config.server.mcp_path.startswith("/") else "/" + self.config.server.mcp_path
        return f"{self.public_base_url()}{path}"

    # ------------------------------------------------------------------ sources
    def list_sources(self) -> list[SourceInfo]:
        cfg = self.config
        out: list[SourceInfo] = []
        for info in self.store.list_files():
            errored = info.error is not None
            out.append(
                SourceInfo(
                    id=info.source_id,
                    name=info.name or info.stem,
                    kind="manual",
                    enabled=(not errored) and info.source_id not in cfg.manual.disabled,
                    available=not errored,
                    reason=info.error,
                    description=info.description,
                    item_count=None if errored else len(info.items),
                    file=f"data/{info.stem}.json",
                )
            )
        for pid, provider in self.providers.items():
            pcfg = cfg.providers.get(pid) or ProviderConfig()
            available, reason = provider.available(pcfg)
            out.append(
                SourceInfo(
                    id=pid,
                    name=provider.name,
                    kind="web",
                    enabled=available and provider.enabled(pcfg),
                    available=available,
                    reason=reason,
                    description=provider.description,
                    provider=pid,
                )
            )
        return out

    def set_source_enabled(self, source_id: str, enabled: bool) -> AppConfig:
        """Persist a source toggle from the TUI / CLI."""
        cfg = self.config.model_copy(deep=True)
        info = next((s for s in self.list_sources() if s.id == source_id), None)
        if info is None:
            raise UnknownSourceError(i18n.t("err_unknown_source", source_id=source_id))
        if info.kind == "manual":
            disabled = [s for s in cfg.manual.disabled if s != source_id]
            if not enabled:
                disabled.append(source_id)
            cfg.manual.disabled = disabled
        else:
            pcfg = cfg.providers.get(source_id) or ProviderConfig()
            pcfg.enabled = enabled
            cfg.providers[source_id] = pcfg
        return self.replace_config(cfg)

    # ------------------------------------------------------------------ search
    def _provider_cache_key(self, pid: str, query: str, limit: int, pcfg: ProviderConfig) -> str:
        env_bits = "|".join(os.environ.get(name, "") for name in _SECRET_ENV_VARS)
        payload = json.dumps(
            {"pid": pid, "q": query.casefold(), "limit": limit, "cfg": pcfg.model_dump()},
            sort_keys=True,
            ensure_ascii=False,
        ) + "|" + env_bits
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]

    async def search(
        self,
        query: str,
        *,
        sources: Iterable[str] | str | None = None,
        limit: int | None = None,
        include_content: bool = False,
    ) -> SearchResponse:
        started = time.perf_counter()
        q = (query or "").strip()
        if not q:
            raise ValueError(i18n.t("err_empty_query"))
        cfg = self.config
        limit_value = cfg.defaults.limit if limit is None else int(limit)
        if limit_value < 1:
            raise ValueError(i18n.t("err_limit"))
        limit_value = min(limit_value, 50)

        sources_info = self.list_sources()
        by_id = {s.id: s for s in sources_info}
        available_ids = [s.id for s in sources_info if s.available]

        if sources is not None:
            if isinstance(sources, str):
                requested = [part.strip() for part in sources.split(",") if part.strip()]
            else:
                requested = [str(part).strip() for part in sources if str(part).strip()]
            target_ids: list[str] = []
            for sid in requested:
                if sid not in target_ids:
                    target_ids.append(sid)
            unknown = [sid for sid in target_ids if sid not in by_id]
            unavailable = [sid for sid in target_ids if sid in by_id and not by_id[sid].available]
            if unknown or unavailable:
                parts = []
                if unknown:
                    parts.append(i18n.t("err_unknown_sources", list=", ".join(unknown)))
                if unavailable:
                    reasons = ", ".join(f"{sid} ({by_id[sid].reason or i18n.t('unavailable')})" for sid in unavailable)
                    parts.append(i18n.t("err_unavailable_sources", list=reasons))
                separator = "。" if i18n.get_language() == "ja" else ". "
                raise UnknownSourceError(
                    " / ".join(parts) + separator + i18n.t("err_available", ids=", ".join(available_ids)),
                    unknown=unknown,
                    unavailable=unavailable,
                    available=available_ids,
                )
        else:
            target_ids = [s.id for s in sources_info if s.enabled and s.available]

        now = utc_now_iso()
        if not target_ids:
            return SearchResponse(
                query=q,
                sources=[],
                results=[],
                errors=[
                    SourceError(
                        source="*",
                        message=i18n.t("err_no_sources"),
                    )
                ],
                took_ms=int((time.perf_counter() - started) * 1000),
                retrieved_at=now,
            )

        results: list[SearchResult] = []
        errors: list[SourceError] = []
        any_cached = False

        # --- manual sources
        manual_ids = {sid for sid in target_ids if sid.startswith("manual:")}
        if manual_ids:
            for record, raw_score in self.store.search(q, manual_ids):
                name = by_id.get(record.source_id).name if record.source_id in by_id else record.stem
                results.append(
                    SearchResult(
                        id=record.id,
                        source=record.source_id,
                        source_name=name,
                        kind="manual",
                        title=record.title,
                        snippet=self.store.snippet(record, q, width=160),
                        content=record.content if include_content else None,
                        url=record.url,
                        tags=list(record.tags),
                        score=round(min(120.0, raw_score * 0.75 + 20.0), 3),
                        retrieved_at=now,
                        published_at=None,
                        meta={
                            "file": f"data/{record.stem}.json",
                            "updated_at": record.updated_at,
                            "raw_relevance": raw_score,
                        },
                    )
                )

        # --- web providers
        web_ids = [sid for sid in target_ids if sid in self.providers]
        if web_ids:
            timeout_sec = cfg.timeouts.search_sec
            per_limits = {
                pid: min(20, max(cfg.providers[pid].limit or 5, limit_value)) if pid in cfg.providers else limit_value
                for pid in web_ids
            }

            async def run_provider(
                pid: str, client: httpx.AsyncClient
            ) -> tuple[str, list[SearchResult], str | None, bool]:
                provider = self.providers[pid]
                pcfg = cfg.providers.get(pid) or ProviderConfig()
                per_limit = per_limits[pid]
                cache_key = self._provider_cache_key(pid, q, per_limit, pcfg)
                if cfg.cache.enabled and cfg.cache.ttl_sec > 0:
                    cached = self.cache.get(cache_key)
                    if cached is not None:
                        try:
                            items = [SearchResult.model_validate(item) for item in cached]
                        except Exception:
                            items = None
                        if items is not None:
                            for item in items:
                                item.meta["cached"] = True
                            return pid, items, None, True
                ctx = ProviderContext(http=client, timeout=timeout_sec)
                try:
                    items = await asyncio.wait_for(
                        provider.search(q, per_limit, pcfg, ctx), timeout=timeout_sec
                    )
                except (TimeoutError, httpx.TimeoutException):
                    return pid, [], i18n.t("err_timeout", timeout_sec=timeout_sec), False
                except ProviderError as exc:
                    return pid, [], str(exc), False
                except httpx.HTTPError as exc:
                    return pid, [], i18n.t("err_comm", exc=exc), False
                except Exception as exc:  # noqa: BLE001 - one provider must never break a search
                    return pid, [], i18n.t("err_unexpected", exc=exc), False
                if cfg.cache.enabled and cfg.cache.ttl_sec > 0:
                    self.cache.set(cache_key, [item.model_dump(mode="json") for item in items], cfg.cache.ttl_sec)
                return pid, items, None, False

            timeout = httpx.Timeout(timeout_sec)
            async with httpx.AsyncClient(
                follow_redirects=True, timeout=timeout, headers={"User-Agent": USER_AGENT}
            ) as client:
                outcomes = await asyncio.gather(*(run_provider(pid, client) for pid in web_ids))

            for pid, items, error, was_cached in outcomes:
                if error:
                    errors.append(SourceError(source=pid, message=error))
                    continue
                any_cached = any_cached or was_cached
                for item in items:
                    if include_content and not item.content:
                        item.content = item.snippet
                results.extend(items)

        merged = self._merge_results(results, limit_value)
        return SearchResponse(
            query=q,
            sources=target_ids,
            results=merged,
            errors=errors,
            took_ms=int((time.perf_counter() - started) * 1000),
            retrieved_at=now,
            cached=any_cached,
        )

    @staticmethod
    def _merge_results(results: list[SearchResult], limit: int) -> list[SearchResult]:
        def norm_url(url: str | None) -> str | None:
            if not url:
                return None
            return url.strip().rstrip("/") or None

        def sort_key(item: SearchResult) -> tuple[float, int]:
            return (item.score, 1 if item.kind == "manual" else 0)

        ordered = sorted(results, key=sort_key, reverse=True)
        by_url: dict[str, SearchResult] = {}
        no_url: list[SearchResult] = []
        for item in ordered:
            key = norm_url(item.url)
            if key is None:
                no_url.append(item)
                continue
            current = by_url.get(key)
            if current is None:
                by_url[key] = item
                continue
            if item.kind == "manual" and current.kind != "manual":
                item.meta.setdefault("also_from", []).append(current.source)
                by_url[key] = item
            else:
                current.meta.setdefault("also_from", []).append(item.source)
        merged = list(by_url.values()) + no_url
        merged.sort(key=sort_key, reverse=True)
        return merged[:limit]

    # ------------------------------------------------------------------ read url
    async def read_url(self, url: str, max_chars: int | None = None) -> ReadResult:
        cfg = self.config.model_copy(deep=True)
        if max_chars is not None:
            value = int(max_chars)
            if value < 200 or value > 50000:
                raise ValueError(i18n.t("err_max_chars"))
            cfg.fetch.max_chars = value
        return await fetch_readable(url, cfg)

    # ------------------------------------------------------------------ manual CRUD
    def _ensure_not_provider_stem(self, source: str) -> str:
        stem = validate_source_stem(source)
        if stem in self.providers:
            raise ValueError(i18n.t("err_provider_stem", stem=stem))
        return stem

    def list_items(self, source: str | None = None) -> list[ManualItem]:
        if source is not None:
            raw = str(source).strip()
            if raw in self.providers:
                raise ValueError(i18n.t("err_web_source", raw=raw))
            try:
                sid = normalize_source_id(raw)
            except ValueError as exc:
                raise UnknownSourceError(str(exc)) from exc
            records = self.store.list_items(sid)  # raises SourceNotFoundError / ValueError
        else:
            records = self.store.list_items(None)
        return [record.to_public() for record in records]

    def get_item(self, item_id: str) -> ManualItem:
        return self.store.get(item_id).to_public()

    def add_item(
        self,
        source: str = "notes",
        *,
        title: str,
        content: str,
        tags: list[str] | str | None = None,
        url: str | None = None,
    ) -> ManualItem:
        stem = self._ensure_not_provider_stem(source)
        return self.store.add(stem, title, content, tags=tags, url=url).to_public()

    def update_item(
        self,
        item_id: str,
        *,
        title: str | None = None,
        content: str | None = None,
        tags: list[str] | str | None = None,
        url: Any = UNSET,
    ) -> ManualItem:
        """Update a manual item. Omit ``url`` to keep it; pass ``url=""``/``None`` to clear it."""
        return self.store.update(item_id, title=title, content=content, tags=tags, url=url).to_public()

    def delete_item(self, item_id: str) -> ManualItem:
        return self.store.delete(item_id).to_public()

    def find_items_for_source(self, source_id: str) -> list[ManualRecord]:
        try:
            return self.store.list_items(source_id)
        except (SourceNotFoundError, ValueError):
            return []

    # ------------------------------------------------------------------ skill
    def skill_markdown(self) -> str:
        try:
            template = resources.files("hikari_d").joinpath("skill/SKILL.md").read_text(encoding="utf-8")
        except (FileNotFoundError, OSError, ModuleNotFoundError):
            template = Path(__file__).parent.joinpath("skill", "SKILL.md").read_text(encoding="utf-8")
        home = str(self.paths.root).replace('"', "'")
        replacements = {
            "{{API_BASE}}": self.api_base(),
            "{{MCP_URL}}": self.mcp_url(),
            "{{DOCS_URL}}": f"{self.public_base_url()}/docs",
            "{{PORT}}": str(self.config.server.port),
            "{{HOME}}": home,
            "{{MCP_STDIO_COMMAND}}": f'hikari mcp --home "{home}"',
            "{{VERSION}}": __version__,
        }
        for key, value in replacements.items():
            template = template.replace(key, value)
        return template
