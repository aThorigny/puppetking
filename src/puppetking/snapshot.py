"""Compare values with a reference text file, updated only on request.

The reference is a small UTF-8 text file made to be read in a diff and kept with the
tests: one ``name = value`` line per value, the value being written as JSON::

    # Puppet King snapshot, format 1
    gold = 215.5
    traits = ["brave", "charming"]
    skills > diplomacy = 8

A missing or different reference always fails: the file is written only when the
caller passes ``update=True``.

This module uses only the Python standard library and pure-Python modules in
:mod:`puppetking`, so it can be imported on any platform.
"""

from __future__ import annotations

import json
import math
import os
from collections import Counter
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any, Literal

from .paradox_text import Block, Op, Tagged
from .save_views import Character

__all__ = [
    "SnapshotError",
    "SnapshotFormatError",
    "check_snapshot",
]

HEADER = "# Puppet King snapshot, format 1"
_SEPARATOR = " > "
_FLOAT_TOL = 1e-9
_MAX_LINES = 12
_MAX_REPR = 120
_MISSING = object()

Tolerance = float | Mapping[str, float]


class SnapshotError(AssertionError):
    """Raised when values differ from their reference file, or when it is missing."""


class SnapshotFormatError(ValueError):
    """Raised when a reference file cannot be read as a snapshot."""


@dataclass(frozen=True, slots=True)
class _Line:
    label: str
    value: Any


# --- values to lines ---------------------------------------------------------
def _is_plain(value: object) -> bool:
    return value is None or isinstance(value, (bool, int, float, str))


def _flatten(name: str, value: Any, label: str, out: dict[str, _Line]) -> None:
    """Add one line per plain value or list of plain values found in ``value``."""
    if isinstance(value, Character):
        value = {f.name: getattr(value, f.name) for f in fields(value) if f.name != "raw"}
    if isinstance(value, (set, frozenset)):
        try:
            value = sorted(value)
        except TypeError:
            raise TypeError(f"value {name!r}: a set of mixed types has no stable order") from None

    if _is_plain(value):
        _add(name, label, value, out)
    elif isinstance(value, (list, tuple)):
        if all(_is_plain(item) for item in value):
            _add(name, label, list(value), out)
        else:
            for index, item in enumerate(value):
                _flatten(f"{name}[{index}]", item, label, out)
    elif isinstance(value, Tagged):
        _flatten(f"{name}{_SEPARATOR}{value.tag}", value.value, label, out)
    elif isinstance(value, Op):
        _flatten(f"{name}{_SEPARATOR}{value.op}", value.value, label, out)
    elif isinstance(value, Block):
        if not len(value) and not value.extra:
            _add(name, label, {}, out)
            return
        for key in value.keys():
            found = value.get_all(key)
            for index, item in enumerate(found):
                suffix = f"[{index}]" if len(found) > 1 else ""
                _flatten(f"{name}{_SEPARATOR}{key}{suffix}", item, label, out)
        if value.extra:
            _flatten(f"{name}{_SEPARATOR}(no key)", value.extra, label, out)
    elif isinstance(value, Mapping):
        if not value:
            _add(name, label, {}, out)
        for key, item in value.items():
            _flatten(f"{name}{_SEPARATOR}{key}", item, label, out)
    else:
        raise TypeError(
            f"value {name!r} cannot be written to a snapshot: {type(value).__name__} "
            "(use numbers, text, lists, or mappings)"
        )


def _add(name: str, label: str, value: Any, out: dict[str, _Line]) -> None:
    if name in out:
        raise ValueError(f"two values have the same name in the snapshot: {name!r}")
    out[name] = _Line(label, value)


def _lines_of(values: Mapping[str, Any]) -> dict[str, _Line]:
    if not isinstance(values, Mapping):
        raise TypeError(f"values must be a mapping of names, got {type(values).__name__}")
    if not values:
        raise ValueError("no value to compare: give at least one name")
    out: dict[str, _Line] = {}
    for label, value in values.items():
        if not isinstance(label, str) or not label.strip():
            raise ValueError(f"value names must be non-empty text, got {label!r}")
        _flatten(label, value, label, out)
    return out


# --- text file ---------------------------------------------------------------
def _json(value: Any) -> str:
    text = json.dumps(value, ensure_ascii=False)
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return json.dumps(value)
    return text


def _name_text(name: str) -> str:
    plain = name.isprintable() and name == name.strip() and "=" not in name and name[0] not in '"#'
    return name if plain else _json(name)


def _render(values: Mapping[str, Any]) -> str:
    lines = [HEADER, *(f"{_name_text(name)} = {_json(value)}" for name, value in values.items())]
    return "\n".join(lines) + "\n"


def _is_snapshot(path: Path) -> bool:
    with path.open("rb") as stream:
        return stream.read(len(HEADER) + 3).removeprefix(b"\xef\xbb\xbf").startswith(
            HEADER.encode("ascii")
        )


def _parse(path: Path) -> dict[str, Any]:
    if not _is_snapshot(path):
        raise SnapshotFormatError(f"{path} is not a snapshot: its first line is not {HEADER!r}")
    values: dict[str, Any] = {}
    try:
        text = path.read_bytes().decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise SnapshotFormatError(f"{path} is not UTF-8 text: {exc}") from None
    for number, raw_line in enumerate(text.split("\n"), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        try:
            if line.startswith('"'):
                name, end = json.JSONDecoder().raw_decode(line)
                _, equals, value_text = line[end:].partition("=")
            else:
                name, equals, value_text = line.partition("=")
                name = name.rstrip()
            if not equals or not name:
                raise ValueError("expected 'name = value'")
            value = json.loads(value_text)
            if not (
                _is_plain(value)
                or value == {}
                or (isinstance(value, list) and all(_is_plain(item) for item in value))
            ):
                raise ValueError("a value is a number, a text, true, false, null, or a list")
        except (ValueError, RecursionError) as exc:
            raise SnapshotFormatError(f"{path}, line {number}: {exc}") from None
        if name in values:
            raise SnapshotFormatError(f"{path}, line {number}: {name!r} appears twice")
        values[name] = value
    return values


def _write(path: Path, values: Mapping[str, Any]) -> None:
    if path.exists() and not _is_snapshot(path):
        raise SnapshotFormatError(f"{path} exists and is not a snapshot: it was not replaced")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        temporary.write_bytes(_render(values).encode("utf-8"))
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


# --- comparison --------------------------------------------------------------
def _is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _plain_equal(expected: Any, actual: Any, tolerance: float) -> bool:
    if _is_number(expected) and _is_number(actual):
        if expected == actual:
            return True
        if isinstance(expected, float) and math.isnan(expected):
            return isinstance(actual, float) and math.isnan(actual)
        return math.isclose(expected, actual, rel_tol=0.0, abs_tol=tolerance + _FLOAT_TOL)
    return type(expected) is type(actual) and expected == actual


def _equal(expected: Any, actual: Any, tolerance: float) -> bool:
    if expected in ({}, []) and actual in ({}, []):
        return True  # an empty Paradox block can be an empty list
    if isinstance(expected, list) and isinstance(actual, list):
        return len(expected) == len(actual) and all(
            _plain_equal(a, b, tolerance) for a, b in zip(expected, actual, strict=True)
        )
    return _plain_equal(expected, actual, tolerance)


def _short(value: Any) -> str:
    text = _json(value)
    return text if len(text) <= _MAX_REPR else text[: _MAX_REPR - 1] + "…"


def _describe(name: str, expected: Any, actual: Any) -> str:
    if expected is _MISSING:
        return f"{name}: not in the reference, got {_short(actual)}"
    if actual is _MISSING:
        return f"{name}: expected {_short(expected)}, got no value"
    if isinstance(expected, list) and isinstance(actual, list) and expected and actual:
        before = Counter(map(_json, expected))
        after = Counter(map(_json, actual))
        gone = [json.loads(item) for item in (before - after).elements()]
        new = [json.loads(item) for item in (after - before).elements()]
        if not gone and not new:
            return f"{name}: same items in another order, got {_short(actual)}"
        parts = []
        if gone:
            parts.append(f"missing {_short(gone)}")
        if new:
            parts.append(f"new {_short(new)}")
        return f"{name}: {', '.join(parts)}"
    return f"{name}: expected {_short(expected)}, got {_short(actual)}"


def _check_tolerance(tolerance: Tolerance, labels: Mapping[str, Any]) -> dict[str, float]:
    if isinstance(tolerance, Mapping):
        unknown = [str(label) for label in tolerance if label not in labels]
        if unknown:
            raise ValueError(f"tolerance given for unknown values: {', '.join(unknown)}")
        result = {label: tolerance.get(label, 0.0) for label in labels}
    else:
        result = dict.fromkeys(labels, tolerance)
    for amount in result.values():
        if not _is_number(amount) or not 0 <= amount < math.inf:
            raise ValueError(f"tolerance must be a number of at least 0, got {amount!r}")
    return result


def check_snapshot(
    values: Mapping[str, Any],
    reference: str | os.PathLike[str],
    *,
    update: bool = False,
    tolerance: Tolerance = 0.0,
    received: str | os.PathLike[str] | None = None,
) -> Literal["matched", "created", "updated"]:
    """Compare ``values`` with the text file ``reference``.

    ``values`` maps names to numbers, text, booleans, ``None``, lists, mappings, a
    :class:`Character`, or parsed save blocks; nested values get one line each. Every
    value must be in the reference and the other way round. Lists are compared in
    order. ``tolerance`` is the largest accepted difference between two numbers, for
    every value or per name (``{"gold": 1.0}``).

    With ``update=False``, nothing is written to ``reference``: a missing or different
    reference raises :class:`SnapshotError`, and the values are written to
    ``received`` when it is given, so that they can be accepted later by copying that
    file. With ``update=True``, the reference is written when it is missing or
    different; numbers within the tolerance keep their old value and a reference that
    matches is left untouched. An existing file that is not a snapshot is never
    replaced: :class:`SnapshotFormatError` is raised.
    """
    actual_lines = _lines_of(values)
    tolerances = _check_tolerance(tolerance, values)
    actual = {name: line.value for name, line in actual_lines.items()}
    path = Path(reference)
    received_path = Path(received) if received is not None else None

    expected: dict[str, Any] = {}
    exists = path.exists()
    if exists:
        try:
            expected = _parse(path)
        except SnapshotFormatError:
            if not update or not _is_snapshot(path):
                raise

    merged: dict[str, Any] = {}
    differences: list[str] = []
    for name, value in actual.items():
        old = expected.get(name, _MISSING)
        if old is not _MISSING and _equal(old, value, tolerances[actual_lines[name].label]):
            merged[name] = old
        else:
            merged[name] = value
            differences.append(_describe(name, old, value))
    differences += [
        _describe(name, value, _MISSING) for name, value in expected.items() if name not in actual
    ]

    if not differences or update:
        if received_path is not None:
            _forget(received_path)
        if not differences:
            return "matched"
        _write(path, merged)
        return "updated" if exists else "created"

    if received_path is not None:
        _write(received_path, actual)
    raise SnapshotError(_failure_message(path, received_path, exists, differences, len(merged)))


def _forget(received: Path) -> None:
    """Remove the values left by an earlier failure, now out of date."""
    with suppress(OSError):
        if received.is_file() and _is_snapshot(received):
            received.unlink()


def _failure_message(
    path: Path, received: Path | None, exists: bool, differences: list[str], total: int
) -> str:
    if exists:
        lines = [f"{len(differences)} difference(s) with the reference {path.name}:"]
    else:
        lines = [f"no reference {path.name} yet; {total} value(s) read:"]
        differences = [text.replace("not in the reference, got ", "") for text in differences]
    lines += [f"  {text}" for text in differences[:_MAX_LINES]]
    if len(differences) > _MAX_LINES:
        lines.append(f"  … and {len(differences) - _MAX_LINES} more")
    lines.append(f"reference: {path}")
    if received is not None:
        lines.append(f"values read: {received} (copy it over the reference to accept them)")
    return "\n".join(lines)
