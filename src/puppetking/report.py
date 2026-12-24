"""Markdown report generator for Puppet King pytest runs.

This module is pure Python (no pytest, ``puppetking.game``, or Windows imports)
so it can be tested and used independently.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from puppetking.guardian import Report
from puppetking.keep_open import KeptOpen
from puppetking.tiger import TigerCheck, describe
from puppetking.trace import LogPlace, LogSilence, TraceStep


@dataclass
class FreshSave:
    """What the pytest plugin did for a test that asked for a fresh save.

    ``status`` is ``"reloaded"``, ``"failed"`` or ``"not needed"`` (the game had
    just been launched on the starting save). ``duration`` is the time spent in
    ``Game.reload()`` in seconds, ``error`` the reload error, and ``game_errors``
    the lines written to ``error.log`` during the reload.
    """

    status: str
    duration: float | None = None
    error: str | None = None
    game_errors: list[str] = field(default_factory=list)


@dataclass
class StepTiming:
    """Duration of one timed game step inside a test, for the report."""

    kind: str
    label: str
    seconds: float
    slow: bool = False


@dataclass
class TestRecord:
    """Outcome and artefacts collected for a single test.

    ``command_steps`` and ``capture_steps`` align by index with ``commands`` and
    ``captures``: each tuple holds the step names opened inside the test
    (outermost first). An empty tuple means no test-owned step; lists shorter
    than ``commands`` or ``captures`` are accepted and render without a suffix.
    ``command_probes`` also aligns by index with ``commands``: ``True`` marks a
    probe or separator sent automatically by Puppet King, and a shorter list
    treats missing entries as ``False``. ``failure_capture`` is the screen at the
    moment of failure (not repeated in ``captures``); ``failure_capture_note`` says why
    there is none.

    ``steps`` are the actions of the test on the game, including those of its fixtures.
    ``failed_step`` is the number of the last step started before the test failed
    (``None`` if it did not fail, or failed before any step), ``failed_in_step`` whether
    that step caused the failure, and ``failed_phase`` ``"setup"``, ``"body"`` or
    ``"teardown"``. ``uses_game`` is ``True`` when the test had the running game, and
    ``previous_test`` is the test that used it just before. ``skip_reason`` is the
    reason of a skipped or expected failure.

    ``images`` says whether the captures of the steps were ``"kept"``, ``"deleted"``
    (``--ck3-trace=on-failure`` on a test that did not fail) or never taken (``"none"``),
    and ``image_start`` is the screen when the test started.

    With ``--ck3-retries``, a test tried again is one record: its last attempt, numbered
    ``attempt``, with the failed ones before it in ``earlier_attempts``. ``outcome`` is
    then ``"flaky"`` unless the last attempt failed too, and ``last_outcome`` keeps how
    that last attempt ended (``"passed"``, ``"skipped"``, or ``"interrupted"`` by Ctrl+C).

    ``error_line`` is the first line of the error, and ``finished`` is ``False`` for a test
    cut short before its result was known; both are for ``results.json``.
    """

    __test__ = False  # not a test class, even though its name starts with "Test"

    nodeid: str
    outcome: str
    duration: float
    commands: list[str] = field(default_factory=list)
    captures: list[Path] = field(default_factory=list)
    command_steps: list[tuple[str, ...]] = field(default_factory=list)
    capture_steps: list[tuple[str, ...]] = field(default_factory=list)
    error: str | None = None
    failure_save: Path | None = None
    failure_save_note: str | None = None
    game_errors: list[str] = field(default_factory=list)
    command_probes: list[bool] = field(default_factory=list)
    fresh_save: FreshSave | None = None
    timings: list[StepTiming] = field(default_factory=list)
    failure_capture: Path | None = None
    failure_capture_note: str | None = None
    steps: list[TraceStep] = field(default_factory=list)
    failed_step: int | None = None
    failed_in_step: bool = False
    failed_phase: str | None = None
    uses_game: bool = False
    previous_test: str | None = None
    skip_reason: str | None = None
    images: str = "none"
    image_start: Path | None = None
    attempt: int = 1
    earlier_attempts: list[TestRecord] = field(default_factory=list)
    last_outcome: str | None = None
    error_line: str | None = None
    finished: bool = True


@dataclass
class DiskUsage:
    """Files written by one run, in bytes. ``test_saves`` leaves the failure saves out."""

    test_saves_count: int = 0
    test_saves_bytes: int = 0
    failure_saves_count: int = 0
    failure_saves_bytes: int = 0
    captures_count: int = 0
    captures_bytes: int = 0

    @property
    def total_bytes(self) -> int:
        return self.test_saves_bytes + self.failure_saves_bytes + self.captures_bytes


@dataclass
class RunInfo:
    """Session-level metadata for a Puppet King test run.

    ``started_at`` is the local start time with its UTC offset. ``game_version`` is
    the version of the game that ran, ``None`` when it could not be read.
    ``trace_mode`` is the ``--ck3-trace`` option and ``trace_note`` says why captures of
    the steps are missing or stopped. ``retries`` is the ``--ck3-retries`` option;
    ``reload_count`` and ``reload_seconds`` leave out the reloads made for a retry.
    ``kept_open`` is the time the game was left open after a failure, which
    ``total_seconds`` leaves out. ``mods`` are the descriptors of the mods, in order, and
    ``stopped`` is ``True`` when the run ended before all its tests. ``silences`` are the
    times when ``debug.log`` was silent. ``tiger`` is what ck3-tiger said of the mod files
    before the launch, ``None`` when it did not check them.
    """

    puppetking_version: str
    save: str | None
    start_date: str | None
    end_date: str | None
    game_version: str | None = None
    guardian: Report | None = None
    launch_error: str | None = None
    guardian_unavailable: str | None = None
    loading_errors: list[str] = field(default_factory=list)
    mod_loading_errors: list[str] = field(default_factory=list)
    mod_problems: list[str] = field(default_factory=list)
    shutdown_errors: list[str] = field(default_factory=list)
    isolation: str | None = None
    reload_count: int = 0
    reload_seconds: float = 0.0
    total_seconds: float | None = None
    estimate: str | None = None
    started_at: datetime | None = None
    series: str | None = None
    disk: DiskUsage | None = None
    trace_mode: str = "off"
    trace_note: str | None = None
    retries: int = 0
    kept_open: KeptOpen | None = None
    mods: list[str] = field(default_factory=list)
    stopped: bool = False
    silences: list[LogSilence] = field(default_factory=list)
    tiger: TigerCheck | None = None


_GAME_ERRORS_MAX = 50


_BOUNDARY_CHARS = r"""\s'"`)\]},;:<>"""
# A folder can have spaces ("D:\\Jane Doe\\x.txt"), so what comes before a separator is part of
# the path. A file name ends at the first space, unless the whole path is in quotes.
_FILE_EXT = r"\.(?:ck3|csv|exe|gui|html|json|log|md|mod|png|py|toml|txt|yml)\s"
_FOLDER = (
    rf"(?:(?!{_FILE_EXT})[^\\/'\"`()\[\]{{}}<>,;:*?|\r\n]|(?<=\w)'(?=\w)"
    r"|\([^\\/'\"`()<>:*?|\r\n]*\))+"
)
_FILE = r"[^\s'\"`()\[\]{}<>,;:*?|\\/]*"
_QUOTED_ABS_RE = re.compile(
    r"""(?<=(['"]))(?:[A-Za-z]:(?:\\{1,2}|/)|\\{2,4}(?=[^\\?.]))(?:(?!\1)[^:*?<>|\r\n])*(?=\1)"""
)
_DRIVE_ABS_RE = re.compile(
    rf"(?<![A-Za-z0-9_])[A-Za-z]:(?:\\{{1,2}}|/)(?:{_FOLDER}(?:\\{{1,2}}|/))*{_FILE}"
)
_UNC_ABS_RE = re.compile(
    rf"(?<![A-Za-z0-9_\\])\\{{2,4}}[A-Za-z0-9._-]+\\{{1,2}}(?:{_FOLDER}\\{{1,2}})*{_FILE}"
)


def _relative(path: Path, output_dir: Path) -> str:
    """Return ``path`` relative to ``output_dir`` with ``/``, or ``path.name`` if outside."""
    target = Path(path)
    base = Path(output_dir)
    for candidate, root in ((target, base), (target.resolve(), base.resolve())):
        try:
            return candidate.relative_to(root).as_posix()
        except ValueError:
            continue
    return target.name


def _prefix_patterns(path: Path) -> list[str]:
    """Return regex patterns for absolute forms of ``path`` (accepting ``\\`` and ``/``).

    Backslashes can be doubled twice, as in the ``repr`` of a text that holds JSON.
    """
    patterns: list[str] = []
    seen: set[str] = set()
    for candidate in (path.resolve(), path):
        if not candidate.is_absolute():
            continue
        posix = candidate.as_posix().rstrip("/")
        if not posix:
            continue
        key = posix.lower()
        if key in seen:
            continue
        seen.add(key)
        parts = posix.split("/")
        patterns.append(r"(?:\\{1,4}|/)".join(re.escape(part) for part in parts))
    return patterns


def _replace_abs_path(match: re.Match[str]) -> str:
    raw = match.group(0)
    parts = [part for part in re.split(r"[\\/]+", raw) if part]
    if not parts or (len(parts) == 1 and parts[0].endswith(":")):
        return "<abs>"
    return f"<abs>/{parts[-1]}"


def _sanitize(text: str, output_dir: Path) -> str:
    """Strip ``output_dir``, replace ``Path.home()`` with ``~``, and shorten remaining abs paths."""
    cleaned = text
    for prefix in _prefix_patterns(output_dir):
        pattern = re.compile(
            rf"(?<![A-Za-z0-9_]){prefix}(?:(?:\\{{1,2}}|/)+|(?=$|[{_BOUNDARY_CHARS}]))",
            re.IGNORECASE,
        )
        cleaned = pattern.sub("", cleaned)
    for home in _prefix_patterns(Path.home()):
        pattern = re.compile(
            rf"(?<![A-Za-z0-9_]){home}(?=$|[{_BOUNDARY_CHARS}\\/])",
            re.IGNORECASE,
        )
        cleaned = pattern.sub("~", cleaned)
    cleaned = _QUOTED_ABS_RE.sub(_replace_abs_path, cleaned)
    cleaned = _DRIVE_ABS_RE.sub(_replace_abs_path, cleaned)
    cleaned = _UNC_ABS_RE.sub(_replace_abs_path, cleaned)
    return cleaned


def _inline_code(text: str) -> str:
    """Wrap ``text`` in a Markdown inline code span safe against backticks and newlines."""
    single_line = re.sub(r"\r\n|\r|\n", " ", text)
    runs = re.findall(r"`+", single_line)
    fence = "`" * (max((len(run) for run in runs), default=0) + 1)
    if single_line.startswith("`") or single_line.endswith("`"):
        return f"{fence} {single_line} {fence}"
    return f"{fence}{single_line}{fence}"


def _markdown_link(label: str, target: str) -> str:
    """Build a Markdown link with angle-bracketed target so spaces and parens stay valid."""
    safe_label = label.replace("[", r"\[").replace("]", r"\]")
    safe_target = target.replace("<", "%3C").replace(">", "%3E")
    return f"[{safe_label}](<{safe_target}>)"


_MARKDOWN_SPECIAL = re.compile(r"[\\`*_\[\]<>()#!|~]")


def _step_suffix(steps: tuple[str, ...], output_dir: Path) -> str:
    """Return `` (step: a > b)`` for nested steps inside a test, or ``""``."""
    if not steps:
        return ""
    cleaned = [
        _MARKDOWN_SPECIAL.sub(r"\\\g<0>", re.sub(r"\r\n|\r|\n", " ", _sanitize(name, output_dir)))
        for name in steps
    ]
    return f" (step: {' > '.join(cleaned)})"


def _code_fence(text: str) -> str:
    """Return a backtick fence longer than any run of backticks inside ``text``."""
    fence = "```"
    while fence in text:
        fence += "`"
    return fence


def _render_game_errors_block(error_lines: list[str], output_dir: Path) -> list[str]:
    shown = [_sanitize(line, output_dir) for line in error_lines[:_GAME_ERRORS_MAX]]
    body = "\n".join(shown)
    fence = _code_fence(body)
    block = [f"{fence}text", body, fence]
    extra = len(error_lines) - _GAME_ERRORS_MAX
    if extra > 0:
        block.extend(["", f"... and {extra} more line(s)"])
    return block


def format_duration(seconds: float) -> str:
    """Format a duration for the report: ``7.5 s``, ``38 s`` or ``7 min 40 s``."""
    if seconds < 10:
        return f"{seconds:.1f} s"
    total = round(seconds)
    if total < 60:
        return f"{total} s"
    minutes, rest = divmod(total, 60)
    return f"{minutes} min {rest} s"


def format_size(size: int) -> str:
    """Format a file size in decimal units: ``0.4 MB``, ``167 MB`` or ``1.3 GB``."""
    if size < 100_000:
        return f"{size / 1000:.0f} kB" if size >= 1000 else f"{size} bytes"
    if size < 9_950_000:
        return f"{size / 1e6:.1f} MB"
    if size < 999_500_000:
        return f"{size / 1e6:.0f} MB"
    return f"{size / 1e9:.1f} GB"


def _format_started(started_at: datetime) -> str:
    text = started_at.strftime("%Y-%m-%d %H:%M:%S")
    offset = started_at.strftime("%z")
    return f"{text} {offset[:3]}:{offset[3:5]}" if offset else text


def _format_disk(disk: DiskUsage) -> str:
    parts: list[str] = []
    if disk.test_saves_count:
        noun = "save" if disk.test_saves_count == 1 else "saves"
        parts.append(
            f"{disk.test_saves_count} {noun} made by tests {format_size(disk.test_saves_bytes)}"
        )
    if disk.failure_saves_count:
        noun = "failure save" if disk.failure_saves_count == 1 else "failure saves"
        parts.append(f"{disk.failure_saves_count} {noun} {format_size(disk.failure_saves_bytes)}")
    if disk.captures_count:
        parts.append(f"captures {format_size(disk.captures_bytes)}")
    if not parts:
        return "no save or capture written"
    return f"{format_size(disk.total_bytes)}: {', '.join(parts)}"


def _fresh_save_lines(
    fresh: FreshSave, output_dir: Path, heading: str = "####"
) -> list[str]:
    if fresh.status == "not needed":
        return ["", "Fresh save: not needed, the game had just loaded the starting save"]
    took = f" in {format_duration(fresh.duration)}" if fresh.duration is not None else ""
    if fresh.status == "reloaded":
        lines = ["", f"Fresh save: reloaded{took}"]
    else:
        after = f" after {format_duration(fresh.duration)}" if fresh.duration is not None else ""
        error = " ".join(_sanitize(fresh.error or "", output_dir).splitlines()).strip()
        lines = ["", f"Fresh save: reload failed{after}" + (f": {error}" if error else "")]
    if fresh.game_errors:
        lines.extend(
            [
                "",
                f"{heading} Game errors during reload",
                "",
                *_render_game_errors_block(fresh.game_errors, output_dir),
            ]
        )
    return lines


def _format_silences(
    silences: list[LogSilence], output_dir: Path, code: Callable[[str], str] = _inline_code
) -> str:
    """One line on when ``debug.log`` was silent, without the name of the file."""

    def place(at: LogPlace) -> str:
        label = code(_sanitize(at.label, output_dir))
        if at.test is None:
            return label
        return f"step {at.step} of {code(_sanitize(at.test, output_dir))} ({label})"

    parts = []
    for silence in silences:
        if silence.end is None:
            parts.append(f"from {place(silence.start)} to the end")
        elif silence.end == silence.start:
            parts.append(f"during {place(silence.start)}")
        else:
            parts.append(f"from {place(silence.start)} to {place(silence.end)}")
    return (
        f"silent {', then '.join(parts)}. Console replies and log lines are missing there; "
        "game errors are still complete."
    )


def _format_retries(retries: int, tests: list[TestRecord]) -> str:
    again = [test for test in tests if test.earlier_attempts]
    text = f"up to {retries} per test"
    if not again:
        return f"{text} (none needed)"
    noun = "test" if len(again) == 1 else "tests"
    flaky = sum(test.outcome == "flaky" for test in again)
    reloads = [
        attempt.fresh_save.duration or 0.0
        for test in again
        for attempt in (*test.earlier_attempts[1:], test)
        if attempt.fresh_save is not None
    ]
    return (
        f"{text} ({len(again)} {noun} tried again, {flaky} flaky, "
        f"{format_duration(sum(reloads))} of reloads)"
    )


def _test_lines(test: TestRecord, output_dir: Path) -> list[str]:
    """Section of one test, with a part for each attempt when it was tried again."""
    title = ["", f"### {_inline_code(_sanitize(test.nodeid, output_dir))}", ""]
    if not test.earlier_attempts:
        return [
            *title,
            f"Status: {test.outcome} ({test.duration:.2f} s)",
            *_detail_lines(test, output_dir),
        ]
    attempts = [*test.earlier_attempts, test]
    last = test.last_outcome or test.outcome
    if test.outcome == "flaky":
        failed = len(test.earlier_attempts)
        noun = "attempt" if failed == 1 else "attempts"
        status = f"Status: flaky ({last} on attempt {test.attempt}, after {failed} failed {noun})"
    else:
        status = f"Status: {test.outcome} ({len(attempts)} attempts)"
    lines = [*title, status]
    for attempt in attempts:
        outcome = last if attempt is test else attempt.outcome
        lines.extend(
            ["", f"#### Attempt {attempt.attempt}: {outcome} ({attempt.duration:.2f} s)"]
        )
        lines.extend(_detail_lines(attempt, output_dir, "#####"))
    return lines


def _detail_lines(test: TestRecord, output_dir: Path, heading: str = "####") -> list[str]:
    lines: list[str] = []
    if test.fresh_save is not None:
        lines.extend(_fresh_save_lines(test.fresh_save, output_dir, heading))
    if test.failure_capture is not None:
        target = Path(test.failure_capture)
        rel = _relative(target, output_dir)
        lines.extend(["", f"Failure capture: {_markdown_link(target.name, rel)}"])
    elif test.failure_capture_note:
        note = " ".join(
            _sanitize(test.failure_capture_note, output_dir).splitlines()
        ).strip()
        if note:
            lines.extend(["", f"No failure capture: {note}"])
    if test.failure_save is not None:
        target = Path(test.failure_save)
        rel = _relative(target, output_dir)
        lines.extend(["", f"Failure save: {_markdown_link(target.name, rel)}"])
    elif test.failure_save_note:
        note = " ".join(_sanitize(test.failure_save_note, output_dir).splitlines()).strip()
        if note:
            lines.extend(["", f"No failure save: {note}"])
    if test.timings:
        lines.extend(["", f"{heading} Step timings", ""])
        for timing in test.timings:
            label = " ".join(_sanitize(timing.label, output_dir).splitlines()).strip()
            slow = " **slow**" if timing.slow else ""
            lines.append(
                f"- {_inline_code(label or timing.kind)} ({timing.kind}): "
                f"{format_duration(timing.seconds)}{slow}"
            )
    if test.commands:
        lines.extend(["", f"{heading} Commands", ""])
        for i, cmd in enumerate(test.commands):
            is_probe = i < len(test.command_probes) and bool(test.command_probes[i])
            probe_mark = " (probe)" if is_probe else ""
            steps = test.command_steps[i] if i < len(test.command_steps) else ()
            suffix = _step_suffix(steps, output_dir)
            lines.append(f"- {_inline_code(_sanitize(cmd, output_dir))}{probe_mark}{suffix}")
    if test.captures:
        lines.extend(["", f"{heading} Captures", ""])
        for i, capture in enumerate(test.captures):
            target = Path(capture)
            rel = _relative(target, output_dir)
            steps = test.capture_steps[i] if i < len(test.capture_steps) else ()
            suffix = _step_suffix(steps, output_dir)
            lines.append(f"- {_markdown_link(target.name, rel)}{suffix}")
    if test.game_errors:
        lines.extend(
            [
                "",
                f"{heading} Game errors",
                "",
                *_render_game_errors_block(test.game_errors, output_dir),
            ]
        )
    if test.error:
        sanitized_error = _sanitize(test.error, output_dir).strip()
        if sanitized_error:
            fence = _code_fence(sanitized_error)
            lines.extend(["", f"{heading} Error", "", f"{fence}text", sanitized_error, fence])
    return lines


def _format_dates(start_date: str | None, end_date: str | None) -> str:
    if start_date and end_date:
        return f"{start_date} -> {end_date}"
    if start_date:
        return f"{start_date} -> unknown"
    if end_date:
        return f"unknown -> {end_date}"
    return "unknown"


def render(run: RunInfo, tests: list[TestRecord], output_dir: Path) -> str:
    """Render a Markdown report for a Puppet King test run."""
    counts = {
        "passed": 0,
        "failed": 0,
        "skipped": 0,
        "error": 0,
        "xfailed": 0,
        "xpassed": 0,
        "flaky": 0,
    }
    for test in tests:
        if test.outcome in counts:
            counts[test.outcome] += 1

    result_parts = [
        f"{counts['passed']} passed",
        f"{counts['failed']} failed",
        f"{counts['skipped']} skipped",
        f"{counts['error']} error",
    ]
    if counts["xfailed"]:
        result_parts.append(f"{counts['xfailed']} xfailed")
    if counts["xpassed"]:
        result_parts.append(f"{counts['xpassed']} xpassed")
    if counts["flaky"]:
        result_parts.append(f"{counts['flaky']} flaky")

    lines: list[str] = [
        "# Puppet King report",
        "",
        f"- Puppet King: {run.puppetking_version}",
    ]
    if run.started_at is not None:
        lines.append(f"- Date: {_format_started(run.started_at)}")
    if run.series:
        lines.append(f"- Series: {run.series}")
    lines.append(f"- Game version: {run.game_version or 'unknown'}")
    lines.extend(
        [
            f"- Save: {run.save or 'none'}",
            f"- In-game dates: {_format_dates(run.start_date, run.end_date)}",
            f"- Results: {', '.join(result_parts)}",
        ]
    )
    if run.total_seconds is not None:
        lines.append(
            f"- Duration: {format_duration(run.total_seconds)}, {run.estimate or 'no estimate'}"
        )
    if run.kept_open is not None:
        kept = run.kept_open
        kept_test = _inline_code(_sanitize(kept.test, output_dir))
        lines.append(
            f"- Left open: {format_duration(kept.seconds)} after {kept_test} "
            f"failed, until {kept.ended_by}; the run stopped there"
        )
    if run.isolation is not None:
        isolation = f"- Isolation: {run.isolation}"
        if run.reload_count:
            noun = "test" if run.reload_count == 1 else "tests"
            isolation += (
                f" ({run.reload_count} {noun} reloaded, {format_duration(run.reload_seconds)})"
            )
        lines.append(isolation)
    if run.retries:
        lines.append(f"- Retries: {_format_retries(run.retries, tests)}")
    if run.trace_mode != "off":
        note = " ".join(_sanitize(run.trace_note or "", output_dir).split())
        lines.append(f"- Step captures: {run.trace_mode}" + (f" ({note})" if note else ""))
    if run.disk is not None:
        lines.append(f"- Disk space: {_format_disk(run.disk)}")
    if run.silences:
        lines.append(f"- debug.log: {_format_silences(run.silences, output_dir)}")

    if run.launch_error:
        launch_msg = " ".join(_sanitize(run.launch_error, output_dir).splitlines()).strip()
        lines.extend(["", f"Launch error: {launch_msg}"])

    lines.extend(["", "## Guardian", ""])
    guardian = run.guardian
    if guardian is None and run.guardian_unavailable:
        reason = " ".join(_sanitize(run.guardian_unavailable, output_dir).splitlines()).strip()
        lines.append(reason)
    elif guardian is None or (
        not guardian.restored
        and not guardian.removed
        and not guardian.moved
        and not guardian.anomalies
    ):
        lines.append("Nothing to report.")
    else:
        if guardian.restored:
            restored = ", ".join(_inline_code(name) for name in guardian.restored)
            lines.append(f"- Restored: {restored}")
        if guardian.removed:
            removed = ", ".join(_inline_code(name) for name in guardian.removed)
            lines.append(f"- Removed: {removed}")
        if guardian.moved:
            moved = ", ".join(_inline_code(_relative(path, output_dir)) for path in guardian.moved)
            lines.append(f"- Moved saves: {moved}")
        if guardian.anomalies:
            lines.append("- Anomalies:")
            for anomaly in guardian.anomalies:
                lines.append(f"  - {_sanitize(anomaly, output_dir)}")

    if run.tiger is not None and run.tiger.installed:
        # In a code block: its text comes from the files of a mod.
        body = "\n".join(_sanitize(line, output_dir) for line in describe(run.tiger))
        fence = _code_fence(body)
        lines.extend(
            ["", "## Mod files checked by ck3-tiger", "", f"{fence}text", body, fence]
        )

    if run.loading_errors:
        lines.extend(
            [
                "",
                "## Game errors during loading",
                "",
                f"{len(run.loading_errors)} new line(s) in error.log while the save was loading.",
                "",
                *_render_game_errors_block(run.loading_errors, output_dir),
            ]
        )

    if run.mod_loading_errors or run.mod_problems:
        lines.extend(["", "## Mod errors during loading"])
        if run.mod_loading_errors:
            lines.extend(
                [
                    "",
                    (
                        f"{len(run.mod_loading_errors)} line(s) from the mod's own files "
                        "while the save was loading."
                    ),
                    "",
                    *_render_game_errors_block(run.mod_loading_errors, output_dir),
                ]
            )
        if run.mod_problems:
            lines.append("")
            for problem in run.mod_problems:
                cleaned = " ".join(_sanitize(problem, output_dir).splitlines()).strip()
                lines.append(f"- Could not check: {cleaned}")

    if run.shutdown_errors:
        lines.extend(
            [
                "",
                "## Game errors during shutdown",
                "",
                f"{len(run.shutdown_errors)} new line(s) in error.log while the game was closing.",
                "",
                *_render_game_errors_block(run.shutdown_errors, output_dir),
            ]
        )

    lines.extend(["", "## Tests"])
    if not tests:
        lines.extend(["", "No tests recorded."])
    else:
        for test in tests:
            lines.extend(_test_lines(test, output_dir))

    return "\n".join(lines) + "\n"


def write_report(path: Path, run: RunInfo, tests: list[TestRecord]) -> Path:
    """Render and write the Markdown report to ``path`` in UTF-8."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    content = render(run, tests, output_dir=target.parent)
    # "replace": half of a UTF-16 pair in an error must not cost the whole report.
    target.write_text(content, encoding="utf-8", errors="replace")
    return target
