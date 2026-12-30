"""Tiny TTL cache (in-memory + JSON files under .cache/search)."""

from __future__ import annotations

import copy
import json
import threading
import time
from pathlib import Path
from typing import Any

from .util import atomic_write_json


class SearchCache:
    def __init__(self, directory: Path):
        self.directory = Path(directory)
        self._mem: dict[str, tuple[float, list[dict[str, Any]]]] = {}
        self._lock = threading.Lock()

    def get(self, key: str) -> list[dict[str, Any]] | None:
        now = time.time()
        with self._lock:
            entry = self._mem.get(key)
            if entry is not None:
                if entry[0] > now:
                    return copy.deepcopy(entry[1])
                self._mem.pop(key, None)
        path = self.directory / f"{key}.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        expires_at = data.get("expires_at") if isinstance(data, dict) else None
        value = data.get("value") if isinstance(data, dict) else None
        if not isinstance(expires_at, (int, float)) or not isinstance(value, list) or expires_at <= now:
            return None
        with self._lock:
            self._mem[key] = (float(expires_at), value)
        return copy.deepcopy(value)

    def set(self, key: str, value: list[dict[str, Any]], ttl_sec: int) -> None:
        if ttl_sec <= 0:
            return
        expires_at = time.time() + ttl_sec
        stored = copy.deepcopy(value)
        with self._lock:
            self._mem[key] = (expires_at, stored)
        try:
            atomic_write_json(self.directory / f"{key}.json", {"expires_at": expires_at, "value": stored})
        except OSError:
            pass

    def clear(self) -> None:
        with self._lock:
            self._mem.clear()
        if self.directory.exists():
            for path in self.directory.glob("*.json"):
                try:
                    path.unlink()
                except OSError:
                    pass
