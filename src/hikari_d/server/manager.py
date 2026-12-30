"""Run the FastAPI + MCP app with uvicorn, either blocking (serve) or in a thread (TUI)."""

from __future__ import annotations

import asyncio
import os
import socket
import threading
import time
from pathlib import Path
from typing import Any

import uvicorn

from .. import i18n
from ..core import Core
from .api import create_app


def check_bindable(host: str, port: int) -> str | None:
    """Return an error message if ``host:port`` cannot be bound, else None."""
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    try:
        with socket.socket(family, socket.SOCK_STREAM) as sock:
            if os.name != "nt":
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((host, port))
    except OSError as exc:
        return str(exc)
    return None


def _log_config(log_file: Path) -> dict[str, Any]:
    log_file.parent.mkdir(parents=True, exist_ok=True)
    return {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {"default": {"format": "%(asctime)s %(levelname)s %(name)s: %(message)s"}},
        "handlers": {
            "file": {
                "class": "logging.FileHandler",
                "formatter": "default",
                "filename": str(log_file),
                "encoding": "utf-8",
            }
        },
        "loggers": {
            "uvicorn": {"handlers": ["file"], "level": "INFO", "propagate": False},
            "uvicorn.error": {"handlers": ["file"], "level": "INFO", "propagate": False},
            "uvicorn.access": {"handlers": ["file"], "level": "INFO", "propagate": False},
        },
    }


class ServerManager:
    """Owns an in-process uvicorn server running in a background thread.

    Uvicorn logs go to ``.cache/server.log`` (never to the terminal), so the TUI stays intact.
    """

    def __init__(self, core: Core):
        self.core = core
        self.log_file = core.paths.cache_dir / "server.log"
        self._lock = threading.RLock()
        self._server: uvicorn.Server | None = None
        self._thread: threading.Thread | None = None
        self._app: Any = None
        self.host: str | None = None
        self.port: int | None = None
        self.error: str | None = None

    @property
    def running(self) -> bool:
        with self._lock:
            return (
                self._server is not None
                and self._thread is not None
                and self._thread.is_alive()
                and bool(self._server.started)
            )

    def status(self) -> dict[str, Any]:
        with self._lock:
            running = self.running
            api_base = mcp_url = None
            if self.host is not None and self.port is not None:
                cfg = self.core.config.server
                host = "127.0.0.1" if self.host in ("0.0.0.0", "::", "") else self.host
                if ":" in host and not host.startswith("["):
                    host = f"[{host}]"
                base = f"http://{host}:{self.port}"
                prefix = "/" + cfg.api_prefix.strip("/") if cfg.api_prefix.strip("/") else ""
                path = cfg.mcp_path if cfg.mcp_path.startswith("/") else "/" + cfg.mcp_path
                api_base, mcp_url = f"{base}{prefix}", f"{base}{path}"
            return {
                "running": running,
                "host": self.host,
                "port": self.port,
                "api_base": api_base,
                "mcp_url": mcp_url,
                "error": self.error,
                "log_file": str(self.log_file),
            }

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> bool:
        with self._lock:
            if self.running:
                return True
            self._stop_locked()
            cfg = self.core.config.server
            bind_error = check_bindable(cfg.host, cfg.port)
            if bind_error:
                self.error = i18n.t("err_bind", host=cfg.host, port=cfg.port, detail=bind_error)
                self.host, self.port = cfg.host, cfg.port
                return False
            try:
                app = create_app(self.core)
            except Exception as exc:  # noqa: BLE001
                self.error = i18n.t("err_build_server", exc=exc)
                return False
            try:
                config = uvicorn.Config(
                    app,
                    host=cfg.host,
                    port=cfg.port,
                    log_config=_log_config(self.log_file),
                    access_log=True,
                    lifespan="on",
                )
                server = uvicorn.Server(config)
            except Exception as exc:  # noqa: BLE001
                self.error = i18n.t("err_uvicorn", exc=exc)
                return False
            thread = threading.Thread(
                target=self._run_server, args=(server,), name="hikari-server", daemon=True
            )
            self._server, self._thread, self._app = server, thread, app
            self.host, self.port = cfg.host, cfg.port
            self.error = None
            thread.start()

        deadline = time.time() + 8.0
        while time.time() < deadline:
            if server.started:
                break
            if not thread.is_alive():
                break
            time.sleep(0.05)
        with self._lock:
            if self._server is server and server.started and thread.is_alive():
                self.error = None
                return True
            if self._server is server:
                self.error = self.error or i18n.t("err_start_failed", log=self.log_file)
                self._stop_locked()
            return False

    def _run_server(self, server: uvicorn.Server) -> None:
        try:
            asyncio.run(server.serve())
        except SystemExit as exc:
            if self.error is None:
                self.error = i18n.t("err_server_exited", code=exc.code, log=self.log_file)
        except BaseException as exc:  # noqa: BLE001 - thread must never crash the app silently
            if self.error is None:
                self.error = i18n.t("err_server_crashed", exc=exc, log=self.log_file)
            try:
                self.log_file.parent.mkdir(parents=True, exist_ok=True)
                with self.log_file.open("a", encoding="utf-8") as fh:
                    fh.write(f"[ServerManager] {type(exc).__name__}: {exc}\n")
            except OSError:
                pass

    def _stop_locked(self) -> None:
        server, thread = self._server, self._thread
        self._server = None
        self._thread = None
        self._app = None
        if server is not None:
            server.should_exit = True
        if (
            thread is not None
            and thread.is_alive()
            and thread is not threading.current_thread()
        ):
            thread.join(timeout=6.0)
            if thread.is_alive() and self.error is None:
                self.error = i18n.t("err_stop_timeout")

    def stop(self) -> None:
        with self._lock:
            self._stop_locked()

    def restart(self) -> bool:
        with self._lock:
            self._stop_locked()
            self.error = None
            return self.start()
