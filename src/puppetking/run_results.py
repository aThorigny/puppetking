"""The results of a pytest run as a small JSON file, to compare it with another run.

``results.json`` holds what :mod:`puppetking.compare_runs` needs and nothing else: no
capture, no duration, no command, and no folder of the computer.

This module is pure Python (no Windows, pytest, or ``puppetking.game`` imports).
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from collections.abc import Iterable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from .report import RunInfo, TestRecord, _sanitize

RESULTS_FILE = "results.json"
FORMAT = 1
STATUSES = ("passed", "failed", "error", "skipped", "xfailed", "xpassed")
_MAX_ERROR_CHARS = 300
_ADDRESS_RE = re.compile(r"\b0x[0-9A-Fa-f]{6,}")


class ResultsError(ValueError):
    """A results file cannot be read."""


@dataclass(frozen=True)
class TestResult:
    """How one test ended. ``status`` is that of its last attempt, one of :data:`STATUSES`.

    ``flaky`` is ``True`` when the last attempt did not fail but an earlier one did;
    ``error`` is then the error of that earlier attempt.
    """

    __test__ = False  # not a test class, even though its name starts with "Test"

    test: str
    status: str
    flaky: bool = False
    error: str | None = None

    @property
    def failing(self) -> bool:
        return self.status in ("failed", "error")


@dataclass(frozen=True)
class RunResults:
    """The results of one run. ``stopped`` means that some tests did not get to run."""

    puppetking_version: str
    game_version: str | None
    date: datetime | None
    save: str | None
    mods: tuple[str, ...]
    stopped: bool
    tests: tuple[TestResult, ...]


def error_line(text: str) -> str | None:
    """First line of an error, with the next one when it only announces it (``...:``)."""
    lines = [line for raw in text.splitlines() if (line := " ".join(raw.split()))]
    if not lines:
        return None
    return " ".join(lines[:2]) if lines[0].endswith(":") else lines[0]


def _clean_error(text: str | None, output_dir: Path) -> str | None:
    if not text:
        return None
    # An object address changes at every run: two equal errors would look different.
    cleaned = _ADDRESS_RE.sub("0x...", _sanitize(text, output_dir))
    if len(cleaned) > _MAX_ERROR_CHARS:
        cleaned = cleaned[: _MAX_ERROR_CHARS - 3] + "..."
    return cleaned


def _test_results(tests: Iterable[TestRecord], output_dir: Path) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    names: set[str] = set()
    for record in tests:
        if not record.finished:
            continue
        base = name = _sanitize(record.nodeid, output_dir)
        number = 1
        while name in names:  # two parameters that differ only by a folder left out
            number += 1
            name = f"{base} ({number})"
        names.add(name)
        flaky = record.outcome == "flaky"
        status = (record.last_outcome or "passed") if flaky else record.outcome
        error = record.error_line
        if error is None and record.earlier_attempts:
            error = record.earlier_attempts[-1].error_line
        results.append(
            {
                "test": name,
                "status": status,
                "flaky": flaky,
                "error": _clean_error(error, output_dir),
            }
        )
    return results


def write_results(
    path: Path, run: RunInfo, tests: Iterable[TestRecord], output_dir: Path
) -> Path | None:
    """Write the results of a run and return where the file of the run before was kept.

    An existing file is never overwritten: it is renamed after the date of its run, once
    the new one is ready.
    """
    target = Path(path)
    data = {
        "format": FORMAT,
        "puppetking_version": run.puppetking_version,
        "game_version": run.game_version,
        "date": run.started_at.isoformat(timespec="seconds") if run.started_at else None,
        "save": re.split(r"[\\/]", run.save)[-1] if run.save else None,
        "mods": [_sanitize(mod, output_dir) for mod in run.mods],
        "stopped": run.stopped,
        "tests": _test_results(tests, output_dir),
    }
    text = json.dumps(data, indent=1, ensure_ascii=False) + "\n"
    target.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix=target.name, suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8", errors="replace", newline="\n") as f:
            f.write(text)
        kept = _keep(target) if os.path.lexists(target) else None
        os.replace(temporary, target)
    except BaseException:
        with suppress(OSError):
            Path(temporary).unlink(missing_ok=True)
        raise
    return kept


def _keep(target: Path) -> Path:
    """Rename ``target`` after the date of its run, or of the file if it cannot be read."""
    try:
        date = read_results(target).date
    except ResultsError:
        date = None
    if date is None:
        date = datetime.fromtimestamp(os.lstat(target).st_mtime)
    stem = f"{target.stem}-{date:%Y%m%d-%H%M%S}"
    kept = target.with_name(f"{stem}{target.suffix}")
    number = 1
    while os.path.lexists(kept):
        number += 1
        kept = target.with_name(f"{stem}-{number}{target.suffix}")
    os.rename(target, kept)
    return kept


def _field(data: Mapping[str, Any], key: str, kind: type, *, optional: bool = False) -> Any:
    value = data.get(key)
    if value is None and optional:
        return None
    if not isinstance(value, kind):
        raise ValueError(f"invalid field {key!r}")
    return value


def _parse(data: Mapping[str, Any]) -> RunResults:
    mods = _field(data, "mods", list)
    if not all(isinstance(mod, str) for mod in mods):
        raise ValueError("invalid field 'mods'")
    date = _field(data, "date", str, optional=True)
    tests: dict[str, TestResult] = {}
    for item in _field(data, "tests", list):
        if not isinstance(item, dict):
            raise ValueError("invalid field 'tests'")
        result = TestResult(
            test=_field(item, "test", str),
            status=_field(item, "status", str),
            flaky=_field(item, "flaky", bool),
            error=_field(item, "error", str, optional=True),
        )
        if result.status not in STATUSES:
            raise ValueError(f"unknown status {result.status!r}")
        if result.test in tests:
            raise ValueError(f"{result.test!r} is there twice")
        tests[result.test] = result
    return RunResults(
        puppetking_version=_field(data, "puppetking_version", str),
        game_version=_field(data, "game_version", str, optional=True),
        date=datetime.fromisoformat(date) if date is not None else None,
        save=_field(data, "save", str, optional=True),
        mods=tuple(mods),
        stopped=_field(data, "stopped", bool),
        tests=tuple(tests.values()),
    )


def read_results(path: str | Path) -> RunResults:
    """Read a results file, or the ``results.json`` of an output folder.

    Raise :class:`ResultsError` when there is none, or when it cannot be read.
    """
    source = Path(path)
    if source.is_dir():
        source = source / RESULTS_FILE
    try:
        data = json.loads(source.read_text(encoding="utf-8-sig"))
    except OSError as exc:
        raise ResultsError(f"cannot read {source}: {exc.strerror or exc}") from exc
    except (ValueError, RecursionError) as exc:
        raise ResultsError(f"{source} is damaged, or not a results file: {exc}") from exc
    if not isinstance(data, dict) or "format" not in data or "tests" not in data:
        raise ResultsError(f"{source} is not a results file")
    if data["format"] != FORMAT:
        raise ResultsError(
            f"{source} has format {data['format']!r}, which Puppet King cannot read here "
            f"(expected {FORMAT}): it may come from a newer version"
        )
    try:
        return _parse(data)
    except ValueError as exc:
        raise ResultsError(f"{source} is damaged: {exc}") from exc
