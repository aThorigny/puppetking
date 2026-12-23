"""Pure-Python parser for the Paradox text format (CK3 saves and script files).

Parses raw ``bytes`` slices without copying the input buffer and without importing
any Windows-only modules.

Example::

    from puppetking.paradox_text import parse

    block = parse(b'gold={ value=28.5 } traits={ 3 39 } name="Ottone"')
    block["gold"]["value"]  # 28.5
    block["traits"]         # [3, 39]
"""

from __future__ import annotations

import re
import sys
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import Any

from .save_errors import SaveFormatError, SavePathError

__all__ = [
    "Block",
    "Op",
    "Tagged",
    "parse",
    "parse_value",
]

_MAX_DEPTH = 1000
_UTF8_BOM = b"\xef\xbb\xbf"

# Single compiled bytes tokenizer: skips whitespace and '#' comments in C before
# capturing the next token. Backtracking stays linear: a comment always runs to the
# end of its line, and the fallback token never matches whitespace or '#', so only
# trailing whitespace at the end of the slice is retried, once per character.
#
# Giving characters back never changes the result here, so the repeated groups are
# possessive: a normal repeated group keeps about 100 bytes of memory per turn, and
# 10 MB of spaces needed 1 GB. Possessive groups misbehave before Python 3.11.5
# (python/cpython#106052), where the normal ones are kept.
_POSSESSIVE = b"+" if sys.version_info >= (3, 11, 5) else b""
_STRING = rb'"[^"\\]*(?:\\.[^"\\]*)*' + _POSSESSIVE + rb'"'
_TOKEN_RE = re.compile(
    rb"(?:\s|#[^\r\n]*(?![^\r\n]))*" + _POSSESSIVE + rb"(?:"
    rb"(" + _STRING + rb")"
    rb"|(\{)"
    rb"|(\})"
    rb"|(<=|>=|!=|\?=|[=<>])"
    rb"|((?:[^\s\"={}<>#!?]+|[!?](?!=))+" + _POSSESSIVE + rb")"
    rb"|([^\s#])"
    rb")",
    re.DOTALL,
)
_TOK_STRING = 1
_TOK_LBRACE = 2
_TOK_RBRACE = 3
_TOK_OP = 4
_TOK_WORD = 5
_TOK_BAD = 6

_UNESCAPE_RE = re.compile(rb'\\(["\\])')
# Python refuses to convert thousands of digits: such a number is kept as text.
_MAX_INT_LENGTH = 600
_INT_RE = re.compile(rb"[+-]?\d+")
_FLOAT_RE = re.compile(rb"[+-]?(?:\d+\.\d+|\.\d+)")
_DATE_RE = re.compile(rb"-?\d+\.\d+\.\d+")


@dataclass(frozen=True, slots=True)
class Op:
    """A value paired with a non-``=`` operator such as ``<``, ``>=``, ``!=``, or ``?=``."""

    op: str
    value: Any


@dataclass(frozen=True, slots=True)
class Tagged:
    """A block or list preceded by a bare tag word, such as ``rgb { 1 2 3 }``."""

    tag: str
    value: Any


class Block:
    """Ordered container of Paradox ``key=value`` pairs that preserves repeated keys.

    Bare values that appear alongside pairs inside the same block are stored in
    order in :attr:`extra`.
    """

    __slots__ = ("_pairs", "_index", "extra")

    def __init__(
        self,
        pairs: Iterable[tuple[str, Any]] = (),
        extra: Iterable[Any] = (),
    ) -> None:
        pair_list = list(pairs)
        index: dict[str, list[int]] = {}
        for pos, (key, _) in enumerate(pair_list):
            positions = index.get(key)
            if positions is None:
                index[key] = [pos]
            else:
                positions.append(pos)
        self._pairs: list[tuple[str, Any]] = pair_list
        self._index: dict[str, list[int]] = index
        self.extra: list[Any] = list(extra)

    @classmethod
    def _from_parts(
        cls,
        pairs: list[tuple[str, Any]],
        index: dict[str, list[int]],
        extra: list[Any],
    ) -> Block:
        block = cls.__new__(cls)
        block._pairs = pairs
        block._index = index
        block.extra = extra
        return block

    def _ambiguous_error(self, key: str, count: int) -> SavePathError:
        return SavePathError(
            f"key {key!r} appears {count} times; use get_all({key!r}) instead"
        )

    def __getitem__(self, key: str) -> Any:
        positions = self._index.get(key)
        if positions is None:
            raise KeyError(key)
        if len(positions) > 1:
            raise self._ambiguous_error(key, len(positions))
        return self._pairs[positions[0]][1]

    def get(self, key: str, default: Any = None) -> Any:
        """Return the single value for ``key``, or ``default`` if absent.

        Raises :class:`SavePathError` if ``key`` appears more than once.
        """
        positions = self._index.get(key)
        if positions is None:
            return default
        if len(positions) > 1:
            raise self._ambiguous_error(key, len(positions))
        return self._pairs[positions[0]][1]

    def get_all(self, key: str) -> list[Any]:
        """Return all values associated with ``key`` in order of appearance."""
        positions = self._index.get(key)
        if positions is None:
            return []
        pairs = self._pairs
        return [pairs[i][1] for i in positions]

    def keys(self) -> list[str]:
        """Return unique keys in order of first appearance."""
        return list(self._index)

    def items(self) -> list[tuple[str, Any]]:
        """Return all ``(key, value)`` pairs in order, including repeated keys."""
        return list(self._pairs)

    def __len__(self) -> int:
        return len(self._pairs)

    def __contains__(self, key: object) -> bool:
        return key in self._index

    def __iter__(self) -> Iterator[str]:
        return iter(self._index)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Block):
            return NotImplemented
        return self._pairs == other._pairs and self.extra == other.extra

    def __repr__(self) -> str:
        if not self._pairs and not self.extra:
            return "Block()"
        n_pairs = len(self._pairs)
        pair_label = "1 pair" if n_pairs == 1 else f"{n_pairs} pairs"
        parts = [pair_label]
        keys = list(self._index)
        if keys:
            shown = ", ".join(repr(k) for k in keys[:5])
            if len(keys) > 5:
                shown += f", ... (+{len(keys) - 5})"
            parts.append(f"keys=[{shown}]")
        if self.extra:
            parts.append(f"extra={len(self.extra)}")
        return f"Block({', '.join(parts)})"


class _Frame:
    """Explicit stack frame for an open block during parsing."""

    __slots__ = ("pairs", "index", "extra", "open_offset", "key", "op", "tag")

    def __init__(
        self,
        open_offset: int,
        key: str | None,
        op: str | None,
        tag: str | None,
    ) -> None:
        self.pairs: list[tuple[str, Any]] = []
        self.index: dict[str, list[int]] = {}
        self.extra: list[Any] = []
        self.open_offset: int = open_offset
        self.key: str | None = key
        self.op: str | None = op
        self.tag: str | None = tag


def _decode_string(raw: bytes) -> str:
    inner = raw[1:-1]
    if b"\\" in inner:
        inner = _UNESCAPE_RE.sub(rb"\1", inner)
    return inner.decode("utf-8", "replace")


def _decode_word(raw: bytes) -> int | float | bool | str:
    b0 = raw[0]
    if 48 <= b0 <= 57 or b0 == 45 or b0 == 43 or b0 == 46:
        if b"." not in raw:
            if len(raw) <= _MAX_INT_LENGTH and _INT_RE.fullmatch(raw):
                return int(raw)
        elif _FLOAT_RE.fullmatch(raw):
            return float(raw)
        return raw.decode("utf-8", "replace")
    if raw == b"yes":
        return True
    if raw == b"no":
        return False
    return raw.decode("utf-8", "replace")


def _is_tag_word(raw: bytes, val: Any) -> bool:
    if not isinstance(val, str):
        return False
    b0 = raw[0]
    if 48 <= b0 <= 57 or b0 == 45:
        return _DATE_RE.fullmatch(raw) is None
    return True


def _bad_token_error(raw: bytes, offset: int) -> SaveFormatError:
    if raw == b'"':
        return SaveFormatError("unterminated string", offset=offset)
    return SaveFormatError(f"unexpected byte {raw!r}", offset=offset)


def _normalize_bounds(data: bytes, start: int, end: int | None) -> tuple[int, int]:
    start_idx, end_idx, _ = slice(start, end).indices(len(data))
    if end_idx - start_idx >= 3 and data[start_idx : start_idx + 3] == _UTF8_BOM:
        start_idx += 3
    return start_idx, end_idx


def _parse_loop(
    data: bytes,
    pos: int,
    end: int,
    stack: list[_Frame],
    *,
    is_value: bool,
) -> tuple[Any, int]:
    match_fn = _TOKEN_RE.match
    max_stack = _MAX_DEPTH if is_value else _MAX_DEPTH + 1
    pending: re.Match[bytes] | None = None
    cur = stack[-1]

    while True:
        if pending is not None:
            m = pending
            pending = None
        else:
            m = match_fn(data, pos, end)
            if m is None:
                if is_value or len(stack) > 1:
                    raise SaveFormatError("unclosed '{'", offset=cur.open_offset)
                return Block._from_parts(cur.pairs, cur.index, cur.extra), pos
            pos = m.end()

        kind = m.lastindex

        if kind == _TOK_WORD or kind == _TOK_STRING:
            raw = m.group(kind)
            m2 = match_fn(data, pos, end)
            if m2 is not None:
                pos = m2.end()
                k2 = m2.lastindex
                if k2 == _TOK_OP:
                    key = (
                        _decode_string(raw)
                        if kind == _TOK_STRING
                        else raw.decode("utf-8", "replace")
                    )
                    raw_op = m2.group(k2)
                    op = "=" if raw_op == b"=" else raw_op.decode("ascii")

                    m3 = match_fn(data, pos, end)
                    if m3 is None:
                        raise SaveFormatError(f"expected value after {op!r}", offset=end)
                    pos = m3.end()
                    k3 = m3.lastindex

                    if k3 == _TOK_LBRACE:
                        if len(stack) >= max_stack:
                            raise SaveFormatError(
                                f"maximum nesting depth ({_MAX_DEPTH}) exceeded",
                                offset=m3.start(k3),
                            )
                        cur = _Frame(m3.start(k3), key, op, None)
                        stack.append(cur)
                        continue

                    if k3 == _TOK_WORD:
                        raw3 = m3.group(k3)
                        val: Any = _decode_word(raw3)
                        if _is_tag_word(raw3, val):
                            m4 = match_fn(data, pos, end)
                            if m4 is not None:
                                pos = m4.end()
                                k4 = m4.lastindex
                                if k4 == _TOK_LBRACE:
                                    if len(stack) >= max_stack:
                                        raise SaveFormatError(
                                            f"maximum nesting depth ({_MAX_DEPTH}) exceeded",
                                            offset=m4.start(k4),
                                        )
                                    cur = _Frame(m4.start(k4), key, op, val)
                                    stack.append(cur)
                                    continue
                                pending = m4
                    elif k3 == _TOK_STRING:
                        val = _decode_string(m3.group(k3))
                    elif k3 == _TOK_BAD:
                        raise _bad_token_error(m3.group(k3), m3.start(k3))
                    else:
                        bad = m3.group(k3).decode("ascii")
                        raise SaveFormatError(
                            f"expected value after {op!r}, got {bad!r}",
                            offset=m3.start(k3),
                        )

                    cur_pairs = cur.pairs
                    cur_index = cur.index
                    idx = len(cur_pairs)
                    cur_pairs.append((key, val if op == "=" else Op(op, val)))
                    positions = cur_index.get(key)
                    if positions is None:
                        cur_index[key] = [idx]
                    else:
                        positions.append(idx)
                    continue

                if kind == _TOK_WORD and k2 == _TOK_LBRACE:
                    val = _decode_word(raw)
                    if _is_tag_word(raw, val):
                        if len(stack) >= max_stack:
                            raise SaveFormatError(
                                f"maximum nesting depth ({_MAX_DEPTH}) exceeded",
                                offset=m2.start(k2),
                            )
                        cur = _Frame(m2.start(k2), None, None, val)
                        stack.append(cur)
                        continue
                    pending = m2
                    cur.extra.append(val)
                    continue

                pending = m2

            cur.extra.append(_decode_string(raw) if kind == _TOK_STRING else _decode_word(raw))
            continue

        if kind == _TOK_RBRACE:
            if not is_value and len(stack) == 1:
                raise SaveFormatError("unexpected '}'", offset=m.start(kind))
            closed = stack.pop()
            if closed.pairs:
                finished: Any = Block._from_parts(closed.pairs, closed.index, closed.extra)
            elif closed.extra:
                finished = closed.extra
            else:
                finished = Block()
            if closed.tag is not None:
                finished = Tagged(closed.tag, finished)
            if not stack:
                return finished, pos
            cur = stack[-1]
            if closed.key is not None:
                cur_pairs = cur.pairs
                cur_index = cur.index
                idx = len(cur_pairs)
                pair_val = (
                    finished
                    if closed.op == "=" or closed.op is None
                    else Op(closed.op, finished)
                )
                cur_pairs.append((closed.key, pair_val))
                positions = cur_index.get(closed.key)
                if positions is None:
                    cur_index[closed.key] = [idx]
                else:
                    positions.append(idx)
            else:
                cur.extra.append(finished)
            continue

        if kind == _TOK_LBRACE:
            if len(stack) >= max_stack:
                raise SaveFormatError(
                    f"maximum nesting depth ({_MAX_DEPTH}) exceeded",
                    offset=m.start(kind),
                )
            cur = _Frame(m.start(kind), None, None, None)
            stack.append(cur)
            continue

        if kind == _TOK_OP:
            op_text = m.group(kind).decode("ascii")
            raise SaveFormatError(f"unexpected operator {op_text!r}", offset=m.start(kind))

        raise _bad_token_error(m.group(kind), m.start(kind))


def parse(data: bytes, start: int = 0, end: int | None = None) -> Block:
    """Parse Paradox ``key=value`` pairs from ``data[start:end]`` into a :class:`Block`.

    Bare values at the top level are kept in order in ``block.extra``.
    Raises :class:`SaveFormatError` on malformed input, including the byte offset
    in ``data``.
    """
    start_idx, end_idx = _normalize_bounds(data, start, end)
    root = _Frame(-1, None, None, None)
    result, _ = _parse_loop(data, start_idx, end_idx, [root], is_value=False)
    return result


def parse_value(data: bytes, start: int = 0, end: int | None = None) -> Any:
    """Parse a single Paradox value from ``data[start:end]``.

    Returns a scalar (``int``, ``float``, ``bool``, ``str``), :class:`Block`,
    ``list``, or :class:`Tagged`. Raises :class:`SaveFormatError` if no value is
    present, if the value is malformed, or if any non-comment token remains after it.
    """
    start_idx, end_idx = _normalize_bounds(data, start, end)
    match_fn = _TOKEN_RE.match
    m = match_fn(data, start_idx, end_idx)
    if m is None:
        raise SaveFormatError("expected a value", offset=end_idx)
    pos = m.end()
    kind = m.lastindex

    if kind == _TOK_WORD:
        raw = m.group(kind)
        val: Any = _decode_word(raw)
        if _is_tag_word(raw, val):
            m2 = match_fn(data, pos, end_idx)
            if m2 is None:
                return val
            k2 = m2.lastindex
            if k2 == _TOK_LBRACE:
                frame = _Frame(m2.start(k2), None, None, val)
                result, pos = _parse_loop(data, m2.end(), end_idx, [frame], is_value=True)
            else:
                raise SaveFormatError("unexpected trailing token", offset=m2.start(k2))
        else:
            result = val
    elif kind == _TOK_STRING:
        result = _decode_string(m.group(kind))
    elif kind == _TOK_LBRACE:
        frame = _Frame(m.start(kind), None, None, None)
        result, pos = _parse_loop(data, pos, end_idx, [frame], is_value=True)
    elif kind == _TOK_RBRACE:
        raise SaveFormatError("unexpected '}'", offset=m.start(kind))
    elif kind == _TOK_OP:
        op_text = m.group(kind).decode("ascii")
        raise SaveFormatError(f"unexpected operator {op_text!r}", offset=m.start(kind))
    else:
        raise _bad_token_error(m.group(kind), m.start(kind))

    trailing = match_fn(data, pos, end_idx)
    if trailing is not None:
        tk = trailing.lastindex
        raise SaveFormatError("unexpected trailing token", offset=trailing.start(tk))
    return result
