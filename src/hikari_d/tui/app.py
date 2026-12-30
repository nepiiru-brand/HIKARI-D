"""HIKARI-D Textual TUI: search, source filtering, manual note editing, settings, in-process server."""

from __future__ import annotations

import asyncio
from typing import Any

from rich.text import Text
from textual import events, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.timer import Timer
from textual.widgets import Footer, Input, ListView, Static

from .. import i18n
from ..config import AppConfig
from ..core import Core
from ..models import SearchResponse, SearchResult, SourceInfo
from ..server.manager import ServerManager
from .screens import ConfirmScreen, HelpScreen, ItemEditorScreen, SettingsScreen
from .translate import translate_bindings
from .widgets import ResultListItem, SourceListItem

# (binding.key, binding.action) -> i18n key for the footer description.
_BINDING_DESCRIPTIONS: dict[tuple[str, str], str] = {
    ("slash", "focus_search"): "binding_search",
    ("a", "add_item"): "binding_add",
    ("ctrl+n", "add_item"): "binding_add",
    ("e", "edit_item"): "binding_edit",
    ("d", "delete_item"): "binding_delete",
    ("s", "settings"): "binding_settings",
    ("f2", "settings"): "binding_settings",
    ("r", "refresh"): "binding_reload",
    ("ctrl+r", "restart_server"): "binding_restart_server",
    ("f1", "help"): "binding_help",
    ("escape", "focus_search"): "binding_focus_search",
    ("down", "focus_results_down"): "binding_focus_results",
    ("l", "toggle_language"): "binding_toggle_language",
}

# Placeholder state so the message can be re-rendered after a language switch:
# "initial" | "error" (exc text) | "no_results" (query + source errors).
_PLACEHOLDER_INITIAL = "initial"


class HikariApp(App):
    CSS_PATH = "styles.tcss"
    TITLE = "HIKARI-D"
    ENABLE_COMMAND_PALETTE = False
    LIVE_SEARCH_DEBOUNCE = 0.4  # 入力停止から自動検索までの秒数

    BINDINGS = [
        Binding("slash", "focus_search", "検索", show=True),
        Binding("a", "add_item", "追加", show=True),
        Binding("ctrl+n", "add_item", "追加", show=False, priority=True),
        Binding("e", "edit_item", "編集", show=False),
        Binding("d", "delete_item", "削除", show=False),
        Binding("s", "settings", "設定", show=True),
        Binding("f2", "settings", "設定", show=False),
        Binding("r", "refresh", "再読込", show=True),
        Binding("ctrl+r", "restart_server", "サーバー再起動", show=False),
        Binding("f1", "help", "ヘルプ", show=True),
        Binding("l", "toggle_language", "言語切替", show=True),
        Binding("escape", "focus_search", "検索へ", show=False),
        Binding("down", "focus_results_down", "結果へ", show=False),
    ]

    def __init__(self, core: Core, *, autostart: bool | None = None) -> None:
        super().__init__()
        self.core = core
        self.server_manager = ServerManager(core)
        self._autostart = core.config.server.autostart if autostart is None else autostart
        self._sources: list[SourceInfo] = []
        self._results: list[SearchResult] = []
        self._last_response: SearchResponse | None = None
        self._has_searched = False
        self._focus_results_on_arrival = False
        self._detail_token = 0
        self._detail_result_id: str | None = None
        self._topbar_state: tuple[Any, ...] | None = None
        self._live_search_gen = 0
        self._live_timer: Timer | None = None
        self._placeholder_kind = _PLACEHOLDER_INITIAL
        self._placeholder_data: dict[str, Any] = {}
        self.sub_title = i18n.t("app_subtitle")
        self._refresh_binding_descriptions()

    # ------------------------------------------------------------------ layout
    def compose(self) -> ComposeResult:
        yield Static(id="topbar", markup=False)
        with Horizontal(id="body"):
            with Vertical(id="sidebar"):
                yield Static(i18n.t("sidebar_title"), id="sidebar-title", markup=False)
                yield ListView(id="sources-list")
            with Vertical(id="main"):
                with Horizontal(id="search-row"):
                    yield Input(
                        placeholder=i18n.t("search_placeholder"),
                        id="search-input",
                    )
                yield Static(id="status-line", markup=False)
                with Horizontal(id="content-row"):
                    with Vertical(id="results-pane"):
                        yield Static(
                            i18n.t("results_title"), id="results-title", markup=False
                        )
                        yield Static(i18n.t("initial_placeholder"), id="results-placeholder", markup=False)
                        yield ListView(id="results-list")
                    with Vertical(id="detail-pane"):
                        yield Static(i18n.t("detail_title"), id="detail-title", markup=False)
                        with VerticalScroll(id="detail-scroll"):
                            yield Static(i18n.t("initial_detail"), id="detail", markup=False)
        yield Footer()

    async def on_mount(self) -> None:
        self.query_one("#detail-scroll", VerticalScroll).can_focus = False
        self.query_one("#results-list", ListView).display = False
        await self._refresh_sources_list()
        self._update_idle_status()
        self._refresh_topbar(force=True)
        self.query_one("#search-input", Input).focus()
        self.set_interval(1.5, self._refresh_topbar)
        if self._autostart:
            self._server_worker("start")

    def on_unmount(self) -> None:
        self.server_manager.stop()

    # ------------------------------------------------------------------ i18n
    def _refresh_binding_descriptions(self) -> None:
        """Rebuild the app-level binding descriptions in the active language."""
        translate_bindings(self, _BINDING_DESCRIPTIONS, i18n.t)
        self.refresh_bindings()

    def action_toggle_language(self) -> None:
        """Toggle ja/en at runtime and persist the choice to config.json."""
        if self._is_modal_open():
            return
        current = i18n.get_language()
        nxt = "en" if current == "ja" else "ja"
        new_config = self.core.config.model_copy(deep=True)
        new_config.ui.language = nxt
        try:
            self.core.replace_config(new_config)
        except Exception as exc:  # noqa: BLE001
            self.notify(
                i18n.t("notify_settings_save_failed", exc=exc), severity="error", timeout=6
            )
            return
        self._apply_language()
        lang_name = i18n.t("lang_ja_name" if nxt == "ja" else "lang_en_name")
        self.notify(i18n.t("notify_lang_switched", lang=lang_name), timeout=3)

    def _apply_language(self) -> None:
        """Re-render everything visible in the active language (state is preserved)."""
        self.sub_title = i18n.t("app_subtitle")
        self._refresh_binding_descriptions()
        self.query_one("#sidebar-title", Static).update(i18n.t("sidebar_title"))
        self.query_one("#results-title", Static).update(i18n.t("results_title"))
        self._search_input.placeholder = i18n.t("search_placeholder")
        for list_view, widget_cls in ((self._sources_list, SourceListItem), (self._results_list, ResultListItem)):
            for item in list_view.children:
                if isinstance(item, widget_cls):
                    item.refresh_text()
        # Placeholder message (initial / search error / no results).
        placeholder = self.query_one("#results-placeholder", Static)
        if self._placeholder_kind == "error":
            placeholder.update(
                i18n.t("search_error_placeholder", exc=self._placeholder_data.get("exc", ""))
            )
        elif self._placeholder_kind == "no_results":
            message = i18n.t("no_results_message", query=self._placeholder_data.get("query", ""))
            errors = self._last_response.errors if self._last_response else []
            if errors:
                message += "\n\n" + "\n".join(f"! {e.source}: {e.message}" for e in errors)
            placeholder.update(message)
        else:
            placeholder.update(i18n.t("initial_placeholder"))
        # Detail pane: initial message, or re-render the current selection.
        if self._detail_result_id is None:
            self._render_initial_detail()
        else:
            result = next(
                (r for r in self._results if r.id == self._detail_result_id), None
            )
            if result is not None:
                self._show_result_detail(result)
            else:
                self._render_initial_detail()
        # Status line.
        if self._has_searched and self._last_response is not None:
            self._set_status_response(self._last_response)
        else:
            self._update_idle_status()

    # ------------------------------------------------------------------ widget helpers
    @property
    def _sources_list(self) -> ListView:
        return self.query_one("#sources-list", ListView)

    @property
    def _results_list(self) -> ListView:
        return self.query_one("#results-list", ListView)

    @property
    def _search_input(self) -> Input:
        return self.query_one("#search-input", Input)

    def _is_modal_open(self) -> bool:
        return isinstance(self.screen, ModalScreen)

    # ------------------------------------------------------------------ topbar / status
    def _refresh_topbar(self, force: bool = False) -> None:
        status = self.server_manager.status()
        enabled = sum(1 for s in self._sources if s.enabled)
        total = len(self._sources)
        state = (
            status["running"],
            status["host"],
            status["port"],
            status["error"],
            enabled,
            total,
            self.core.config.server.api_prefix,
            self.core.config.server.mcp_path,
        )
        if not force and state == self._topbar_state:
            return
        self._topbar_state = state

        text = Text(no_wrap=True, overflow="ellipsis")
        text.append(" HIKARI-D", style="bold")
        text.append(i18n.t("app_subtitle"), style="bold")
        text.append("   ")
        if status["running"]:
            cfg = self.core.config.server
            text.append("● ", style="bold green")
            text.append(i18n.t("topbar_running", port=status["port"]), style="bold")
            text.append(f"  REST {cfg.api_prefix} · MCP {status['mcp_url']}", style="dim")
        elif status["error"]:
            text.append("✖ ", style="bold red")
            text.append(i18n.t("topbar_start_failed"), style="bold red")
            text.append("  " + str(status["error"]), style="red")
        else:
            text.append("○ ", style="dim")
            text.append(i18n.t("topbar_stopped"), style="dim")
        text.append("   " + i18n.t("topbar_sources", enabled=enabled, total=total), style="dim")
        self.query_one("#topbar", Static).update(text)

    def _update_idle_status(self) -> None:
        enabled = sum(1 for s in self._sources if s.enabled)
        unavailable = sum(1 for s in self._sources if not s.available)
        text = Text(no_wrap=True, overflow="ellipsis")
        text.append(i18n.t("idle_sources_enabled", n=enabled), style="dim")
        if unavailable:
            text.append(i18n.t("idle_unavailable", n=unavailable), style="dim")
        text.append(i18n.t("idle_hint"), style="dim")
        self.query_one("#status-line", Static).update(text)

    def _set_status(self, text: Text) -> None:
        self.query_one("#status-line", Static).update(text)

    def _set_status_searching(self, query: str) -> None:
        text = Text(no_wrap=True, overflow="ellipsis")
        text.append(i18n.t("status_searching"), style="bold yellow")
        text.append(f"「{query}」")
        self._set_status(text)

    def _set_status_error(self, message: str) -> None:
        text = Text(no_wrap=True, overflow="ellipsis")
        text.append(i18n.t("status_error_prefix"), style="bold red")
        text.append(message, style="red")
        self._set_status(text)

    def _set_status_response(self, response: SearchResponse) -> None:
        text = Text(no_wrap=True, overflow="ellipsis")
        text.append(i18n.t("count_items", n=len(response.results)), style="bold")
        text.append(f" · {response.took_ms}ms")
        text.append(i18n.t("status_sources_searched", n=len(response.sources)))
        if response.cached:
            text.append(i18n.t("status_cached"), style="dim")
        if response.errors:
            text.append("   ⚠ ", style="bold yellow")
            text.append(
                " / ".join(f"{e.source}: {e.message}" for e in response.errors), style="yellow"
            )
        self._set_status(text)

    # ------------------------------------------------------------------ sources list
    async def _refresh_sources_list(self, keep_index: int | None = None) -> None:
        lv = self._sources_list
        if keep_index is None and isinstance(lv.index, int):
            keep_index = lv.index
        try:
            self._sources = self.core.list_sources()
        except Exception as exc:  # noqa: BLE001
            self._sources = []
            self.notify(i18n.t("notify_sources_load_failed", exc=exc), severity="error")
        await lv.clear()
        items = [SourceListItem(info, i) for i, info in enumerate(self._sources)]
        if items:
            await lv.extend(items)
            idx = 0 if keep_index is None else max(0, min(keep_index, len(items) - 1))
            lv.index = idx
        self._refresh_topbar()

    # ------------------------------------------------------------------ search
    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "search-input":
            self._focus_results_on_arrival = False
            self._schedule_live_search()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id != "search-input":
            return
        event.stop()
        query = event.value.strip()
        if not query:
            self.notify(i18n.t("notify_search_empty"), severity="warning")
            return
        self._start_search(query, focus_results=True)

    # ------------------------------------------------------------------ live search
    def _schedule_live_search(self) -> None:
        """入力停止から LIVE_SEARCH_DEBOUNCE 秒後に自動検索する（Enter は即時検索のまま）。"""
        if self._is_modal_open():
            return
        if self._live_timer is not None:
            self._live_timer.stop()
        query = self._search_input.value.strip()
        self._live_search_gen += 1
        gen = self._live_search_gen
        self._live_timer = self.set_timer(
            self.LIVE_SEARCH_DEBOUNCE, lambda: self._live_search_tick(gen, query)
        )

    def _live_search_tick(self, gen: int, query: str) -> None:
        if gen != self._live_search_gen or self._is_modal_open():
            return  # 新しい編集か明示的な検索が先行した
        current = self._search_input.value.strip()
        if current != query:
            return
        if not current:
            self._reset_to_idle()
            return
        self._start_search(current, focus_results=False)

    def _reset_to_idle(self) -> None:
        """クエリが空になったとき初期表示へ戻す。"""
        self._has_searched = False
        self._focus_results_on_arrival = False
        self._results = []
        self._last_response = None
        self._placeholder_kind = _PLACEHOLDER_INITIAL
        self._placeholder_data = {}
        placeholder = self.query_one("#results-placeholder", Static)
        placeholder.update(i18n.t("initial_placeholder"))
        placeholder.display = True
        self._results_list.display = False
        self._render_initial_detail()
        self._update_idle_status()

    def _start_search(self, query: str, *, focus_results: bool) -> None:
        self._live_search_gen += 1  # 保留中のライブ検索タイマーを無効化
        self._has_searched = True
        self._focus_results_on_arrival = focus_results
        self._set_status_searching(query)
        self._run_search_worker(query)

    @work(exclusive=True, group="search")
    async def _run_search_worker(self, query: str) -> None:
        try:
            response = await self.core.search(query)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            if self._search_input.value.strip() == query:
                self._placeholder_kind = "error"
                self._placeholder_data = {"exc": str(exc)}
                self._show_placeholder(i18n.t("search_error_placeholder", exc=exc))
                self._set_status_error(str(exc))
            return
        if self._search_input.value.strip() != query:
            return  # the user edited the query while the search was running
        self._last_response = response
        self._results = list(response.results)
        await self._render_results(response, query)
        self._set_status_response(response)
        if self._results and (self._focus_results_on_arrival or self.focused is None):
            self._focus_results_on_arrival = False
            self._results_list.focus()

    def _show_placeholder(self, message: str) -> None:
        placeholder = self.query_one("#results-placeholder", Static)
        placeholder.update(message)
        placeholder.display = True
        self._results_list.display = False
        self._results = []
        # Hiding a focused ListView drops focus; return it to the search box.
        if self.focused is None or self.focused is self._results_list:
            self._search_input.focus()

    def _no_results_message(self, query: str, response: SearchResponse) -> str:
        message = i18n.t("no_results_message", query=query)
        if response.errors:
            message += "\n\n" + "\n".join(f"! {e.source}: {e.message}" for e in response.errors)
        return message

    async def _render_results(self, response: SearchResponse, query: str) -> None:
        if not response.results:
            self._placeholder_kind = "no_results"
            self._placeholder_data = {"query": query}
            self._show_placeholder(self._no_results_message(query, response))
            self._render_initial_detail(i18n.t("no_results_detail"))
            return
        lv = self._results_list
        await lv.clear()
        items = [ResultListItem(result, i) for i, result in enumerate(self._results)]
        lv.display = True
        self.query_one("#results-placeholder", Static).display = False
        await lv.extend(items)
        lv.index = 0
        try:
            lv.scroll_home(animate=False)
        except Exception:
            pass
        # Make sure the detail pane shows the first result even if Highlighted did not fire.
        self._show_result_detail(self._results[0])

    # ------------------------------------------------------------------ detail pane
    def _scroll_detail_top(self) -> None:
        try:
            self.query_one("#detail-scroll", VerticalScroll).scroll_home(animate=False)
        except Exception:
            pass

    def _render_initial_detail(self, message: str | None = None) -> None:
        self._detail_token += 1
        self._detail_result_id = None
        self.query_one("#detail", Static).update(message or i18n.t("initial_detail"))
        self._scroll_detail_top()

    def _build_detail(
        self,
        result: SearchResult,
        *,
        body: str | None = None,
        note: str | None = None,
        error: str | None = None,
    ) -> Text:
        text = Text()
        text.append(result.title + "\n", style="bold")
        kind = i18n.t("kind_manual" if result.kind == "manual" else "kind_web")
        text.append(i18n.t("detail_source"), style="dim")
        text.append(
            f"{kind} / {result.source_name}",
            style="bold magenta" if result.kind == "manual" else "bold cyan",
        )
        text.append(f"  ({result.source})\n", style="dim")
        if result.url:
            text.append(i18n.t("detail_url"), style="dim")
            text.append(result.url + "\n", style="cyan underline")
        if result.tags:
            text.append(i18n.t("detail_tags"), style="dim")
            text.append(", ".join(result.tags) + "\n")
        if result.published_at:
            text.append(i18n.t("detail_date"), style="dim")
            text.append(result.published_at + "\n")
        meta_line = i18n.t("detail_retrieved", ts=result.retrieved_at, score=f"{result.score:.0f}")
        if result.meta.get("cached"):
            meta_line += "   [cache]"
        text.append(meta_line + "\n", style="dim")
        text.append("─" * 36 + "\n", style="dim")
        content = body if body is not None else (result.content or result.snippet or i18n.t("detail_no_body"))
        text.append(content.rstrip() + "\n")
        if error:
            text.append("\n⚠ " + i18n.t("detail_body_error") + error + "\n", style="red")
        elif note:
            text.append("\n" + note + "\n", style="dim italic")
        return text

    def _show_result_detail(self, result: SearchResult) -> None:
        self._detail_token += 1
        self._detail_result_id = result.id
        if result.kind == "manual":
            body = result.content
            note: str | None = None
            if body is None:
                try:
                    body = self.core.get_item(result.id).content
                except Exception as exc:  # noqa: BLE001
                    body = result.snippet or ""
                    note = i18n.t("detail_fulltext_failed", exc=exc)
            text = self._build_detail(result, body=body, note=note)
        else:
            note = (
                i18n.t("detail_snippet_note")
                if result.url
                else None
            )
            text = self._build_detail(result, body=result.snippet or i18n.t("detail_no_snippet"), note=note)
        self.query_one("#detail", Static).update(text)
        self._scroll_detail_top()

    def _fetch_detail(self, result: SearchResult) -> None:
        if not result.url:
            return
        self._detail_token += 1
        token = self._detail_token
        self._detail_result_id = result.id
        self.query_one("#detail", Static).update(
            self._build_detail(result, body=result.snippet or "", note=i18n.t("detail_fetching"))
        )
        self._scroll_detail_top()
        self._fetch_detail_worker(result, token)

    @work(exclusive=True, group="detail")
    async def _fetch_detail_worker(self, result: SearchResult, token: int) -> None:
        url = result.url or ""
        try:
            fetched = await self.core.read_url(url, max_chars=6000)
            body = fetched.content
            note: str | None = i18n.t(
                "detail_fetched",
                engine=fetched.engine,
                final_url=fetched.final_url,
                fetched_at=fetched.fetched_at,
            )
            error: str | None = None
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            body = result.snippet or ""
            note = None
            error = str(exc)
        if token != self._detail_token:
            return
        self.query_one("#detail", Static).update(
            self._build_detail(result, body=body, note=note, error=error)
        )
        self._scroll_detail_top()

    # ------------------------------------------------------------------ list events / keys
    def on_list_view_highlighted(self, event: ListView.Highlighted) -> None:
        if event.list_view.id != "results-list":
            return
        idx = event.list_view.index
        if idx is None or not (0 <= idx < len(self._results)):
            return
        self._show_result_detail(self._results[idx])

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        if event.list_view.id == "sources-list":
            self.action_toggle_source()
            return
        if event.list_view.id != "results-list":
            return
        idx = event.index
        if idx is None or not (0 <= idx < len(self._results)):
            return
        result = self._results[idx]
        if result.kind == "web" and result.url:
            self._fetch_detail(result)

    async def on_key(self, event: events.Key) -> None:
        if self._is_modal_open():
            return
        if event.key == "space" and self.focused is self._sources_list:
            event.stop()
            event.prevent_default()
            self.action_toggle_source()

    def _selected_result(self) -> SearchResult | None:
        idx = self._results_list.index
        if idx is None or not (0 <= idx < len(self._results)):
            return None
        return self._results[idx]

    # ------------------------------------------------------------------ actions
    def action_focus_search(self) -> None:
        if self._is_modal_open():
            return
        widget = self._search_input
        widget.focus()
        widget.cursor_position = len(widget.value)

    def action_focus_results_down(self) -> None:
        if self._is_modal_open():
            return
        if self.focused is self._search_input and self._results:
            self._results_list.focus()

    def action_toggle_source(self) -> None:
        if self._is_modal_open():
            return
        idx = self._sources_list.index
        if idx is None or not (0 <= idx < len(self._sources)):
            return
        self._toggle_source_worker(idx)

    @work(exclusive=True, group="toggle")
    async def _toggle_source_worker(self, idx: int) -> None:
        if not (0 <= idx < len(self._sources)):
            return
        info = self._sources[idx]
        if not info.available:
            self.notify(
                i18n.t("notify_source_unavailable", reason=info.reason or info.id),
                severity="warning",
                timeout=5,
            )
            return
        try:
            self.core.set_source_enabled(info.id, not info.enabled)
        except Exception as exc:  # noqa: BLE001
            self.notify(i18n.t("notify_toggle_failed", exc=exc), severity="error")
            return
        await self._refresh_sources_list(keep_index=idx)
        query = self._search_input.value.strip()
        if self._has_searched and query:
            self._start_search(query, focus_results=False)
        else:
            self._update_idle_status()

    def action_refresh(self) -> None:
        if self._is_modal_open():
            return
        self._refresh_worker()

    @work(exclusive=True, group="refresh")
    async def _refresh_worker(self) -> None:
        await self._refresh_sources_list()
        query = self._search_input.value.strip()
        if self._has_searched and query:
            self._start_search(query, focus_results=False)
            self.notify(i18n.t("notify_reloaded_data"), timeout=2)
        else:
            self._update_idle_status()
            self.notify(i18n.t("notify_reloaded_sources"), timeout=2)

    # --- manual item CRUD
    def action_add_item(self) -> None:
        if self._is_modal_open():
            return
        stems = [s.id.split(":", 1)[1] for s in self._sources if s.kind == "manual" and ":" in s.id]
        screen = ItemEditorScreen(
            default_source="notes",
            manual_sources=stems,
            reserved_names=list(self.core.providers),
        )
        self.push_screen(screen, self._on_add_editor_closed)

    def _on_add_editor_closed(self, data: dict[str, Any] | None) -> None:
        if not data:
            return
        try:
            item = self.core.add_item(
                data["source"],
                title=data["title"],
                content=data["content"],
                tags=data.get("tags"),
                url=data.get("url"),
            )
        except Exception as exc:  # noqa: BLE001
            self.notify(i18n.t("notify_save_failed", exc=exc), severity="error", timeout=6)
            return
        self.notify(i18n.t("notify_saved", id=item.id), timeout=3)
        self._after_manual_change()

    def action_edit_item(self) -> None:
        if self._is_modal_open():
            return
        result = self._selected_result()
        if result is None:
            self.notify(i18n.t("notify_edit_select"), severity="warning", timeout=4)
            return
        if result.kind != "manual":
            self.notify(i18n.t("notify_web_not_editable"), severity="warning", timeout=4)
            return
        try:
            item = self.core.get_item(result.id)
        except Exception as exc:  # noqa: BLE001
            self.notify(i18n.t("notify_item_load_failed", exc=exc), severity="error")
            return
        screen = ItemEditorScreen(existing=item, reserved_names=list(self.core.providers))
        self.push_screen(screen, self._on_edit_editor_closed)

    def _on_edit_editor_closed(self, data: dict[str, Any] | None) -> None:
        if not data or not data.get("id"):
            return
        try:
            item = self.core.update_item(
                data["id"],
                title=data["title"],
                content=data["content"],
                tags=data.get("tags"),
                url=(data.get("url") or ""),
            )
        except Exception as exc:  # noqa: BLE001
            self.notify(i18n.t("notify_update_failed", exc=exc), severity="error", timeout=6)
            return
        self.notify(i18n.t("notify_updated", id=item.id), timeout=3)
        self._after_manual_change()

    def action_delete_item(self) -> None:
        if self._is_modal_open():
            return
        result = self._selected_result()
        if result is None:
            self.notify(i18n.t("notify_delete_select"), severity="warning", timeout=4)
            return
        if result.kind != "manual":
            self.notify(i18n.t("notify_web_not_deletable"), severity="warning", timeout=4)
            return
        message = i18n.t(
            "confirm_delete_message", title=result.title, id=result.id
        )
        self.push_screen(
            ConfirmScreen(message, confirm_label=i18n.t("confirm_delete_label")),
            lambda ok: self._on_delete_confirmed(bool(ok), result),
        )

    def _on_delete_confirmed(self, ok: bool, result: SearchResult) -> None:
        if not ok:
            return
        try:
            self.core.delete_item(result.id)
        except Exception as exc:  # noqa: BLE001
            self.notify(i18n.t("notify_delete_failed", exc=exc), severity="error", timeout=6)
            return
        self.notify(i18n.t("notify_deleted", id=result.id), timeout=3)
        self._after_manual_change()

    def _after_manual_change(self) -> None:
        self._after_change_worker()

    @work(exclusive=True, group="after-change")
    async def _after_change_worker(self) -> None:
        await self._refresh_sources_list()
        query = self._search_input.value.strip()
        if self._has_searched and query:
            self._start_search(query, focus_results=False)
        else:
            self._update_idle_status()

    # --- settings / server / help
    def action_settings(self) -> None:
        if self._is_modal_open():
            return
        self.push_screen(SettingsScreen(self.core.config), self._on_settings_closed)

    def _on_settings_closed(self, new_config: AppConfig | None) -> None:
        if new_config is None:
            return
        old_lang = i18n.get_language()
        try:
            self.core.replace_config(new_config)
        except Exception as exc:  # noqa: BLE001
            self.notify(i18n.t("notify_settings_save_failed", exc=exc), severity="error", timeout=6)
            return
        if i18n.get_language() != old_lang:
            self._apply_language()
        self._topbar_state = None
        self._post_settings_worker()

    @work(exclusive=True, group="settings")
    async def _post_settings_worker(self) -> None:
        await self._refresh_sources_list()
        self._refresh_topbar(force=True)
        self.notify(i18n.t("notify_settings_saved"), timeout=3)
        query = self._search_input.value.strip()
        if self._has_searched and query:
            self._start_search(query, focus_results=False)
        else:
            self._update_idle_status()
        should_run = self.server_manager.running or self.core.config.server.autostart
        if should_run:
            self._server_worker("restart")
        else:
            self._refresh_topbar(force=True)

    def action_restart_server(self) -> None:
        if self._is_modal_open():
            return
        self._server_worker("restart")

    @work(thread=True, group="server", exclusive=False)
    def _server_worker(self, mode: str) -> None:
        if mode == "restart":
            ok = self.server_manager.restart()
        else:
            ok = self.server_manager.start()
        try:
            self.call_from_thread(self._after_server_action, ok)
        except Exception:
            pass

    def _after_server_action(self, ok: bool) -> None:
        self._refresh_topbar(force=True)
        status = self.server_manager.status()
        if ok and status["running"]:
            self.notify(
                i18n.t(
                    "notify_server_running",
                    api_base=status["api_base"],
                    mcp_url=status["mcp_url"],
                ),
                title=i18n.t("notify_server_title"),
                timeout=3,
            )
        else:
            self.notify(
                status.get("error") or i18n.t("notify_server_failed"),
                title=i18n.t("notify_server_error_title"),
                severity="error",
                timeout=8,
            )

    def action_help(self) -> None:
        if self._is_modal_open():
            return
        home = str(self.core.paths.root).replace('"', "'")
        self.push_screen(
            HelpScreen(
                self.core.api_base(),
                f"{self.core.public_base_url()}/docs",
                self.core.mcp_url(),
                f'hikari mcp --home "{home}"',
            )
        )