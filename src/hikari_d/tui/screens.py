"""Modal screens: item editor, settings, confirm, help."""

from __future__ import annotations

import os
from typing import Any

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Checkbox, Input, Label, Select, Static, TextArea

from .. import i18n
from ..config import AppConfig, ProviderConfig
from ..models import ManualItem
from ..store import validate_source_stem
from ..util import normalize_tags
from .translate import translate_bindings

# (binding.key, binding.action) -> i18n key for modal-screen footer descriptions.
_CONFIRM_DESCRIPTIONS: dict[tuple[str, str], str] = {
    ("escape", "cancel"): "binding_cancel",
    ("n", "cancel"): "binding_no",
    ("y", "confirm"): "binding_yes",
}
_SAVE_DESCRIPTIONS: dict[tuple[str, str], str] = {
    ("escape", "cancel"): "binding_cancel",
    ("ctrl+s", "save"): "binding_save",
}
_HELP_DESCRIPTIONS: dict[tuple[str, str], str] = {
    ("escape,enter,q,f1", "close"): "binding_close",
}


def _lang_options() -> list[tuple[str, str]]:
    return [
        (i18n.t("settings_lang_auto"), "auto"),
        (i18n.t("lang_ja_name"), "ja"),
        (i18n.t("lang_en_name"), "en"),
    ]


# ====================================================================== confirm
class ConfirmScreen(ModalScreen[bool]):
    BINDINGS = [
        Binding("escape", "cancel", "キャンセル"),
        Binding("n", "cancel", "いいえ", show=False),
        Binding("y", "confirm", "はい", show=False),
    ]

    def __init__(self, message: str, *, confirm_label: str | None = None) -> None:
        super().__init__()
        self.message = message
        self.confirm_label = confirm_label or i18n.t("confirm_delete_label")
        translate_bindings(self, _CONFIRM_DESCRIPTIONS, i18n.t)

    def compose(self) -> ComposeResult:
        with Vertical(id="confirm-box"):
            yield Static(i18n.t("confirm_title"), id="confirm-title", markup=False)
            yield Static(self.message, id="confirm-message", markup=False)
            with Horizontal(id="confirm-buttons"):
                yield Button(self.confirm_label, variant="error", id="ok")
                yield Button(i18n.t("binding_cancel"), variant="default", id="cancel")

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
        translate_bindings(self, _SAVE_DESCRIPTIONS, i18n.t)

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
        if self.manual_sources:
            hint = i18n.t("editor_hint_existing", sources=", ".join(self.manual_sources))
        else:
            hint = i18n.t("editor_hint_new")
        with Vertical(id="editor-box"):
            yield Static(
                i18n.t("editor_title_edit" if is_edit else "editor_title_add"),
                id="editor-title",
                markup=False,
            )
            with VerticalScroll(id="editor-scroll"):
                yield Label(i18n.t("editor_label_source"))
                yield Input(value=stem, id="item-source", placeholder="notes", disabled=is_edit)
                if not is_edit:
                    yield Static(hint, id="editor-source-hint", classes="hint", markup=False)
                yield Label(i18n.t("editor_label_title"))
                yield Input(value=title, id="item-title", placeholder=i18n.t("editor_ph_title"))
                yield Label(i18n.t("editor_label_tags"))
                yield Input(value=tags, id="item-tags", placeholder=i18n.t("editor_ph_tags"))
                yield Label(i18n.t("editor_label_url"))
                yield Input(value=url, id="item-url", placeholder="https://...")
                yield Label(i18n.t("editor_label_body"))
                yield TextArea(content, id="item-content", soft_wrap=True, show_line_numbers=False)
            yield Static("", id="editor-error", markup=False)
            with Horizontal(id="editor-buttons"):
                yield Button(i18n.t("editor_save"), variant="primary", id="save")
                yield Button(i18n.t("editor_cancel"), variant="default", id="cancel")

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
            raise ValueError(i18n.t("editor_err_title"))
        if not content:
            raise ValueError(i18n.t("editor_err_body"))
        if url and not url.lower().startswith(("http://", "https://")):
            raise ValueError(i18n.t("editor_err_url"))
        if is_edit and self.existing is not None:
            source = self.existing.source
            item_id: str | None = self.existing.id
        else:
            try:
                stem = validate_source_stem(source_raw)
            except ValueError as exc:
                raise ValueError(str(exc)) from exc
            if stem.casefold() in self.reserved_names:
                raise ValueError(i18n.t("editor_err_reserved", stem=stem))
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
        translate_bindings(self, _SAVE_DESCRIPTIONS, i18n.t)

    def _provider_cfg(self, pid: str) -> ProviderConfig:
        return self._config.providers.get(pid) or ProviderConfig()

    def compose(self) -> ComposeResult:
        cfg = self._config
        brave = self._provider_cfg("brave")
        tavily = self._provider_cfg("tavily")
        searx = self._provider_cfg("searxng")
        reader = cfg.fetch.reader if cfg.fetch.reader in ("auto", "local", "jina") else "auto"
        language = cfg.ui.language if cfg.ui.language in ("auto", "ja", "en") else "auto"
        with Vertical(id="settings-box"):
            yield Static(i18n.t("settings_title"), id="settings-title", markup=False)
            with VerticalScroll(id="settings-scroll"):
                yield Label(i18n.t("settings_section_display"), classes="section")
                yield Label(i18n.t("settings_label_language"))
                yield Select(_lang_options(), value=language, allow_blank=False, id="set-language")

                yield Label(i18n.t("settings_section_server"), classes="section")
                yield Label(i18n.t("settings_label_host"))
                yield Input(value=cfg.server.host, id="set-host")
                yield Label(i18n.t("settings_label_port"))
                yield Input(value=str(cfg.server.port), id="set-port", type="integer")
                yield Checkbox(i18n.t("settings_autostart"), value=cfg.server.autostart, id="set-autostart")
                yield Static(i18n.t("settings_hint_rest"), classes="hint", markup=False)

                yield Label(i18n.t("settings_section_search"), classes="section")
                yield Label(i18n.t("settings_label_limit"))
                yield Input(value=str(cfg.defaults.limit), id="set-limit", type="integer")
                yield Label(i18n.t("settings_label_ttl"))
                yield Input(value=str(cfg.cache.ttl_sec), id="set-cache-ttl", type="integer")
                yield Label(i18n.t("settings_label_reader"))
                yield Select(
                    [
                        (i18n.t("settings_reader_auto"), "auto"),
                        (i18n.t("settings_reader_local"), "local"),
                        (i18n.t("settings_reader_jina"), "jina"),
                    ],
                    value=reader,
                    allow_blank=False,
                    id="set-reader",
                )

                yield Label(i18n.t("settings_section_providers"), classes="section")
                yield Static(i18n.t("settings_hint_keys"), classes="hint", markup=False)
                yield Checkbox(i18n.t("settings_brave_enabled"), value=bool(brave.enabled), id="set-brave-enabled")
                yield Label(i18n.t("settings_brave_key"))
                yield Input(
                    value=brave.api_key or "",
                    id="set-brave-key",
                    password=True,
                    placeholder=i18n.t("settings_ph_brave_key"),
                )
                yield Checkbox(i18n.t("settings_tavily_enabled"), value=bool(tavily.enabled), id="set-tavily-enabled")
                yield Label(i18n.t("settings_tavily_key"))
                yield Input(
                    value=tavily.api_key or "",
                    id="set-tavily-key",
                    password=True,
                    placeholder=i18n.t("settings_ph_tavily_key"),
                )
                yield Checkbox(i18n.t("settings_searxng_enabled"), value=bool(searx.enabled), id="set-searxng-enabled")
                yield Label(i18n.t("settings_searxng_url"))
                yield Input(
                    value=searx.base_url or "",
                    id="set-searxng-url",
                    placeholder="https://searx.example.com",
                )
                yield Static(i18n.t("settings_hint_source_toggle"), classes="hint", markup=False)
            yield Static("", id="settings-error", markup=False)
            with Horizontal(id="settings-buttons"):
                yield Button(i18n.t("editor_save"), variant="primary", id="settings-save")
                yield Button(i18n.t("editor_cancel"), variant="default", id="settings-cancel")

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
            raise ValueError(i18n.t("settings_err_int", label=label))
        value = int(raw)
        if not (low <= value <= high):
            raise ValueError(i18n.t("settings_err_range", label=label, low=low, high=high))
        return value

    def _env(self, name: str) -> str:
        return (os.environ.get(name) or "").strip()

    def _collect(self) -> AppConfig:
        cfg = self._config.model_copy(deep=True)
        language = self.query_one("#set-language", Select).value
        if language in ("auto", "ja", "en"):
            cfg.ui.language = str(language)
        host = self.query_one("#set-host", Input).value.strip()
        if not host or any(ch.isspace() for ch in host):
            raise ValueError(i18n.t("settings_err_host"))
        cfg.server.host = host
        cfg.server.port = self._read_int("#set-port", 1, 65535, i18n.t("label_port"))
        cfg.server.autostart = self.query_one("#set-autostart", Checkbox).value
        cfg.defaults.limit = self._read_int("#set-limit", 1, 50, i18n.t("label_limit"))
        ttl = self._read_int("#set-cache-ttl", 0, 86400, i18n.t("label_ttl"))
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
            errors.append(i18n.t("settings_err_brave"))
        cfg.providers["brave"] = brave

        tavily = cfg.providers.get("tavily") or ProviderConfig()
        tavily.api_key = self.query_one("#set-tavily-key", Input).value.strip()
        tavily.enabled = self.query_one("#set-tavily-enabled", Checkbox).value
        if tavily.enabled and not (tavily.api_key or self._env("HIKARI_TAVILY_API_KEY")):
            errors.append(i18n.t("settings_err_tavily"))
        cfg.providers["tavily"] = tavily

        searx = cfg.providers.get("searxng") or ProviderConfig()
        searx.base_url = self.query_one("#set-searxng-url", Input).value.strip().rstrip("/")
        searx.enabled = self.query_one("#set-searxng-enabled", Checkbox).value
        effective_url = searx.base_url or self._env("HIKARI_SEARXNG_URL")
        if searx.enabled:
            if not effective_url:
                errors.append(i18n.t("settings_err_searxng_url"))
            elif not effective_url.startswith(("http://", "https://")):
                errors.append(i18n.t("settings_err_searxng_scheme"))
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
class HelpScreen(ModalScreen[None]):
    BINDINGS = [
        Binding("escape,enter,q,f1", "close", "閉じる"),
    ]

    def __init__(self, api_base: str, docs_url: str, mcp_url: str, stdio_command: str) -> None:
        super().__init__()
        self._text = i18n.t("help_markup").format(
            api=api_base, docs=docs_url, mcp=mcp_url, stdio=stdio_command
        )
        translate_bindings(self, _HELP_DESCRIPTIONS, i18n.t)

    def compose(self) -> ComposeResult:
        with Vertical(id="help-box"):
            yield Static(i18n.t("help_title"), id="help-title", markup=False)
            with VerticalScroll(id="help-scroll"):
                yield Static(self._text, id="help-body")
            with Horizontal(id="help-buttons"):
                yield Button(i18n.t("help_close"), variant="primary", id="help-close")

    def on_mount(self) -> None:
        self.query_one("#help-close", Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        self.dismiss(None)

    def action_close(self) -> None:
        self.dismiss(None)