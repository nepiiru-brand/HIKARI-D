from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import httpx
from conftest import free_port, manual_only_config
from textual.widgets import Checkbox, Input, ListView, Select, Static, TextArea

from hikari_d import i18n
from hikari_d.config import ProviderConfig
from hikari_d.core import Core
from hikari_d.models import ReadResult
from hikari_d.providers.base import Provider, ProviderContext
from hikari_d.server.manager import check_bindable
from hikari_d.tui.app import HikariApp
from hikari_d.tui.screens import (
    ConfirmScreen,
    HelpScreen,
    ItemEditorScreen,
    SettingsScreen,
)


async def _settle(app: HikariApp, pilot, cycles: int = 3) -> None:
    for _ in range(cycles):
        await pilot.pause()
        await app.workers.wait_for_complete()
    await pilot.pause()


class _FakeWebProvider(Provider):
    id = "fake-web"
    name = "Fake Web"
    description = "fake web provider for TUI tests"

    def __init__(self) -> None:
        self.default_enabled = True

    async def search(self, query, limit, cfg, ctx: ProviderContext):
        return [
            self.result(
                url="https://web.example/hit",
                title="Web Hit",
                snippet="web snippet about webhit",
                rank=0,
                score=90.0,
            )
        ]


def test_tui_search_detail_source_toggle_and_help(home: Path) -> None:
    async def scenario() -> None:
        core = Core(home, config=manual_only_config())
        app = HikariApp(core, autostart=False)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            assert app.focused is app._search_input
            assert len(app._sources) == 8
            assert [s.id for s in app._sources[:2]] == ["manual:glossary", "manual:notes"]
            topbar = app.query_one("#topbar", Static).content.plain
            assert "サーバー停止" in topbar and "出典 2/8 有効" in topbar

            await pilot.press(*"mcp")
            await pilot.press("enter")
            await pilot.pause()
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert [r.id for r in app._results] == [
                "manual:glossary:mcp",
                "manual:glossary:streamable-http",
                "manual:notes:welcome",
            ]
            assert app.focused is app._results_list
            detail = app.query_one("#detail", Static).content.plain
            assert "MCP (Model Context Protocol)" in detail
            assert "オープンプロトコル" in detail
            assert "manual:glossary" in detail
            status = app.query_one("#status-line", Static).content.plain
            assert "3件" in status and "検索 2ソース" in status

            await pilot.press("down")
            await pilot.pause()
            detail = app.query_one("#detail", Static).content.plain
            assert "Streamable HTTP" in detail and "標準トランスポート" in detail

            # Toggle the glossary source off from the sidebar.
            app._sources_list.focus()
            app._sources_list.index = 0
            await pilot.pause()
            await pilot.press("space")
            await _settle(app, pilot)
            assert core.config.manual.disabled == ["manual:glossary"]
            saved = json.loads((home / "config.json").read_text(encoding="utf-8"))
            assert saved["manual"]["disabled"] == ["manual:glossary"]
            assert app._sources[0].id == "manual:glossary" and app._sources[0].enabled is False
            assert [r.id for r in app._results] == ["manual:notes:welcome"]
            assert app._sources_list.index == 0

            # Enter on the sidebar also toggles (re-enables here).
            await pilot.press("enter")
            await _settle(app, pilot)
            assert core.config.manual.disabled == []
            assert len(app._results) == 3

            # Unavailable providers cannot be toggled on.
            brave_index = next(i for i, s in enumerate(app._sources) if s.id == "brave")
            app._sources_list.index = brave_index
            await pilot.pause()
            await pilot.press("space")
            await _settle(app, pilot)
            assert core.config.providers["brave"].enabled is False
            assert app._sources[brave_index].enabled is False

            # A query with no results shows the placeholder and returns focus to the search box.
            app.query_one("#search-input", Input).focus()
            app.query_one("#search-input", Input).value = "zzz-not-found"
            await pilot.pause()
            await pilot.press("enter")
            await _settle(app, pilot)
            assert app._results == []
            assert app._results_list.display is False
            assert app.query_one("#results-placeholder", Static).display is True
            assert app.focused is app._search_input

            # Help modal opens with F1 (works while the search box is focused) and closes with Esc.
            await pilot.press("f1")
            await pilot.pause()
            assert isinstance(app.screen, HelpScreen)
            help_text = app.screen.query_one("#help-body", Static).content
            assert "操作" in help_text and "REST API" in help_text and "[x]" in help_text
            await pilot.press("escape")
            await pilot.pause()
            assert not isinstance(app.screen, HelpScreen)
        assert app.server_manager.running is False

    asyncio.run(scenario())


def test_tui_live_search_without_enter(home: Path) -> None:
    async def scenario() -> None:
        core = Core(home, config=manual_only_config())
        app = HikariApp(core, autostart=False)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            inp = app.query_one("#search-input", Input)
            assert app.focused is inp

            # 1文字ずつ打っても、デバウンスが済むまでは検索しない。
            for ch in "protocol":
                await pilot.press(ch)
            assert app._results == []

            # Enter なしで、入力停止後に結果が現れる。フォーカスは検索ボックスのまま。
            await pilot.pause(0.7)
            await _settle(app, pilot)
            assert [r.id for r in app._results] == ["manual:glossary:mcp"]
            assert app.focused is inp
            assert "1件" in app.query_one("#status-line", Static).content.plain

            # クエリを空にすると初期表示へ戻る。
            inp.value = ""
            await pilot.pause(0.7)
            await _settle(app, pilot)
            assert app._results == []
            assert app.query_one("#results-placeholder", Static).display is True
            assert app.query_one("#results-list", ListView).display is False

            # Enter は従来どおり即時検索で、結果があれば結果リストへフォーカス。
            inp.value = "protocol"
            await pilot.pause()
            await pilot.press("enter")
            await _settle(app, pilot)
            assert [r.id for r in app._results] == ["manual:glossary:mcp"]
            assert app.focused is app._results_list

    asyncio.run(scenario())


def test_tui_add_edit_delete_manual_note(home: Path) -> None:
    async def scenario() -> None:
        core = Core(home, config=manual_only_config())
        app = HikariApp(core, autostart=False)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            # Ctrl+N works even while the search Input has focus.
            await pilot.press("ctrl+n")
            await pilot.pause()
            editor = app.screen
            assert isinstance(editor, ItemEditorScreen)

            await pilot.click("#save")
            await pilot.pause()
            assert app.screen is editor
            assert "タイトル" in str(editor.query_one("#editor-error", Static).content)
            # Textual's Button ignores clicks during its short "active" animation; wait it out.
            await pilot.pause(0.35)

            editor.query_one("#item-title", Input).value = "Zebra Note"
            editor.query_one("#item-tags", Input).value = "test, zebra"
            editor.query_one("#item-content", TextArea).text = "A test note about zebras."
            await pilot.click("#save")
            await _settle(app, pilot)
            assert not isinstance(app.screen, ItemEditorScreen)

            notes_path = home / "data" / "notes.json"
            doc = json.loads(notes_path.read_text(encoding="utf-8"))
            created = next(i for i in doc["items"] if i["id"] == "zebra-note")
            assert created["title"] == "Zebra Note" and created["tags"] == ["test", "zebra"]
            assert next(s for s in app._sources if s.id == "manual:notes").item_count == 2

            app.query_one("#search-input", Input).focus()
            app.query_one("#search-input", Input).value = "zebra"
            await pilot.pause()
            await pilot.press("enter")
            await _settle(app, pilot)
            assert [r.id for r in app._results] == ["manual:notes:zebra-note"]
            assert app.focused is app._results_list

            # Edit the selected manual result.
            await pilot.press("e")
            await pilot.pause()
            editor = app.screen
            assert isinstance(editor, ItemEditorScreen)
            assert editor.query_one("#item-title", Input).value == "Zebra Note"
            assert editor.query_one("#item-source", Input).disabled is True
            editor.query_one("#item-title", Input).value = "Zebra Note Updated"
            await pilot.click("#save")
            await _settle(app, pilot)
            assert [r.title for r in app._results] == ["Zebra Note Updated"]
            doc = json.loads(notes_path.read_text(encoding="utf-8"))
            edited = next(i for i in doc["items"] if i["id"] == "zebra-note")
            assert edited["title"] == "Zebra Note Updated"
            assert edited["content"] == "A test note about zebras."

            # Delete: cancel first, then confirm.
            await pilot.press("d")
            await pilot.pause()
            assert isinstance(app.screen, ConfirmScreen)
            await pilot.click("#cancel")
            await _settle(app, pilot)
            assert any(i["id"] == "zebra-note" for i in json.loads(notes_path.read_text(encoding="utf-8"))["items"])
            assert [r.id for r in app._results] == ["manual:notes:zebra-note"]

            await pilot.press("d")
            await pilot.pause()
            assert isinstance(app.screen, ConfirmScreen)
            await pilot.click("#ok")
            await _settle(app, pilot)
            assert all(i["id"] != "zebra-note" for i in json.loads(notes_path.read_text(encoding="utf-8"))["items"])
            assert app._results == []
            assert app.focused is app._search_input

            # "y" on the confirm screen confirms via keyboard as well.
            core.add_item("notes", title="Temp Note", content="temporary tempnote content")
            app.query_one("#search-input", Input).value = "tempnote"
            await pilot.pause()
            await pilot.press("enter")
            await _settle(app, pilot)
            assert [r.id for r in app._results] == ["manual:notes:temp-note"]
            await pilot.press("d")
            await pilot.pause()
            await pilot.press("y")
            await _settle(app, pilot)
            assert all(
                i["id"] != "temp-note"
                for i in json.loads(notes_path.read_text(encoding="utf-8"))["items"]
            )

    asyncio.run(scenario())


def test_tui_web_result_fetches_body_on_enter(home: Path) -> None:
    async def scenario() -> None:
        cfg = manual_only_config()
        cfg.providers["fake-web"] = ProviderConfig(enabled=True, limit=5)
        core = Core(home, config=cfg)
        core.providers = {"fake-web": _FakeWebProvider()}

        calls: list[tuple[str, int | None]] = []

        async def fake_read_url(url: str, max_chars: int | None = None) -> ReadResult:
            calls.append((url, max_chars))
            return ReadResult(
                url=url,
                final_url=url,
                title="Web Hit",
                content="Fetched body text with details.",
                content_type="text/html",
                truncated=False,
                engine="local",
                fetched_at="2026-12-29T00:00:00Z",
            )

        core.read_url = fake_read_url  # type: ignore[method-assign]
        app = HikariApp(core, autostart=False)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            app.query_one("#search-input", Input).value = "webhit"
            await pilot.pause()
            await pilot.press("enter")
            await _settle(app, pilot)
            assert len(app._results) == 1 and app._results[0].kind == "web"
            assert app.focused is app._results_list
            before = app.query_one("#detail", Static).content.plain
            assert "スニペット表示中" in before and "Fetched body text" not in before

            await pilot.press("enter")
            await _settle(app, pilot)
            after = app.query_one("#detail", Static).content.plain
            assert "Fetched body text with details." in after
            assert "本文取得: local" in after
            assert calls and calls[0][0] == "https://web.example/hit"

            # Web results are not editable / deletable from the TUI.
            await pilot.press("e")
            await _settle(app, pilot)
            assert not isinstance(app.screen, ItemEditorScreen)
            await pilot.press("d")
            await _settle(app, pilot)
            assert not isinstance(app.screen, ConfirmScreen)

    asyncio.run(scenario())


def test_tui_settings_modal_persists_config(home: Path) -> None:
    async def scenario() -> None:
        core = Core(home, config=manual_only_config())
        app = HikariApp(core, autostart=False)
        new_port = free_port()
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            await pilot.press("f2")
            await pilot.pause()
            screen = app.screen
            assert isinstance(screen, SettingsScreen)

            screen.query_one("#set-port", Input).value = str(new_port)
            screen.query_one("#set-limit", Input).value = "7"
            screen.query_one("#set-brave-key", Input).value = "brave-key-123"
            await pilot.pause()
            assert screen.query_one("#set-brave-enabled", Checkbox).value is True  # auto-enabled
            await pilot.click("#settings-save")
            await _settle(app, pilot)
            assert not isinstance(app.screen, SettingsScreen)

            assert core.config.server.port == new_port
            assert core.config.defaults.limit == 7
            assert core.config.providers["brave"].api_key == "brave-key-123"
            assert core.config.providers["brave"].enabled is True
            saved = json.loads((home / "config.json").read_text(encoding="utf-8"))
            assert saved["server"]["port"] == new_port
            assert saved["providers"]["brave"]["api_key"] == "brave-key-123"
            assert saved["providers"]["brave"]["enabled"] is True

            brave = next(s for s in app._sources if s.id == "brave")
            assert brave.available and brave.enabled
            # autostart is off and the server was not running, so nothing listens yet
            assert app.server_manager.running is False

            # Invalid port keeps the modal open and shows an error.
            await pilot.press("f2")
            await pilot.pause()
            bad = app.screen
            assert isinstance(bad, SettingsScreen)
            bad.query_one("#set-port", Input).value = "99999"
            await pilot.click("#settings-save")
            await pilot.pause()
            assert app.screen is bad
            assert "1〜65535" in str(bad.query_one("#settings-error", Static).content)
            await pilot.press("escape")
            await pilot.pause()
            assert not isinstance(app.screen, SettingsScreen)

            # Enabling Brave / Tavily / SearXNG without credentials is rejected.
            await pilot.press("f2")
            await pilot.pause()
            bad2 = app.screen
            assert isinstance(bad2, SettingsScreen)
            bad2.query_one("#set-brave-key", Input).value = ""
            await pilot.click("#settings-save")
            await pilot.pause()
            assert app.screen is bad2
            assert "Brave" in str(bad2.query_one("#settings-error", Static).content)
            await pilot.press("escape")
            await pilot.pause()

    asyncio.run(scenario())


def test_tui_language_toggle_switches_and_persists(home: Path) -> None:
    async def scenario() -> None:
        core = Core(home, config=manual_only_config())
        app = HikariApp(core, autostart=False)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            assert i18n.get_language() == "ja"

            # Search in Japanese; results and focus land as usual.
            await pilot.press(*"mcp")
            await pilot.press("enter")
            await pilot.pause()
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert [r.id for r in app._results] == [
                "manual:glossary:mcp",
                "manual:glossary:streamable-http",
                "manual:notes:welcome",
            ]
            assert app.focused is app._results_list
            assert "3件" in app.query_one("#status-line", Static).content.plain
            assert app.sub_title == "情報ハブ"

            # "l" outside a modal toggles to English and re-renders in place.
            await pilot.press("l")
            await pilot.pause()
            assert i18n.get_language() == "en"
            assert core.config.ui.language == "en"
            saved = json.loads((home / "config.json").read_text(encoding="utf-8"))
            assert saved["ui"]["language"] == "en"

            # Everything visible is English, but state (results/focus/detail) is preserved.
            assert app.sub_title == "Knowledge Hub"
            assert "SOURCES" in str(app.query_one("#sidebar-title", Static).content)
            assert "Results" in str(app.query_one("#results-title", Static).content)
            assert "3 items" in app.query_one("#status-line", Static).content.plain
            assert [r.id for r in app._results] == [
                "manual:glossary:mcp",
                "manual:glossary:streamable-http",
                "manual:notes:welcome",
            ]
            assert app.focused is app._results_list
            detail = app.query_one("#detail", Static).content.plain
            assert "MCP (Model Context Protocol)" in detail
            assert "Source: " in detail  # English prefix; the source name itself is user data
            assert "manual:glossary" in detail

            # Toggling back to Japanese restores the UI and persists "ja".
            await pilot.press("l")
            await pilot.pause()
            assert i18n.get_language() == "ja"
            assert "3件" in app.query_one("#status-line", Static).content.plain
            assert app.sub_title == "情報ハブ"
            saved = json.loads((home / "config.json").read_text(encoding="utf-8"))
            assert saved["ui"]["language"] == "ja"

            # While a modal is open, "l" is ignored (search input also consumes it as text).
            await pilot.press("f1")
            await pilot.pause()
            assert isinstance(app.screen, HelpScreen)
            await pilot.press("l")
            await pilot.pause()
            assert i18n.get_language() == "ja"
            assert isinstance(app.screen, HelpScreen)

    asyncio.run(scenario())


def test_tui_settings_screen_language_select_applies(home: Path) -> None:
    async def scenario() -> None:
        core = Core(home, config=manual_only_config())
        app = HikariApp(core, autostart=False)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            assert i18n.get_language() == "ja"

            await pilot.press("f2")
            await pilot.pause()
            screen = app.screen
            assert isinstance(screen, SettingsScreen)

            # Switch the language Select to English and save.
            screen.query_one("#set-language", Select).value = "en"
            await pilot.click("#settings-save")
            await _settle(app, pilot)
            assert not isinstance(app.screen, SettingsScreen)

            assert i18n.get_language() == "en"
            assert core.config.ui.language == "en"
            saved = json.loads((home / "config.json").read_text(encoding="utf-8"))
            assert saved["ui"]["language"] == "en"
            assert app.sub_title == "Knowledge Hub"
            assert "sources enabled" in app.query_one("#status-line", Static).content.plain

            # Back to Japanese via the settings screen.
            await pilot.press("f2")
            await pilot.pause()
            screen = app.screen
            assert isinstance(screen, SettingsScreen)
            screen.query_one("#set-language", Select).value = "ja"
            await pilot.click("#settings-save")
            await _settle(app, pilot)
            assert i18n.get_language() == "ja"
            assert app.sub_title == "情報ハブ"

    asyncio.run(scenario())


def test_tui_starts_and_stops_in_process_server(home: Path) -> None:
    async def scenario() -> None:
        port = free_port()
        cfg = manual_only_config(port=port, autostart=True)
        core = Core(home, config=cfg)
        app = HikariApp(core)
        async with app.run_test(size=(120, 36)) as pilot:
            deadline = time.time() + 12.0
            while time.time() < deadline and not app.server_manager.running:
                await pilot.pause(0.1)
            assert app.server_manager.running, app.server_manager.status()
            async with httpx.AsyncClient(timeout=5.0) as client:
                health = await client.get(f"http://127.0.0.1:{port}/api/health")
                assert health.status_code == 200 and health.json()["status"] == "ok"
            await pilot.pause(0.3)
            topbar = app.query_one("#topbar", Static).content.plain
            assert "稼働中" in topbar and str(port) in topbar
        deadline = time.time() + 6.0
        while time.time() < deadline and app.server_manager.running:
            await asyncio.sleep(0.05)
        assert app.server_manager.running is False
        assert check_bindable("127.0.0.1", port) is None

    asyncio.run(scenario())
