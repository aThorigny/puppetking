"""Find the line of each key in a TOML text, for error messages.

``tomllib`` returns plain values without their position. This module walks a text
that ``tomllib`` already accepted and records on which line each key, table and list
item starts. It checks nothing itself: call it only on valid TOML.
"""

from __future__ import annotations

import re
import tomllib
from bisect import bisect_right

KeyPath = tuple[str | int, ...]

_BARE_KEY_RE = re.compile(r"[A-Za-z0-9_-]+")
_SPACE_RE = re.compile(r"[ \t]*")
_BLANK_RE = re.compile(r"(?:[ \t\r\n]|#[^\n]*)*")
_SCALAR_RE = re.compile(r"[^,\]}#\r\n]*")
# Longest delimiter first. A multi-line string may end with one or two extra quotes.
_STRING_RES = (
    re.compile(r'"""(?:[^\\]|\\.)*?"""(?:"{0,2})', re.DOTALL),
    re.compile(r"'''.*?'''(?:'{0,2})", re.DOTALL),
    re.compile(r'"(?:[^"\\\n]|\\.)*"'),
    re.compile(r"'[^'\n]*'"),
)


class _Walker:
    def __init__(self, text: str) -> None:
        self.text = text
        self.pos = 0
        self.lines: dict[KeyPath, int] = {}
        self._starts = [0, *(m.end() for m in re.finditer("\n", text))]
        self._table_counts: dict[KeyPath, int] = {}

    def _skip(self, pattern: re.Pattern[str]) -> str:
        match = pattern.match(self.text, self.pos)
        if match is None:
            raise ValueError(f"unexpected TOML content at offset {self.pos}")
        self.pos = match.end()
        return match.group()

    def _mark(self, path: KeyPath) -> None:
        self.lines.setdefault(path, bisect_right(self._starts, self.pos))

    def _string(self) -> str:
        for pattern in _STRING_RES:
            match = pattern.match(self.text, self.pos)
            if match is not None:
                self.pos = match.end()
                return match.group()
        raise ValueError(f"unexpected TOML string at offset {self.pos}")

    def _key(self) -> list[str]:
        parts: list[str] = []
        while True:
            self._skip(_SPACE_RE)
            if self.text[self.pos] in "\"'":
                parts.append(tomllib.loads(f"key = {self._string()}")["key"])
            else:
                parts.append(self._skip(_BARE_KEY_RE))
            self._skip(_SPACE_RE)
            if self.text[self.pos] != ".":
                return parts
            self.pos += 1

    def _resolve(self, parts: list[str]) -> KeyPath:
        """Path of a table header, going through the last item of each array of tables."""
        path: KeyPath = ()
        for part in parts:
            path = (*path, part)
            self._mark(path)
            if path in self._table_counts:
                path = (*path, self._table_counts[path] - 1)
        return path

    def _header(self) -> KeyPath:
        is_array = self.text.startswith("[[", self.pos)
        start = self.pos
        self.pos += 2 if is_array else 1
        parts = self._key()
        end = self.pos + (2 if is_array else 1)
        self.pos = start
        if is_array:
            array = (*self._resolve(parts[:-1]), parts[-1])
            self._mark(array)
            index = self._table_counts.get(array, 0)
            self._table_counts[array] = index + 1
            path: KeyPath = (*array, index)
            self._mark(path)
        else:
            path = self._resolve(parts)
        self.pos = end
        return path

    def _pair(self, table: KeyPath) -> None:
        start = self.pos
        parts = self._key()
        end = self.pos + 1  # after "="
        self.pos = start
        path = table
        for part in parts:
            path = (*path, part)
            self._mark(path)
        self.pos = end
        self._skip(_SPACE_RE)
        self._value(path)

    def _value(self, path: KeyPath) -> None:
        char = self.text[self.pos]
        if char in "\"'":
            self._string()
        elif char == "[":
            self._items(path, "]")
        elif char == "{":
            self._items(path, "}")
        else:
            self._skip(_SCALAR_RE)

    def _items(self, path: KeyPath, closing: str) -> None:
        self.pos += 1
        index = 0
        while True:
            self._skip(_BLANK_RE)
            if self.text[self.pos] == closing:
                self.pos += 1
                return
            if closing == "}":
                self._pair(path)
            else:
                self._mark((*path, index))
                self._value((*path, index))
                index += 1
            self._skip(_BLANK_RE)
            if self.text[self.pos] == ",":
                self.pos += 1

    def walk(self) -> dict[KeyPath, int]:
        table: KeyPath = ()
        while True:
            self._skip(_BLANK_RE)
            if self.pos >= len(self.text):
                return self.lines
            if self.text[self.pos] == "[":
                table = self._header()
            else:
                self._pair(table)


def key_lines(text: str) -> dict[KeyPath, int]:
    """Map each key path of ``text`` (valid TOML) to its line number, from 1.

    A path holds the key names and, inside lists, the item positions:
    ``("step", 0, "run")`` is the ``run`` key of the first ``[[step]]``.
    """
    return _Walker(text).walk()


def nearest_line(lines: dict[KeyPath, int], path: KeyPath) -> int:
    """Line of ``path`` or of its closest known parent, or 1."""
    while path:
        if path in lines:
            return lines[path]
        path = path[:-1]
    return 1
