"""Lazy block indexer for Paradox text files (CK3 saves).

Scans a single block level once to locate direct ``key=value`` entries without
building Python objects for nested blocks. Uses only the Python standard
library and pure-Python modules in :mod:`puppetking`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .paradox_text import (
    _TOK_BAD,
    _TOK_LBRACE,
    _TOK_OP,
    _TOK_RBRACE,
    _TOK_STRING,
    _TOK_WORD,
    _TOKEN_RE,
    _bad_token_error,
    _decode_string,
    _decode_word,
    _is_tag_word,
    _normalize_bounds,
)
from .save_errors import SaveFormatError

__all__ = [
    "Entry",
    "index_block",
]

# Interesting bytes while skipping a nested block: braces, strings, and comments.
_SKIP_RE = re.compile(rb'[{}"#]')

# Quoted string without possessive quantifiers (early Python 3.11 compatibility).
_STRING_RE = re.compile(rb'"[^"\\]*(?:\\.[^"\\]*)*"', re.DOTALL)


@dataclass(frozen=True, slots=True)
class Entry:
    """Direct ``key=value`` child located inside a Paradox block.

    ``data[start:end]`` is the exact value slice to pass to
    :func:`puppetking.paradox_text.parse_value`. For non-``=`` operators
    (``<``, ``>``, ``<=``, ``>=``, ``!=``, ``?=``), the slice covers the value
    only (operator excluded).
    """

    key: str
    start: int
    end: int


def _skip_block(data: bytes, pos: int, end: int) -> int:
    """Skip a ``{ ... }`` block starting at ``data[pos] == b'{'``.

    Returns the byte offset immediately after the matching ``}``. Quoted
    strings (including ``\\"`` and ``\\\\`` escapes) and ``#`` comments are
    skipped without copying slices or iterating byte-by-byte in Python.
    """
    open_offset = pos
    pos += 1
    depth = 1
    search = _SKIP_RE.search
    match_string = _STRING_RE.match
    find_nl = data.find

    while True:
        m = search(data, pos, end)
        if m is None:
            raise SaveFormatError("unclosed '{'", offset=open_offset)
        idx = m.start()
        ch = data[idx]
        if ch == 125:  # '}'
            depth -= 1
            pos = idx + 1
            if depth == 0:
                return pos
        elif ch == 123:  # '{'
            depth += 1
            pos = idx + 1
        elif ch == 34:  # '"'
            sm = match_string(data, idx, end)
            if sm is None:
                raise SaveFormatError("unterminated string", offset=idx)
            pos = sm.end()
        else:  # '#'
            nl = find_nl(b"\n", idx + 1, end)
            if nl == -1:
                raise SaveFormatError("unclosed '{'", offset=open_offset)
            pos = nl + 1


def index_block(data: bytes, start: int = 0, end: int | None = None) -> list[Entry]:
    """List direct ``key=value`` children inside ``data[start:end]``.

    ``data[start:end]`` must be the contents of a block (between its outer
    ``{`` and ``}``, or the whole game state for the top level). Nested blocks
    are skipped without indexing their contents, and bare values without a key
    are ignored (they remain readable when parsing the parent block with
    :func:`puppetking.paradox_text.parse_value`). Repeated keys are all kept
    in order of appearance. For non-``=`` operators (``<``, ``>``, ``<=``,
    ``>=``, ``!=``, ``?=``), each entry's slice covers the value only
    (operator excluded).

    Raises :class:`SaveFormatError` with the byte offset on unbalanced braces
    or malformed Paradox syntax.
    """
    pos, end_idx = _normalize_bounds(data, start, end)
    match_fn = _TOKEN_RE.match
    entries: list[Entry] = []
    pending: re.Match[bytes] | None = None

    while True:
        if pending is not None:
            m = pending
            pending = None
        else:
            m = match_fn(data, pos, end_idx)
            if m is None:
                return entries
            pos = m.end()

        kind = m.lastindex

        if kind == _TOK_WORD or kind == _TOK_STRING:
            m2 = match_fn(data, pos, end_idx)
            if m2 is None:
                return entries
            pos = m2.end()
            k2 = m2.lastindex

            if k2 == _TOK_OP:
                raw_key = m.group(kind)
                key = (
                    _decode_string(raw_key)
                    if kind == _TOK_STRING
                    else raw_key.decode("utf-8", "replace")
                )
                m3 = match_fn(data, pos, end_idx)
                if m3 is None:
                    op_text = m2.group(k2).decode("ascii")
                    raise SaveFormatError(f"expected value after {op_text!r}", offset=end_idx)
                pos = m3.end()
                k3 = m3.lastindex
                val_start = m3.start(k3)

                if k3 == _TOK_LBRACE:
                    val_end = _skip_block(data, val_start, end_idx)
                    pos = val_end
                elif k3 == _TOK_WORD:
                    val_end = pos
                    raw3 = m3.group(k3)
                    val3 = _decode_word(raw3)
                    if _is_tag_word(raw3, val3):
                        m4 = match_fn(data, pos, end_idx)
                        if m4 is not None:
                            k4 = m4.lastindex
                            if k4 == _TOK_LBRACE:
                                val_end = _skip_block(data, m4.start(k4), end_idx)
                                pos = val_end
                            else:
                                pending = m4
                                pos = m4.end()
                elif k3 == _TOK_STRING:
                    val_end = pos
                elif k3 == _TOK_BAD:
                    raise _bad_token_error(m3.group(k3), val_start)
                else:
                    op_text = m2.group(k2).decode("ascii")
                    bad = m3.group(k3).decode("ascii")
                    raise SaveFormatError(
                        f"expected value after {op_text!r}, got {bad!r}",
                        offset=val_start,
                    )

                entries.append(Entry(key, val_start, val_end))
                continue

            pending = m2
            continue

        if kind == _TOK_LBRACE:
            pos = _skip_block(data, m.start(kind), end_idx)
            continue

        if kind == _TOK_RBRACE:
            raise SaveFormatError("unexpected '}'", offset=m.start(kind))

        if kind == _TOK_OP:
            op_text = m.group(kind).decode("ascii")
            raise SaveFormatError(f"unexpected operator {op_text!r}", offset=m.start(kind))

        raise _bad_token_error(m.group(kind), m.start(kind))
