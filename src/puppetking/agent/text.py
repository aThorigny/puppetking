"""Clean and shorten text that comes from the game before an agent reads it.

A mod, a save, a log or the screen can hold any text, including text written to mislead an
agent. This module cannot tell good text from bad: it removes invisible characters, hides
personal folders and keeps answers short. The real protection is that no tool can do more
than the :class:`~puppetking.agent.policy.Policy` allows.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from ..paradox_text import Block, Op, Tagged

MAX_REPLY_CHARS = 8000
MAX_LINE_CHARS = 400
# Control, format (zero-width, direction, tags), private use, surrogate, unassigned.
_HIDDEN = frozenset({"Cc", "Cf", "Co", "Cs", "Cn"})


def shorten(text: str, limit: int = MAX_LINE_CHARS) -> str:
    """Cut ``text`` to ``limit`` characters and say how many were removed."""
    if len(text) <= limit:
        return text
    return f"{text[:limit]}… ({len(text) - limit} more characters)"


class Cleaner:
    """Remove invisible characters and replace known folders by short labels."""

    def __init__(self, folders: Iterable[tuple[Path, str]] = ()):
        rules = []
        # Longest first, so that a folder inside another one keeps its own label.
        for folder, label in sorted(folders, key=lambda item: len(str(item[0])), reverse=True):
            parts = [re.escape(part) for part in re.split(r"[\\/]+", str(folder)) if part]
            if not parts:
                continue
            start = r"[\\/]" if str(folder)[0] in "\\/" else ""
            rules.append(
                (re.compile(start + r"[\\/]+".join(parts) + r"(?![\w.-])", re.IGNORECASE), label)
            )
        self._rules = rules

    def __call__(self, text: str, limit: int = MAX_LINE_CHARS) -> str:
        """Return ``text`` cleaned and cut to ``limit`` characters."""
        # Cleaning a very long text only to cut it afterwards would be wasted work.
        extra = max(0, len(text) - 20 * limit)
        visible = "".join(
            " " if ch in "\t\r\n" else ch
            for ch in text[: 20 * limit]
            if ch in "\t\r\n" or unicodedata.category(ch) not in _HIDDEN
        )
        for pattern, label in self._rules:
            visible = pattern.sub(lambda _match, label=label: label, visible)
        if extra or len(visible) > limit:
            hidden = max(0, len(visible) - limit) + extra
            return f"{visible[:limit]}… ({hidden} more characters)"
        return visible

    def lines(
        self, lines: Iterable[str], max_chars: int = MAX_REPLY_CHARS
    ) -> tuple[list[str], int]:
        """Return the cleaned lines that fit in ``max_chars`` and how many were left out."""
        kept: list[str] = []
        left_out = used = 0
        for line in lines:
            if left_out:
                left_out += 1
                continue
            clean = self(line)
            used += len(clean) + 4
            if used > max_chars:
                left_out = 1
            else:
                kept.append(clean)
        return kept, left_out


def _plain(value: Any, cleaner: Cleaner, depth: int, items: int, text: int) -> Any:
    """Convert a parsed save value to JSON data with bounded depth and width."""
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return cleaner(value, text)
    if isinstance(value, Op):
        return {value.op: _plain(value.value, cleaner, depth, items, text)}
    if isinstance(value, Tagged):
        return {cleaner(value.tag, text): _plain(value.value, cleaner, depth, items, text)}
    if isinstance(value, (Block, Mapping)):
        pairs = list(value.items())
        extra = list(getattr(value, "extra", ()))
        if depth <= 0:
            return f"{{{len(pairs) + len(extra)} entries}}"
        result: dict[str, Any] = {}
        repeated: set[str] = set()
        for raw_key, item in pairs[:items]:
            key = cleaner(str(raw_key), text)
            shown = _plain(item, cleaner, depth - 1, items, text)
            if key not in result:
                result[key] = shown
            elif key in repeated:
                result[key].append(shown)
            else:  # Paradox blocks can repeat a key: show every value in a list.
                repeated.add(key)
                result[key] = [result[key], shown]
        if len(pairs) > items:
            result["…"] = f"{len(pairs) - items} more keys"
        if extra:
            result["(values without a key)"] = _plain(extra, cleaner, depth - 1, items, text)
        return result
    if isinstance(value, (list, tuple)):
        if depth <= 0:
            return f"[{len(value)} values]"
        shown = [_plain(item, cleaner, depth - 1, items, text) for item in value[:items]]
        if len(value) > items:
            shown.append(f"… {len(value) - items} more values")
        return shown
    return cleaner(str(value), text)


def to_json_data(value: Any, cleaner: Cleaner, max_chars: int = MAX_REPLY_CHARS) -> Any:
    """Convert a parsed save value to JSON data that takes at most ``max_chars``.

    The deepest and longest parts are summarized first (``{12 entries}``), so the answer
    always shows the first levels.
    """
    for depth, items, text in ((6, 100, 400), (4, 50, 200), (3, 30, 120), (2, 20, 80), (1, 20, 60)):
        data = _plain(value, cleaner, depth, items, text)
        if len(json.dumps(data, ensure_ascii=False)) <= max_chars:
            return data
    return shorten(json.dumps(data, ensure_ascii=False), max_chars)
