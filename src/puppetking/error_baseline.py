"""Save the errors of a load as a reference, and compare a later load with it.

This module is pure Python (no Windows, pytest, or ``puppetking.game`` imports).
"""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from .error_groups import ErrorGroup

_FORMAT = 1


class BaselineError(ValueError):
    """A baseline file cannot be read or written."""


@dataclass(frozen=True)
class Baseline:
    """Error signatures of one load, with the number of times each was written."""

    counts: dict[str, int]
    created: str
    game_version: str | None = None
    mods: tuple[str, ...] = ()


@dataclass(frozen=True)
class Comparison:
    """Errors of a load compared with a baseline.

    ``more`` holds the known errors written more often than in the baseline, with their
    earlier count. ``gone`` holds the signatures that were not written again.
    """

    new: list[ErrorGroup] = field(default_factory=list)
    more: list[tuple[ErrorGroup, int]] = field(default_factory=list)
    known: list[ErrorGroup] = field(default_factory=list)
    gone: list[str] = field(default_factory=list)


def compare(groups: Iterable[ErrorGroup], baseline: Baseline) -> Comparison:
    """Sort ``groups`` into new, more frequent, and known errors."""
    result = Comparison()
    seen = set()
    for group in groups:
        seen.add(group.signature)
        before = baseline.counts.get(group.signature)
        if before is None:
            result.new.append(group)
        elif group.count > before:
            result.more.append((group, before))
        else:
            result.known.append(group)
    result.gone.extend(key for key in baseline.counts if key not in seen)
    return result


def read_baseline(path: str | Path) -> Baseline:
    """Read a baseline file. Raise :class:`BaselineError` if it is not one."""
    source = Path(path)
    try:
        data = json.loads(source.read_text(encoding="utf-8-sig"))
    except OSError as exc:
        raise BaselineError(f"cannot read the baseline {source}: {exc.strerror or exc}") from exc
    except (ValueError, RecursionError) as exc:
        raise BaselineError(f"{source} is not a baseline: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("errors"), list):
        raise BaselineError(f"{source} is not a baseline")
    if data.get("format") != _FORMAT:
        raise BaselineError(f"{source} has a baseline format that this version cannot read")
    counts: dict[str, int] = {}
    for item in data["errors"]:
        try:
            counts[str(item["signature"])] = int(item["count"])
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            raise BaselineError(f"{source} has an invalid error entry") from exc
    version = data.get("game_version")
    mods = data.get("mods")
    return Baseline(
        counts=counts,
        created=str(data.get("created", "unknown date")),
        game_version=version if isinstance(version, str) else None,
        mods=tuple(str(mod) for mod in mods) if isinstance(mods, list) else (),
    )


def write_baseline(
    path: str | Path,
    groups: Iterable[ErrorGroup],
    *,
    created: str,
    game_version: str | None = None,
    mods: Iterable[str] = (),
    overwrite: bool = False,
) -> None:
    """Write ``groups`` as a baseline. An existing file is only replaced with ``overwrite``.

    The file is replaced in one step: an interrupted write leaves the earlier one as it was.
    """
    target = Path(path)
    if target.exists() and not overwrite:
        raise BaselineError(f"{target} already exists")
    data = {
        "format": _FORMAT,
        "created": created,
        "game_version": game_version,
        "mods": list(mods),
        "errors": [{"signature": group.signature, "count": group.count} for group in groups],
    }
    try:
        write_json(target, data)
    except OSError as exc:
        raise BaselineError(f"cannot write the baseline {target}: {exc.strerror or exc}") from exc


def write_json(target: Path, data: object) -> None:
    """Write ``data`` in one step: an interrupted write leaves an earlier file as it was."""
    text = json.dumps(data, indent=1, ensure_ascii=False) + "\n"
    temporary: str | None = None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        handle, temporary = tempfile.mkstemp(prefix=target.name, suffix=".tmp", dir=target.parent)
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(temporary, target)
    except BaseException:
        if temporary is not None:
            Path(temporary).unlink(missing_ok=True)
        raise
