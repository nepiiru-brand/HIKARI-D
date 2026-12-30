"""Application configuration (config.json) and project paths."""

from __future__ import annotations

import json
import os
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from . import i18n
from .util import atomic_write_json


class ConfigError(RuntimeError):
    """Raised when config.json cannot be parsed or validated."""


class ServerConfig(BaseModel):
    host: str = "127.0.0.1"
    port: int = Field(default=8787, ge=1, le=65535)
    mcp_path: str = "/mcp"
    api_prefix: str = "/api"
    autostart: bool = True


class ProviderConfig(BaseModel):
    """Per-provider settings. Unknown providers keep their data but are ignored."""

    enabled: bool | None = None
    limit: int | None = Field(default=None, ge=1, le=20)
    lang: str | None = None
    hl: str | None = None
    gl: str | None = None
    ceid: str | None = None
    api_key: str | None = None
    base_url: str | None = None
    search_lang: str | None = None
    country: str | None = None
    search_depth: str | None = None


class ManualConfig(BaseModel):
    disabled: list[str] = Field(default_factory=list)


class TimeoutsConfig(BaseModel):
    search_sec: float = Field(default=8.0, ge=1.0, le=60.0)
    fetch_sec: float = Field(default=15.0, ge=1.0, le=120.0)


class FetchConfig(BaseModel):
    max_chars: int = Field(default=8000, ge=200, le=50000)
    allow_private: bool = False
    reader: str = "auto"  # auto | local | jina
    jina_endpoint: str = "https://r.jina.ai/"
    jina_api_key: str | None = None


class CacheConfig(BaseModel):
    enabled: bool = True
    ttl_sec: int = Field(default=300, ge=0, le=86400)


class DefaultsConfig(BaseModel):
    limit: int = Field(default=10, ge=1, le=50)


class UiConfig(BaseModel):
    """UI settings. ``language`` is ``"auto"`` (OS language), ``"ja"`` or ``"en"``."""

    language: str = "auto"


def default_providers() -> dict[str, ProviderConfig]:
    return {
        "wikipedia-ja": ProviderConfig(enabled=True, lang="ja", limit=5),
        "wikipedia-en": ProviderConfig(enabled=True, lang="en", limit=5),
        "google-news": ProviderConfig(
            enabled=True, limit=5, hl="ja", gl="JP", ceid="JP:ja"
        ),
        "brave": ProviderConfig(enabled=False, limit=5, search_lang="", country=""),
        "tavily": ProviderConfig(enabled=False, limit=5, search_depth="basic", api_key=""),
        "searxng": ProviderConfig(enabled=False, limit=5, base_url=""),
    }


class AppConfig(BaseModel):
    server: ServerConfig = Field(default_factory=ServerConfig)
    providers: dict[str, ProviderConfig] = Field(default_factory=default_providers)
    manual: ManualConfig = Field(default_factory=ManualConfig)
    timeouts: TimeoutsConfig = Field(default_factory=TimeoutsConfig)
    fetch: FetchConfig = Field(default_factory=FetchConfig)
    cache: CacheConfig = Field(default_factory=CacheConfig)
    defaults: DefaultsConfig = Field(default_factory=DefaultsConfig)
    ui: UiConfig = Field(default_factory=UiConfig)


def default_config() -> AppConfig:
    return AppConfig()


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def merge_config(raw: dict[str, Any]) -> AppConfig:
    """Merge a user config dict over the defaults and validate it."""
    if not isinstance(raw, dict):
        raise ConfigError(i18n.t("err_config_top_level"))
    base = default_config().model_dump()
    merged = _deep_merge(base, raw)
    # Providers missing from the user file keep their defaults; unknown providers stay
    # available in the merged dict (and are ignored by the provider registry).
    try:
        return AppConfig.model_validate(merged)
    except ValidationError as exc:  # pragma: no cover - message formatting
        raise ConfigError(i18n.t("err_config_invalid", exc=exc)) from exc


def load_config(path: Path) -> AppConfig:
    if not path.exists():
        return default_config()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ConfigError(i18n.t("err_config_unreadable", exc=exc)) from exc
    return merge_config(raw)


@dataclass(frozen=True)
class ProjectPaths:
    root: Path

    @property
    def data_dir(self) -> Path:
        return self.root / "data"

    @property
    def config_path(self) -> Path:
        return self.root / "config.json"

    @property
    def cache_dir(self) -> Path:
        return self.root / ".cache"

    @property
    def search_cache_dir(self) -> Path:
        return self.cache_dir / "search"

    @classmethod
    def resolve(cls, root: str | Path | None = None) -> ProjectPaths:
        if root is not None:
            base = Path(root)
        elif os.environ.get("HIKARI_HOME"):
            base = Path(os.environ["HIKARI_HOME"])  # type: ignore[arg-type]
        else:
            base = Path.cwd()
        return cls(base.expanduser().resolve())


class ConfigManager:
    """Thread-safe holder for the current config; mutations swap a new object in."""

    def __init__(self, path: Path, config: AppConfig | None = None):
        self.path = path
        self._lock = threading.RLock()
        self._config = config if config is not None else load_config(path)

    @property
    def config(self) -> AppConfig:
        with self._lock:
            return self._config

    def replace(self, config: AppConfig, *, persist: bool = True) -> AppConfig:
        validated = AppConfig.model_validate(config.model_dump())
        with self._lock:
            self._config = validated
            if persist:
                atomic_write_json(self.path, validated.model_dump())
        return validated

    def update(self, **sections: Any) -> AppConfig:
        """Shallow-merge top-level sections into a copy and persist it."""
        with self._lock:
            data = self._config.model_dump()
            for key, value in sections.items():
                if value is None:
                    continue
                if isinstance(value, dict) and isinstance(data.get(key), dict):
                    data[key] = _deep_merge(data[key], value)
                else:
                    data[key] = value
            new_config = AppConfig.model_validate(data)
            self._config = new_config
            atomic_write_json(self.path, new_config.model_dump())
            return new_config

    def reset(self, *, persist: bool = True) -> AppConfig:
        return self.replace(default_config(), persist=persist)
