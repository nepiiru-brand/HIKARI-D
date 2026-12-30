"""List item widgets and Rich renderables for the HIKARI-D TUI."""

from __future__ import annotations

from rich.text import Text
from textual.widgets import ListItem, Static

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
        text.append("手動", style="magenta")
    else:
        text.append("Web", style="cyan")
    bits: list[str] = []
    if info.item_count is not None:
        bits.append(f"{info.item_count}件")
    if not info.available:
        bits.append(info.reason or "利用不可")
    elif not info.enabled:
        bits.append("無効")
    if bits:
        text.append("  ")
        text.append(" · ".join(bits), style="red" if not info.available else "dim")
    return text


def result_text(result: SearchResult, width: int = 56) -> Text:
    text = Text(no_wrap=True, overflow="ellipsis")
    text.append(result.title, style="bold")
    text.append("\n")
    if result.kind == "manual":
        text.append("手動", style="bold magenta")
    else:
        text.append("Web", style="bold cyan")
    text.append(" ")
    text.append(result.source_name, style="dim")
    text.append("  ")
    snippet = result.snippet or "(スニペットなし)"
    if len(snippet) > width:
        snippet = snippet[: width - 1] + "…"
    text.append(snippet, style="dim")
    return text


class SourceListItem(ListItem):
    def __init__(self, info: SourceInfo, index: int) -> None:
        self.source_id = info.id
        self.source_index = index
        super().__init__(Static(source_text(info), markup=False))


class ResultListItem(ListItem):
    def __init__(self, result: SearchResult, index: int) -> None:
        self.result_id = result.id
        self.result_index = index
        super().__init__(Static(result_text(result), markup=False))
