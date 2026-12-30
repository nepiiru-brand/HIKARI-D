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

from ..config import AppConfig
from ..core import Core
from ..models import SearchResponse, SearchResult, SourceInfo
from ..server.manager import ServerManager
from .screens import ConfirmScreen, HelpScreen, ItemEditorScreen, SettingsScreen
from .widgets import ResultListItem, SourceListItem

INITIAL_DETAIL = """HIKARI-D 情報ハブ

・上の検索ボックスに文字を打つと自動で検索します（Enter ですぐ検索）
・左の「出典」で Space を押すと、検索対象のソースを ON / OFF
・結果を ↑↓ で選ぶと右にプレビュー、Enter で本文表示（Web は本文を取得）
・a: メモ追加 / e: 編集 / d: 削除 / s: 設定 / F1: ヘルプ / Ctrl+Q: 終了
"""

INITIAL_PLACEHOLDER = """ここに検索結果が表示されます。

検索ボックスに文字を打つと自動で検索します（ライブ検索・約0.4秒デバウンス）。
左の出典（Space で切替）で検索対象を絞れます。

a: メモ追加    s: 設定    F1: ヘルプ
"""


class HikariApp(App):
    CSS_PATH = "styles.tcss"
    TITLE = "HIKARI-D"
    SUB_TITLE = "情報ハブ"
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

    # ------------------------------------------------------------------ layout
    def compose(self) -> ComposeResult:
        yield Static(id="topbar", markup=False)
        with Horizontal(id="body"):
            with Vertical(id="sidebar"):
                yield Static("出典 SOURCES (Space: 切替)", id="sidebar-title", markup=False)
                yield ListView(id="sources-list")
            with Vertical(id="main"):
                with Horizontal(id="search-row"):
                    yield Input(
                        placeholder="キーワードを入力すると自動検索（/ でここへ）",
                        id="search-input",
                    )
                yield Static(id="status-line", markup=False)
                with Horizontal(id="content-row"):
                    with Vertical(id="results-pane"):
                        yield Static(
                            "検索結果 (↑↓: 選択 / Enter: 本文)", id="results-title", markup=False
                        )
                        yield Static(INITIAL_PLACEHOLDER, id="results-placeholder", markup=False)
                        yield ListView(id="results-list")
                    with Vertical(id="detail-pane"):
                        yield Static("詳細", id="detail-title", markup=False)
                        with VerticalScroll(id="detail-scroll"):
                            yield Static(INITIAL_DETAIL, id="detail", markup=False)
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
        text.append(" 情報ハブ", style="bold")
        text.append("   ")
        if status["running"]:
            cfg = self.core.config.server
            text.append("● ", style="bold green")
            text.append(f"API :{status['port']} 稼働中", style="bold")
            text.append(f"  REST {cfg.api_prefix} · MCP {status['mcp_url']}", style="dim")
        elif status["error"]:
            text.append("✖ ", style="bold red")
            text.append("サーバー起動失敗", style="bold red")
            text.append("  " + str(status["error"]), style="red")
        else:
            text.append("○ ", style="dim")
            text.append("サーバー停止", style="dim")
        text.append(f"   出典 {enabled}/{total} 有効", style="dim")
        self.query_one("#topbar", Static).update(text)

    def _update_idle_status(self) -> None:
        enabled = sum(1 for s in self._sources if s.enabled)
        unavailable = sum(1 for s in self._sources if not s.available)
        text = Text(no_wrap=True, overflow="ellipsis")
        text.append(f"有効ソース {enabled}件", style="dim")
        if unavailable:
            text.append(f" / 利用不可 {unavailable}件（理由は左ペイン）", style="dim")
        text.append("  —  出典を絞るには左ペインで Space", style="dim")
        self.query_one("#status-line", Static).update(text)

    def _set_status(self, text: Text) -> None:
        self.query_one("#status-line", Static).update(text)

    def _set_status_searching(self, query: str) -> None:
        text = Text(no_wrap=True, overflow="ellipsis")
        text.append("検索中… ", style="bold yellow")
        text.append(f"「{query}」")
        self._set_status(text)

    def _set_status_error(self, message: str) -> None:
        text = Text(no_wrap=True, overflow="ellipsis")
        text.append("エラー: ", style="bold red")
        text.append(message, style="red")
        self._set_status(text)

    def _set_status_response(self, response: SearchResponse) -> None:
        text = Text(no_wrap=True, overflow="ellipsis")
        text.append(f"{len(response.results)}件", style="bold")
        text.append(f" · {response.took_ms}ms · 検索 {len(response.sources)}ソース")
        if response.cached:
            text.append(" · キャッシュ含む", style="dim")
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
            self.notify(f"ソース一覧を読み込めません: {exc}", severity="error")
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
            self.notify("検索キーワードを入力してください", severity="warning")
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
        placeholder = self.query_one("#results-placeholder", Static)
        placeholder.update(INITIAL_PLACEHOLDER)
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
                self._show_placeholder(f"検索でエラーが発生しました:\n\n{exc}")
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

    async def _render_results(self, response: SearchResponse, query: str) -> None:
        if not response.results:
            message = f"「{query}」に一致する結果はありませんでした。\n\nクエリを変えるか、左の出典を増やしてください。"
            if response.errors:
                message += "\n\n" + "\n".join(f"! {e.source}: {e.message}" for e in response.errors)
            self._show_placeholder(message)
            self._render_initial_detail(
                "一致する結果がありませんでした。\n\n検索ボックス（/ または Esc）でクエリを変えるか、\n左の出典を Space で増やしてみてください。"
            )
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
        self.query_one("#detail", Static).update(message or INITIAL_DETAIL)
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
        kind = "手動" if result.kind == "manual" else "Web"
        text.append("出典: ", style="dim")
        text.append(
            f"{kind} / {result.source_name}",
            style="bold magenta" if result.kind == "manual" else "bold cyan",
        )
        text.append(f"  ({result.source})\n", style="dim")
        if result.url:
            text.append("URL: ", style="dim")
            text.append(result.url + "\n", style="cyan underline")
        if result.tags:
            text.append("タグ: ", style="dim")
            text.append(", ".join(result.tags) + "\n")
        if result.published_at:
            text.append("日付: ", style="dim")
            text.append(result.published_at + "\n")
        meta_line = f"取得: {result.retrieved_at}   score {result.score:.0f}"
        if result.meta.get("cached"):
            meta_line += "   [cache]"
        text.append(meta_line + "\n", style="dim")
        text.append("─" * 36 + "\n", style="dim")
        content = body if body is not None else (result.content or result.snippet or "(本文なし)")
        text.append(content.rstrip() + "\n")
        if error:
            text.append("\n⚠ 本文を取得できませんでした: " + error + "\n", style="red")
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
                    note = f"全文を読み込めませんでした: {exc}"
            text = self._build_detail(result, body=body, note=note)
        else:
            note = (
                "スニペット表示中 — Enter で本文を取得します (read_url)"
                if result.url
                else None
            )
            text = self._build_detail(result, body=result.snippet or "(スニペットなし)", note=note)
        self.query_one("#detail", Static).update(text)
        self._scroll_detail_top()

    def _fetch_detail(self, result: SearchResult) -> None:
        if not result.url:
            return
        self._detail_token += 1
        token = self._detail_token
        self._detail_result_id = result.id
        self.query_one("#detail", Static).update(
            self._build_detail(result, body=result.snippet or "", note="本文を取得中… (read_url)")
        )
        self._scroll_detail_top()
        self._fetch_detail_worker(result, token)

    @work(exclusive=True, group="detail")
    async def _fetch_detail_worker(self, result: SearchResult, token: int) -> None:
        url = result.url or ""
        try:
            fetched = await self.core.read_url(url, max_chars=6000)
            body = fetched.content
            note: str | None = f"本文取得: {fetched.engine} / {fetched.final_url} / {fetched.fetched_at}"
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
                f"利用できないため切り替えできません: {info.reason or info.id}",
                severity="warning",
                timeout=5,
            )
            return
        try:
            self.core.set_source_enabled(info.id, not info.enabled)
        except Exception as exc:  # noqa: BLE001
            self.notify(f"ソースを切り替えられません: {exc}", severity="error")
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
            self.notify("データを再読込しました", timeout=2)
        else:
            self._update_idle_status()
            self.notify("ソースを再読込しました", timeout=2)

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
            self.notify(f"保存に失敗しました: {exc}", severity="error", timeout=6)
            return
        self.notify(f"保存しました: {item.id}", timeout=3)
        self._after_manual_change()

    def action_edit_item(self) -> None:
        if self._is_modal_open():
            return
        result = self._selected_result()
        if result is None:
            self.notify("編集する結果を選択してください（先に検索して結果を選んでください）", severity="warning", timeout=4)
            return
        if result.kind != "manual":
            self.notify("Web の検索結果は編集できません（手動メモのみ）", severity="warning", timeout=4)
            return
        try:
            item = self.core.get_item(result.id)
        except Exception as exc:  # noqa: BLE001
            self.notify(f"メモを読み込めません: {exc}", severity="error")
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
            self.notify(f"更新に失敗しました: {exc}", severity="error", timeout=6)
            return
        self.notify(f"更新しました: {item.id}", timeout=3)
        self._after_manual_change()

    def action_delete_item(self) -> None:
        if self._is_modal_open():
            return
        result = self._selected_result()
        if result is None:
            self.notify("削除する手動メモを結果から選択してください", severity="warning", timeout=4)
            return
        if result.kind != "manual":
            self.notify("Web の検索結果は削除できません（手動メモのみ）", severity="warning", timeout=4)
            return
        message = f"手動メモを削除しますか？\n\n{result.title}\n{result.id}"
        self.push_screen(
            ConfirmScreen(message), lambda ok: self._on_delete_confirmed(bool(ok), result)
        )

    def _on_delete_confirmed(self, ok: bool, result: SearchResult) -> None:
        if not ok:
            return
        try:
            self.core.delete_item(result.id)
        except Exception as exc:  # noqa: BLE001
            self.notify(f"削除に失敗しました: {exc}", severity="error", timeout=6)
            return
        self.notify(f"削除しました: {result.id}", timeout=3)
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
        try:
            self.core.replace_config(new_config)
        except Exception as exc:  # noqa: BLE001
            self.notify(f"設定を保存できません: {exc}", severity="error", timeout=6)
            return
        self._topbar_state = None
        self._post_settings_worker()

    @work(exclusive=True, group="settings")
    async def _post_settings_worker(self) -> None:
        await self._refresh_sources_list()
        self._refresh_topbar(force=True)
        self.notify("設定を保存しました", timeout=3)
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
                f"サーバー稼働中: {status['api_base']}  (MCP: {status['mcp_url']})",
                title="HIKARI-D",
                timeout=3,
            )
        else:
            self.notify(
                status.get("error") or "サーバーの起動に失敗しました",
                title="サーバー",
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
