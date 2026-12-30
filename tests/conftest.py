from __future__ import annotations

import json
import socket
from pathlib import Path
from typing import Any

import pytest

from hikari_d import i18n
from hikari_d.config import AppConfig, default_config
from hikari_d.core import Core


@pytest.fixture(autouse=True)
def _pin_language(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep tests deterministic regardless of the developer's OS language.

    Many tests assert Japanese strings, so the "auto" resolution must always
    pick Japanese here. ``_LANGUAGE`` is reset before each test (and restored
    afterwards) so a test that switches the language cannot leak state.
    """
    monkeypatch.setattr(i18n, "OS_LANGUAGE", "ja")
    monkeypatch.setattr(i18n, "_LANGUAGE", None)

SAMPLE_GLOSSARY: dict[str, Any] = {
    "name": "用語集",
    "description": "テスト用の用語集",
    "items": [
        {
            "id": "mcp",
            "title": "MCP (Model Context Protocol)",
            "content": "LLMアプリと外部ツールを接続するオープンプロトコル。HIKARI-D では /mcp で公開する。",
            "tags": ["protocol", "ai"],
            "url": "https://modelcontextprotocol.io",
        },
        {
            "id": "streamable-http",
            "title": "Streamable HTTP",
            "content": "MCP の標準トランスポート。単一の HTTP エンドポイントで POST / GET / DELETE を扱う。",
            "tags": ["mcp", "http"],
        },
    ],
}

SAMPLE_NOTES: dict[str, Any] = {
    "name": "メモ",
    "description": "手動メモ",
    "items": [
        {
            "id": "welcome",
            "title": "HIKARI-D へようこそ",
            "content": "このファイルは手動データのサンプルです。検索結果は REST API と MCP でエージェントに渡せます。",
            "tags": ["guide"],
        }
    ],
}


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def manual_only_config(**server_overrides: Any) -> AppConfig:
    """Default config with every web provider disabled (tests never touch the network by accident)."""
    cfg = default_config()
    for provider in cfg.providers.values():
        provider.enabled = False
    cfg.server.autostart = False
    for key, value in server_overrides.items():
        setattr(cfg.server, key, value)
    return cfg


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture
def home(tmp_path: Path) -> Path:
    write_json(tmp_path / "data" / "glossary.json", SAMPLE_GLOSSARY)
    write_json(tmp_path / "data" / "notes.json", SAMPLE_NOTES)
    return tmp_path


@pytest.fixture
def core(home: Path) -> Core:
    return Core(home, config=manual_only_config())
