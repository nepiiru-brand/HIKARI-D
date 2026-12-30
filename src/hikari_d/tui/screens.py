"""Modal screens: item editor, settings, confirm, help."""

from __future__ import annotations

import os
from typing import Any

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Checkbox, Input, Label, Select, Static, TextArea

from ..config import AppConfig, ProviderConfig
from ..models import ManualItem
from ..store import validate_source_stem
from ..util import normalize_tags


# ====================================================================== confirm
class ConfirmScreen(ModalScreen[bool]):
    BINDINGS = [
        Binding("escape", "cancel", "キャンセル"),
        Binding("n", "cancel", "いいえ", show=False),
        Binding("y", "confirm", "はい", show=False),
    ]

    def __init__(self, message: str, *, confirm_label: str = "削除する") -> None:
        super().__init__()
        self.message = message
        self.confirm_label = confirm_label

    def compose(self) -> ComposeResult:
        with Vertical(id="confirm-box"):
            yield Static("確認", id="confirm-title", markup=False)
            yield Static(self.message, id="confirm-message", markup=False)
            with Horizontal(id="confirm-buttons"):
                yield Button(self.confirm_label, variant="error", id="ok")
                yield Button("キャンセル", variant="default", id="cancel")

    def on_mount(self) -> None:
        self.query_one("#cancel", Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        self.dismiss(event.button.id == "ok")

    def action_confirm(self) -> None:
        self.dismiss(True)

    def action_cancel(self) -> None:
        self.dismiss(False)


# ====================================================================== item editor
class ItemEditorScreen(ModalScreen[dict[str, Any] | None]):
    BINDINGS = [
        Binding("escape", "cancel", "キャンセル"),
        Binding("ctrl+s", "save", "保存", show=False),
    ]

    def __init__(
        self,
        *,
        existing: ManualItem | None = None,
        default_source: str = "notes",
        manual_sources: list[str] | None = None,
        reserved_names: list[str] | None = None,
    ) -> None:
        super().__init__()
        self.existing = existing
        self.default_source = default_source
        self.manual_sources = manual_sources or []
        self.reserved_names = {name.casefold() for name in (reserved_names or [])}

    def compose(self) -> ComposeResult:
        is_edit = self.existing is not None
        if is_edit and self.existing is not None:
            stem = self.existing.source.split(":", 1)[1] if ":" in self.existing.source else self.existing.source
            title = self.existing.title
            tags = ", ".join(self.existing.tags)
            url = self.existing.url or ""
            content = self.existing.content
        else:
            stem = self.default_source
            title = tags = url = content = ""
        hint = (
            "既存のソース: " + ", ".join(self.manual_sources)
            if self.manual_sources
            else "新規ファイル data/<名前>.json を作成します"
        )
        with Vertical(id="editor-box"):
            yield Static("メモを編集" if is_edit else "メモを追加", id="editor-title", markup=False)
            with VerticalScroll(id="editor-scroll"):
                yield Label("ソース (data/<名前>.json)")
                yield Input(value=stem, id="item-source", placeholder="notes", disabled=is_edit)
                if not is_edit:
                    yield Static(hint, id="editor-source-hint", classes="hint", markup=False)
                yield Label("タイトル")
                yield Input(value=title, id="item-title", placeholder="タイトル (必須)")
                yield Label("タグ (カンマ区切り)")
                yield Input(value=tags, id="item-tags", placeholder="例: ai, memo")
                yield Label("URL (任意)")
                yield Input(value=url, id="item-url", placeholder="https://...")
                yield Label("本文 (必須)")
                yield TextArea(content, id="item-content", soft_wrap=True, show_line_numbers=False)
            yield Static("", id="editor-error", markup=False)
            with Horizontal(id="editor-buttons"):
                yield Button("保存 (Ctrl+S)", variant="primary", id="save")
                yield Button("キャンセル (Esc)", variant="default", id="cancel")

    def on_mount(self) -> None:
        self.query_one("#item-title", Input).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        # Enter on single-line inputs saves the note (TextArea keeps Enter for newlines).
        event.stop()
        self.action_save()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        if event.button.id == "save":
            self.action_save()
        else:
            self.action_cancel()

    def _collect(self) -> dict[str, Any]:
        is_edit = self.existing is not None
        title = self.query_one("#item-title", Input).value.strip()
        content = self.query_one("#item-content", TextArea).text.strip()
        tags_raw = self.query_one("#item-tags", Input).value
        url = self.query_one("#item-url", Input).value.strip()
        source_raw = self.query_one("#item-source", Input).value.strip()
        if not title:
            raise ValueError("タイトルを入力してください")
        if not content:
            raise ValueError("本文を入力してください")
        if url and not url.lower().startswith(("http://", "https://")):
            raise ValueError("URL は http:// または https:// で始めてください")
        if is_edit and self.existing is not None:
            source = self.existing.source
            item_id: str | None = self.existing.id
        else:
            try:
                stem = validate_source_stem(source_raw)
            except ValueError as exc:
                raise ValueError(str(exc)) from exc
            if stem.casefold() in self.reserved_names:
                raise ValueError(f"「{stem}」は Web プロバイダのIDです。別のソース名を使ってください")
            source = f"manual:{stem}"
            item_id = None
        return {
            "id": item_id,
            "source": source,
            "title": title,
            "content": content,
            "tags": normalize_tags(tags_raw),
            "url": url or None,
        }

    def action_save(self) -> None:
        try:
            data = self._collect()
        except ValueError as exc:
            self.query_one("#editor-error", Static).update(str(exc))
            return
        self.dismiss(data)

    def action_cancel(self) -> None:
        self.dismiss(None)


# ====================================================================== settings
class SettingsScreen(ModalScreen[AppConfig | None]):
    BINDINGS = [
        Binding("escape", "cancel", "キャンセル"),
        Binding("ctrl+s", "save", "保存", show=False),
    ]

    def __init__(self, config: AppConfig) -> None:
        super().__init__()
        self._config = config.model_copy(deep=True)

    def _provider_cfg(self, pid: str) -> ProviderConfig:
        return self._config.providers.get(pid) or ProviderConfig()

    def compose(self) -> ComposeResult:
        cfg = self._config
        brave = self._provider_cfg("brave")
        tavily = self._provider_cfg("tavily")
        searx = self._provider_cfg("searxng")
        reader = cfg.fetch.reader if cfg.fetch.reader in ("auto", "local", "jina") else "auto"
        with Vertical(id="settings-box"):
            yield Static("設定", id="settings-title", markup=False)
            with VerticalScroll(id="settings-scroll"):
                yield Label("サーバー", classes="section")
                yield Label("ホスト (listen アドレス)")
                yield Input(value=cfg.server.host, id="set-host")
                yield Label("ポート (REST API と MCP HTTP で共用 / 1-65535)")
                yield Input(value=str(cfg.server.port), id="set-port", type="integer")
                yield Checkbox("TUI 起動時にサーバーも起動する", value=cfg.server.autostart, id="set-autostart")
                yield Static(
                    "REST は /api/... 、MCP は /mcp で待ち受けます（パスは config.json の server.api_prefix / server.mcp_path で変更）。",
                    classes="hint",
                    markup=False,
                )

                yield Label("検索", classes="section")
                yield Label("既定の最大件数 (1-50)")
                yield Input(value=str(cfg.defaults.limit), id="set-limit", type="integer")
                yield Label("Web 検索キャッシュ TTL 秒 (0 で無効)")
                yield Input(value=str(cfg.cache.ttl_sec), id="set-cache-ttl", type="integer")
                yield Label("本文取得エンジン (read_url / /api/fetch)")
                yield Select(
                    [
                        ("auto — ローカル抽出、失敗・短い場合は Jina Reader", "auto"),
                        ("local — ローカル抽出のみ", "local"),
                        ("jina — Jina Reader のみ", "jina"),
                    ],
                    value=reader,
                    allow_blank=False,
                    id="set-reader",
                )

                yield Label("Web プロバイダ", classes="section")
                yield Static(
                    "APIキーは config.json に保存されます（環境変数 HIKARI_BRAVE_API_KEY / HIKARI_TAVILY_API_KEY が優先）。"
                    "キーを入力すると有効チェックが自動で入ります。",
                    classes="hint",
                    markup=False,
                )
                yield Checkbox("Brave Search を有効にする", value=bool(brave.enabled), id="set-brave-enabled")
                yield Label("Brave APIキー")
                yield Input(
                    value=brave.api_key or "",
                    id="set-brave-key",
                    password=True,
                    placeholder="環境変数 HIKARI_BRAVE_API_KEY でも可",
                )
                yield Checkbox("Tavily を有効にする", value=bool(tavily.enabled), id="set-tavily-enabled")
                yield Label("Tavily APIキー")
                yield Input(
                    value=tavily.api_key or "",
                    id="set-tavily-key",
                    password=True,
                    placeholder="環境変数 HIKARI_TAVILY_API_KEY でも可",
                )
                yield Checkbox("SearXNG を有効にする", value=bool(searx.enabled), id="set-searxng-enabled")
                yield Label("SearXNG base_url (JSON API が有効なインスタンス)")
                yield Input(
                    value=searx.base_url or "",
                    id="set-searxng-url",
                    placeholder="https://searx.example.com",
                )
                yield Static(
                    "※ ソースの検索 ON/OFF はメイン画面の左ペイン（Space）でも切り替えられます。",
                    classes="hint",
                    markup=False,
                )
            yield Static("", id="settings-error", markup=False)
            with Horizontal(id="settings-buttons"):
                yield Button("保存 (Ctrl+S)", variant="primary", id="settings-save")
                yield Button("キャンセル (Esc)", variant="default", id="settings-cancel")

    def on_mount(self) -> None:
        self.query_one("#set-host", Input).focus()

    def on_input_changed(self, event: Input.Changed) -> None:
        auto = {
            "set-brave-key": "#set-brave-enabled",
            "set-tavily-key": "#set-tavily-enabled",
            "set-searxng-url": "#set-searxng-enabled",
        }
        target = auto.get(event.input.id or "")
        if target and event.value.strip():
            box = self.query_one(target, Checkbox)
            if not box.value:
                box.value = True

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        if event.button.id == "settings-save":
            self.action_save()
        else:
            self.action_cancel()

    # ------------------------------------------------------------------ helpers
    def _read_int(self, selector: str, low: int, high: int, label: str) -> int:
        raw = self.query_one(selector, Input).value.strip()
        if not raw.lstrip("-").isdigit():
            raise ValueError(f"{label} は整数で入力してください")
        value = int(raw)
        if not (low <= value <= high):
            raise ValueError(f"{label} は {low}〜{high} の範囲で入力してください")
        return value

    def _env(self, name: str) -> str:
        return (os.environ.get(name) or "").strip()

    def _collect(self) -> AppConfig:
        cfg = self._config.model_copy(deep=True)
        host = self.query_one("#set-host", Input).value.strip()
        if not host or any(ch.isspace() for ch in host):
            raise ValueError("ホストを正しく入力してください (例: 127.0.0.1)")
        cfg.server.host = host
        cfg.server.port = self._read_int("#set-port", 1, 65535, "ポート")
        cfg.server.autostart = self.query_one("#set-autostart", Checkbox).value
        cfg.defaults.limit = self._read_int("#set-limit", 1, 50, "既定の最大件数")
        ttl = self._read_int("#set-cache-ttl", 0, 86400, "キャッシュ TTL")
        cfg.cache.ttl_sec = ttl
        cfg.cache.enabled = ttl > 0
        reader = self.query_one("#set-reader", Select).value
        if reader in ("auto", "local", "jina"):
            cfg.fetch.reader = str(reader)

        errors: list[str] = []
        brave = cfg.providers.get("brave") or ProviderConfig()
        brave.api_key = self.query_one("#set-brave-key", Input).value.strip()
        brave.enabled = self.query_one("#set-brave-enabled", Checkbox).value
        if brave.enabled and not (brave.api_key or self._env("HIKARI_BRAVE_API_KEY")):
            errors.append("Brave Search を有効にするには APIキーを入力するか、環境変数 HIKARI_BRAVE_API_KEY を設定してください")
        cfg.providers["brave"] = brave

        tavily = cfg.providers.get("tavily") or ProviderConfig()
        tavily.api_key = self.query_one("#set-tavily-key", Input).value.strip()
        tavily.enabled = self.query_one("#set-tavily-enabled", Checkbox).value
        if tavily.enabled and not (tavily.api_key or self._env("HIKARI_TAVILY_API_KEY")):
            errors.append("Tavily を有効にするには APIキーを入力するか、環境変数 HIKARI_TAVILY_API_KEY を設定してください")
        cfg.providers["tavily"] = tavily

        searx = cfg.providers.get("searxng") or ProviderConfig()
        searx.base_url = self.query_one("#set-searxng-url", Input).value.strip().rstrip("/")
        searx.enabled = self.query_one("#set-searxng-enabled", Checkbox).value
        effective_url = searx.base_url or self._env("HIKARI_SEARXNG_URL")
        if searx.enabled:
            if not effective_url:
                errors.append("SearXNG を有効にするには base_url を入力するか、環境変数 HIKARI_SEARXNG_URL を設定してください")
            elif not effective_url.startswith(("http://", "https://")):
                errors.append("SearXNG の base_url は http:// または https:// で始めてください")
        cfg.providers["searxng"] = searx

        if errors:
            raise ValueError("\n".join(errors))
        return cfg

    def action_save(self) -> None:
        try:
            new_config = self._collect()
        except ValueError as exc:
            self.query_one("#settings-error", Static).update(str(exc))
            return
        self.dismiss(new_config)

    def action_cancel(self) -> None:
        self.dismiss(None)


# ====================================================================== help
HELP_MARKUP = """[bold]操作[/bold]
  [bold]/[/bold] または [bold]Esc[/bold]      検索ボックスへ移動
  ライブ検索             検索ボックスへの入力が止まると約0.4秒後に自動検索（Enter ですぐ検索）
  [bold]Enter[/bold]                検索を実行（検索ボックス） / 結果の本文を表示（結果リスト）
  [bold]Tab[/bold] / [bold]Shift+Tab[/bold]    検索ボックス → 結果 → 出典 の順にペイン移動
  [bold]↑[/bold] / [bold]↓[/bold]              結果・出典を移動（検索ボックスで ↓ を押すと結果へ）
  [bold]Space[/bold] / [bold]Enter[/bold]        出典の有効・無効を切り替える（出典リスト上）
  [bold]a[/bold] / [bold]Ctrl+N[/bold]            手動メモを追加（モーダルで Ctrl+S 保存 / Esc キャンセル）
  [bold]e[/bold]                    選択中の手動メモを編集（Web の結果は編集できません）
  [bold]d[/bold]                    選択中の手動メモを削除（確認あり）
  [bold]s[/bold] / [bold]F2[/bold]               設定（ホスト・ポート・既定件数・キャッシュ・Reader・APIキー）
  [bold]r[/bold]                    データとソースを再読込（外部で編集した data/*.json も反映）
  [bold]Ctrl+R[/bold]               サーバーを再起動
  [bold]F1[/bold]                   このヘルプ
  [bold]Ctrl+Q[/bold]               終了

[bold]出典（ソース）の絞り込み[/bold]
  左ペインの \\[x] が有効、\\[ ] が無効です。無効にしたソースは検索対象から外れます。
  [bold]\\[!][/bold] は利用不可（APIキー未設定・JSON構文エラーなど）で、理由が横に表示されます。
  切り替えは即座に config.json に保存されます。

[bold]検索結果[/bold]
  スニペットに加えて、出典ID・URL・タグ・取得時刻・スコアを右ペインに表示します。
  Enter を押すと、手動メモは全文、Web の結果は read_url で本文を取得して表示します。
  Web の結果は TUI からは保存できません。

[bold]エージェントへの渡し方[/bold]
  REST API : {api}
  Swagger  : {docs}
  MCP HTTP : {mcp}
  MCP stdio: {stdio}
  SKILL.md : hikari skill（表示） / hikari skill --install <dir>（書き出し）
  例: curl "{api}/search?q=キーワード&sources=manual:notes,wikipedia-ja"
"""


class HelpScreen(ModalScreen[None]):
    BINDINGS = [Binding("escape,enter,q,f1", "close", "閉じる")]

    def __init__(self, api_base: str, docs_url: str, mcp_url: str, stdio_command: str) -> None:
        super().__init__()
        self._text = HELP_MARKUP.format(
            api=api_base, docs=docs_url, mcp=mcp_url, stdio=stdio_command
        )

    def compose(self) -> ComposeResult:
        with Vertical(id="help-box"):
            yield Static("ヘルプ", id="help-title", markup=False)
            with VerticalScroll(id="help-scroll"):
                yield Static(self._text, id="help-body")
            with Horizontal(id="help-buttons"):
                yield Button("閉じる (Esc)", variant="primary", id="help-close")

    def on_mount(self) -> None:
        self.query_one("#help-close", Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        self.dismiss(None)

    def action_close(self) -> None:
        self.dismiss(None)
