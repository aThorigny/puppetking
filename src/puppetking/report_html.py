"""HTML report generator for Puppet King pytest runs.

Writes ``report.html``: one page with its style, script, logo and data inside, which
opens by double-click without a server. It uses the same :class:`RunInfo` and
:class:`TestRecord` objects as ``report.md``.

Names, commands, errors and log lines come from tests, mods and the game, so none of
them is trusted. They reach the page as JSON in a data block with ``<``, ``>`` and ``&``
escaped, the script only ever turns them into text nodes, and a Content-Security-Policy
allows nothing but this page's own script and style: no network request is possible.

This module is pure Python (no pytest, ``puppetking.game``, or Windows imports)
so it can be tested and used independently.
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
import re
from collections import Counter
from collections.abc import Callable, Sequence
from importlib import resources
from pathlib import Path
from typing import Any
from urllib.parse import quote

from puppetking.report import (
    RunInfo,
    TestRecord,
    _code_fence,
    _format_retries,
    _format_silences,
    _inline_code,
    _sanitize,
)
from puppetking.trace import TraceCommand, TraceStep

_SCRIPTS = ("texts.js", "common.js", "list.js", "replay.js", "slideshow.js", "main.js")
_ERROR_LINES_MAX = 50
_TEXT_MAX = 4000

_Clean = Callable[[str], str]


def _cleaner(output_dir: Path) -> _Clean:
    """Return the path cleaning of ``report.md``, remembering texts already seen."""
    seen: dict[str, str] = {}

    def clean(text: str) -> str:
        text = str(text)
        if "/" not in text and "\\" not in text:
            return text
        if text not in seen:
            seen[text] = _sanitize(text, output_dir)
        return seen[text]

    return clean


def _shorten(text: str) -> str:
    if len(text) <= _TEXT_MAX:
        return text
    return f"{text[:_TEXT_MAX]}... ({len(text) - _TEXT_MAX} more characters)"


def _text(value: object, clean: _Clean) -> str | None:
    """Cleaned and shortened text, or ``None`` when there is nothing to show."""
    if value is None:
        return None
    return _shorten(clean(str(value)).strip()) or None


def _number(value: float | None) -> float | None:
    if value is None or not math.isfinite(value):
        return None
    return round(float(value), 3)


def _lines(lines: list[str], clean: _Clean) -> dict[str, Any]:
    return {
        "shown": [_shorten(clean(line)) for line in lines[:_ERROR_LINES_MAX]],
        "more": max(0, len(lines) - _ERROR_LINES_MAX),
    }


def _file(path: Path | None, output_dir: Path) -> dict[str, str | None] | None:
    """Name and relative link of a file; no link when it is outside ``output_dir``."""
    if path is None:
        return None
    target = Path(path)
    try:
        inside = target.relative_to(output_dir)
        if ".." in inside.parts:
            raise ValueError("leaves the output folder")
    except ValueError:
        try:
            inside = target.resolve().relative_to(Path(output_dir).resolve())
        except (OSError, ValueError):
            return {"name": target.name, "href": None}
    relative = inside.as_posix()
    return {"name": target.name, "href": quote(relative, safe="/", errors="replace")}


def _image(path: Path | None, output_dir: Path) -> dict[str, str | None] | None:
    """Like :func:`_file`, or ``None`` for a file that the page could not show."""
    file = _file(path, output_dir)
    return file if file is not None and file["href"] else None


def _disk(run: RunInfo) -> list[dict[str, Any]] | None:
    disk = run.disk
    if disk is None:
        return None
    parts = [
        {"key": "saves", "count": disk.test_saves_count, "bytes": disk.test_saves_bytes},
        {
            "key": "failureSaves",
            "count": disk.failure_saves_count,
            "bytes": disk.failure_saves_bytes,
        },
        {"key": "captures", "count": disk.captures_count, "bytes": disk.captures_bytes},
    ]
    return [part for part in parts if part["bytes"]]


def _guardian(run: RunInfo, output_dir: Path, clean: _Clean) -> dict[str, Any]:
    report = run.guardian
    if report is None:
        return {
            "note": _text(run.guardian_unavailable, clean),
            "restored": [],
            "removed": [],
            "moved": [],
            "anomalies": [],
        }
    return {
        "note": None,
        "restored": [clean(name) for name in report.restored],
        "removed": [clean(name) for name in report.removed],
        "moved": [Path(path).name for path in report.moved],
        "anomalies": [_shorten(clean(text)) for text in report.anomalies],
    }


def _run_data(
    run: RunInfo, tests: list[TestRecord], output_dir: Path, clean: _Clean
) -> dict[str, Any]:
    started = run.started_at
    kept = run.kept_open
    return {
        "puppetking_version": run.puppetking_version,
        "series": _text(run.series, clean),
        "started_at": started.isoformat(timespec="seconds") if started is not None else None,
        "save": _text(run.save, clean),
        "start_date": run.start_date,
        "end_date": run.end_date,
        "game_version": _text(run.game_version, clean),
        "seconds": _number(run.total_seconds),
        "estimate": run.estimate,
        "disk": _disk(run),
        "trace_mode": run.trace_mode,
        "trace_note": _text(run.trace_note, clean),
        "isolation": run.isolation,
        "reload_count": run.reload_count,
        "reload_seconds": _number(run.reload_seconds),
        "retries": _format_retries(run.retries, tests) if run.retries else None,
        "kept_open": {
            "test": clean(kept.test),
            "seconds": _number(kept.seconds),
            "ended_by": kept.ended_by,
        }
        if kept is not None
        else None,
        "log_silence": _format_silences(run.silences, output_dir, code=str)
        if run.silences
        else None,
        "launch_error": _text(run.launch_error, clean),
        "guardian": _guardian(run, output_dir, clean),
        "loading_errors": _lines(run.loading_errors, clean),
        "mod_loading_errors": _lines(run.mod_loading_errors, clean),
        "mod_problems": [_shorten(clean(text)) for text in run.mod_problems],
        "shutdown_errors": _lines(run.shutdown_errors, clean),
    }


def _failed_step(test: TestRecord) -> TraceStep | None:
    return next((step for step in test.steps if step.number == test.failed_step), None)


def _searched_commands(test: TestRecord, clean: _Clean) -> list[str]:
    """Commands of the test without the probes sent by Puppet King, each one once."""
    probes = test.command_probes
    sent = [
        clean(command)
        for index, command in enumerate(test.commands)
        if not (index < len(probes) and probes[index])
    ]
    # A command that the game never confirmed is only known by the label of its step.
    sent.extend(step.label for step in test.steps if step.kind in ("run", "response"))
    return list(dict.fromkeys(sent))


def _fenced(text: str) -> list[str]:
    fence = _code_fence(text)
    return [f"{fence}text", text, fence]


def _summary(test: TestRecord, run: RunInfo, clean: _Clean) -> str | None:
    """Markdown summary of a failed test, to paste in an issue; ``None`` for other tests."""
    if test.outcome not in ("failed", "error"):
        return None
    lines = [
        f"{_inline_code(clean(test.nodeid))}: {test.outcome}",
        "",
        f"- Game version: {_text(run.game_version, clean) or 'unknown'}",
    ]
    failed = _failed_step(test)
    if failed is not None:
        where = "Failed at" if test.failed_in_step else "Failed in a check after"
        label = _inline_code(_shorten(failed.label or failed.kind))
        lines.append(f"- {where} step {failed.number} of {len(test.steps)}: {label}")
        date = failed.date_after or failed.date_before
        if date:
            lines.append(f"- In-game date: {date}")
    error = _text(test.error, clean)
    if error:
        lines.extend(["", "Error:", "", *_fenced(error)])
    if test.game_errors:
        errors = _lines(test.game_errors, clean)
        shown = list(errors["shown"])
        if errors["more"]:
            shown.append(f"... and {errors['more']} more line(s)")
        lines.extend(["", "New game errors:", "", *_fenced("\n".join(shown))])
    return "\n".join(lines) + "\n"


def _href(path: Path | None, output_dir: Path) -> str | None:
    file = _file(path, output_dir)
    return file["href"] if file is not None else None


def _command_data(command: TraceCommand) -> dict[str, Any]:
    data: dict[str, Any] = {"text": _shorten(command.text), "status": command.reply_status}
    if command.probe:
        data["probe"] = True
    if command.reply is not None:
        data["reply"] = _shorten(command.reply)
    return data


def _step_data(step: TraceStep, output_dir: Path) -> dict[str, Any]:
    """One step of the replay, without its empty fields: a run can have thousands of steps.

    The texts of a step already have their paths cleaned.
    """
    data = {
        "number": step.number,
        "kind": step.kind,
        "label": _shorten(step.label),
        "seconds": _number(step.duration),
        "usual": _number(step.usual),
        "slow": step.slow,
        "failed": not step.ok,
        "error": _shorten(step.error) if step.error else None,
        "phase": step.phase if step.phase != "body" else None,
        "from": step.date_before,
        "to": step.date_after,
        "path": list(step.steps),
        "commands": [_command_data(command) for command in step.commands],
        "log": [_shorten(line) for line in step.log],
        "log_more": step.log_left_out,
        "game_errors": [_shorten(line) for line in step.game_errors],
        "game_errors_more": step.game_errors_left_out,
        "file": Path(step.saved_file).name if step.saved_file is not None else None,
        "file_bytes": step.saved_bytes,
        "before": _href(step.image_before, output_dir),
        "after": _href(step.image_after, output_dir),
    }
    # A duration of 0 s is still a duration: only a missing one is left out.
    kept = {
        key: value
        for key, value in data.items()
        if value is not None and (key in ("seconds", "usual") or value not in (False, 0, []))
    }
    if step.result is not None:
        kept["result"] = _shorten(step.result)
    return kept


def _replay_steps(test: TestRecord, output_dir: Path) -> list[dict[str, Any]]:
    """Steps of the test, plus a ``failure`` entry when no step caused the failure.

    That entry comes right after the last step started before the failure, so the steps
    sent later by a teardown stay after it.
    """
    entries = [_step_data(step, output_dir) for step in test.steps]
    if test.outcome in ("failed", "error") and not test.failed_in_step:
        index = next(
            (i for i, step in enumerate(test.steps, 1) if step.number == test.failed_step), 0
        )
        entries.insert(index, {"kind": "failure"})
    return entries


def _late_errors(test: TestRecord, clean: _Clean) -> dict[str, Any]:
    """Game errors of the test that belong to none of its steps: they came after the last one."""
    late: list[str] = []
    if not any(step.game_errors_left_out for step in test.steps):
        in_steps = Counter(line for step in test.steps for line in step.game_errors)
        for line in test.game_errors:
            if in_steps[clean(line)]:
                in_steps[clean(line)] -= 1
            else:
                late.append(line)
    return _lines(late, clean)


def _test_data(test: TestRecord, run: RunInfo, output_dir: Path, clean: _Clean) -> dict[str, Any]:
    file, separator, name = test.nodeid.partition("::")
    failed = _failed_step(test)
    slow = any(step.slow for step in test.steps) or any(timing.slow for timing in test.timings)
    return {
        "name": clean(name if separator else test.nodeid),
        "file": clean(file) if separator else "",
        "outcome": test.outcome,
        "seconds": _number(test.duration) or 0.0,
        "slow": slow,
        "uses_game": test.uses_game,
        "fresh_save": test.fresh_save is not None and test.fresh_save.status != "failed",
        "fresh_save_status": test.fresh_save.status if test.fresh_save is not None else None,
        "previous_test": clean(test.previous_test) if test.previous_test else None,
        "skip_reason": _text(test.skip_reason, clean),
        "error": _text(test.error, clean),
        "commands": _searched_commands(test, clean),
        "summary": _summary(test, run, clean),
        "steps": _replay_steps(test, output_dir),
        "late_errors": _late_errors(test, clean),
        "images": test.images,
        "image_start": _href(test.image_start, output_dir),
        "step_count": len(test.steps),
        "failed_step": failed.number if failed is not None else None,
        "failed_in_step": failed is not None and test.failed_in_step,
        "failed_label": _shorten(failed.label or failed.kind) if failed is not None else None,
        "failure_capture": _image(test.failure_capture, output_dir),
        "failure_capture_note": _text(test.failure_capture_note, clean),
        "failure_save": Path(test.failure_save).name if test.failure_save is not None else None,
        "failure_save_note": _text(test.failure_save_note, clean),
        "captures": [_file(path, output_dir) for path in test.captures],
    }


def _attempts_data(
    test: TestRecord, run: RunInfo, output_dir: Path, clean: _Clean
) -> list[dict[str, Any]]:
    """One entry per attempt: ``superseded`` ones are listed, but not counted as tests."""
    attempts = [*test.earlier_attempts, test]
    entries = [_test_data(attempt, run, output_dir, clean) for attempt in attempts]
    if len(entries) > 1:
        for attempt, entry in zip(attempts, entries, strict=True):
            entry["attempt"] = attempt.attempt
            entry["superseded"] = attempt is not test
    return entries


def report_data(run: RunInfo, tests: list[TestRecord], output_dir: Path) -> dict[str, Any]:
    """Return the data shown by the page: plain values, with cleaned paths."""
    clean = _cleaner(Path(output_dir))
    return {
        "run": _run_data(run, tests, Path(output_dir), clean),
        "tests": [
            entry for test in tests for entry in _attempts_data(test, run, Path(output_dir), clean)
        ],
    }


def _embed_json(data: object) -> str:
    """JSON for a ``<script>`` data block: no character of it can end or open a tag."""
    text = json.dumps(data, separators=(",", ":"), allow_nan=False)
    return text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def _page_file(name: str) -> str:
    return (resources.files("puppetking") / "report_page" / name).read_text(encoding="utf-8")


def _source_hash(source: str) -> str:
    digest = hashlib.sha256(source.encode("utf-8")).digest()
    return f"'sha256-{base64.b64encode(digest).decode('ascii')}'"


def render_page(page: str, styles: Sequence[str], scripts: Sequence[str], data: object) -> str:
    """Put its style, script, logo and data inside a page of ``report_page``."""
    style = "".join(_page_file(name) for name in styles)
    script = '"use strict";\n{\n' + "\n".join(_page_file(name) for name in scripts) + "}\n"
    policy = "; ".join(
        (
            "default-src 'none'",
            f"script-src {_source_hash(script)}",
            f"style-src {_source_hash(style)}",
            "img-src 'self' file: data:",
            "base-uri 'none'",
            "form-action 'none'",
        )
    )
    parts = {
        "CSP": policy,
        "STYLE": style,
        "LOGO": _page_file("logo.svg").rstrip(),
        "SCRIPT": script,
        "DATA": _embed_json(data),
    }
    # One pass: a "{{...}}" inside the data is never replaced.
    return re.sub(r"\{\{([A-Z]+)\}\}", lambda match: parts[match[1]], _page_file(page))


def render_html(run: RunInfo, tests: list[TestRecord], output_dir: Path) -> str:
    """Render the HTML report for a Puppet King test run."""
    return render_page("page.html", ("style.css",), _SCRIPTS, report_data(run, tests, output_dir))


def write_html_report(path: Path, run: RunInfo, tests: list[TestRecord]) -> Path:
    """Render and write the HTML report to ``path`` in UTF-8."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    content = render_html(run, tests, output_dir=target.parent)
    # Line endings must stay as they are: the policy holds the hash of the script and style.
    target.write_text(content, encoding="utf-8", newline="\n")
    return target
