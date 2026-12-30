"""List item widgets and Rich renderables for the HIKARI-D TUI."""

from __future__ import annotations

from rich.text import Text
from textual.widgets import ListItem, Static

from .. import i18n
from ..models import SearchResult, SourceInfo


def source_text(info: SourceInfo) -> Text:
    text = Text(no_wrap=True, overflow="ellipsis")
    if not info.available:
        text.append("[!] ", style="bold red")
    elif info.enabled:
        text.append("[x] ", style="bold green")
    else:
        text.append("[ ] ", style="dim")
    text.append(info.name, style="bold" if info.enabled else "dim")
    text.append("\n    ")
    if info.kind == "manual":
        text.append(i18n.t("kind_manual"), style="magenta")
    else:
        text.append(i18n.t("kind_web"), style="cyan")
    bits: list[str] = []
    if info.item_count is not None:
        bits.append(i18n.t("count_items", n=info.item_count))
    if not info.available:
        bits.append(info.reason or i18n.t("unavailable"))
    elif not info.enabled:
        bits.append(i18n.t("disabled"))
    if bits:
        text.append("  ")
        text.append(" · ".join(bits), style="red" if not info.available else "dim")
    return text


def result_text(result: SearchResult, width: int = 56) -> Text:
    text = Text(no_wrap=True, overflow="ellipsis")
    text.append(result.title, style="bold")
    text.append("\n")
    if result.kind == "manual":
        text.append(i18n.t("kind_manual"), style="bold magenta")
    else:
        text.append(i18n.t("kind_web"), style="bold cyan")
    text.append(" ")
    text.append(result.source_name, style="dim")
    text.append("  ")
    snippet = result.snippet or i18n.t("detail_no_snippet")
    if len(snippet) > width:
        snippet = snippet[: width - 1] + "…"
    text.append(snippet, style="dim")
    return text


class SourceListItem(ListItem):
    """A source row; keeps its ``SourceInfo`` so the label can be re-rendered."""

    def __init__(self, info: SourceInfo, index: int) -> None:
        self.source_id = info.id
        self.source_index = index
        self.info = info
        self._label = Static(source_text(info), markup=False)
        super().__init__(self._label)

    def refresh_text(self) -> None:
        """Re-render the label in the active language (used on language switch)."""
        self._label.update(source_text(self.info))


class ResultListItem(ListItem):
    """A result row; keeps its ``SearchResult`` so the label can be re-rendered."""

    def __init__(self, result: SearchResult, index: int) -> None:
        self.result_id = result.id
        self.result_index = index
        self.result = result
        self._label = Static(result_text(result), markup=False)
        super().__init__(self._label)

    def refresh_text(self) -> None:
        """Re-render the label in the active language (used on language switch)."""
        self._label.update(result_text(self.result))