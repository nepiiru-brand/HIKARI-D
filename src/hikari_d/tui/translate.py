"""Helpers for translating key-binding descriptions at runtime."""

from __future__ import annotations

import dataclasses
from collections.abc import Callable

from textual.binding import Binding


def translate_bindings(
    node: object,
    mapping: dict[tuple[str, str], str],
    translate: Callable[[str], str],
) -> None:
    """Rebuild ``node._bindings.key_to_bindings`` with translated descriptions.

    ``mapping`` maps ``(binding.key, binding.action)`` pairs to i18n keys and
    ``translate`` (``i18n.t``) is applied to each match; bindings not present
    in the mapping are left untouched.

    A *fresh* list is always assigned: ``App.__init__`` obtains its ``_bindings``
    via ``_merged_bindings.copy()``, which is a shallow copy that shares the same
    ``list`` objects with the class-level merged map, so mutating the lists in
    place would corrupt the class defaults for later instances (and tests).
    """
    bindings = getattr(node, "_bindings", None)
    if bindings is None:
        return
    rebuilt: dict[str, list[Binding]] = {}
    for key, items in bindings.key_to_bindings.items():
        new_items: list[Binding] = []
        for binding in items:
            t_key = mapping.get((binding.key, binding.action))
            if t_key is not None:
                binding = dataclasses.replace(binding, description=translate(t_key))
            new_items.append(binding)
        rebuilt[key] = new_items
    bindings.key_to_bindings = rebuilt