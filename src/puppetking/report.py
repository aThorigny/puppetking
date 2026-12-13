"""Markdown report generator for Puppet King pytest runs.

This module is pure Python (no pytest, ``puppetking.game``, or Windows imports)
so it can be tested and used independently.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from puppetking.guardian import Report


@dataclass
class TestRecord:
    """Outcome and artefacts collected for a single test."""

    __test__ = False  # not a test class, even though its name starts with "Test"

    nodeid: str
    outcome: str
    duration: float
    commands: list[str] = field(default_factory=list)
    captures: list[Path] = field(default_factory=list)
    error: str | None = None


@dataclass
class RunInfo:
    """Session-level metadata for a Puppet King test run."""

    puppetking_version: str
    save: str | None
    start_date: str | None
    end_date: str | None
    game_version: str | None = None
    guardian: Report | None = None
    launch_error: str | None = None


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


def _path_variants(path: Path) -> list[str]:
    """Return absolute string forms of ``path`` (native, POSIX, and backslash-escaped)."""
    variants: list[str] = []
    for candidate in (path.resolve(), path):
        if not candidate.is_absolute():
            continue
        raw = str(candidate)
        posix = candidate.as_posix()
        escaped = raw.replace("\\", "\\\\")
        for item in (raw, posix, escaped):
            if item and item not in variants:
                variants.append(item)
    return variants


def _sanitize(text: str, output_dir: Path) -> str:
    """Strip ``output_dir`` and replace ``Path.home()`` with ``~`` in free-form text."""
    cleaned = text
    for prefix in _path_variants(output_dir):
        for sep in ("\\\\", "\\", "/"):
            cleaned = cleaned.replace(prefix + sep, "")
        cleaned = cleaned.replace(prefix, "")
    for home in _path_variants(Path.home()):
        cleaned = cleaned.replace(home, "~")
    return cleaned


def _code_fence(text: str) -> str:
    """Return a backtick fence longer than any run of backticks inside ``text``."""
    fence = "```"
    while fence in text:
        fence += "`"
    return fence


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
    counts = {"passed": 0, "failed": 0, "skipped": 0, "error": 0}
    for test in tests:
        if test.outcome in counts:
            counts[test.outcome] += 1

    lines: list[str] = [
        "# Puppet King report",
        "",
        f"- Puppet King: {run.puppetking_version}",
    ]
    if run.game_version:
        lines.append(f"- Game version: {run.game_version}")
    lines.extend(
        [
            f"- Save: {run.save or 'none'}",
            f"- In-game dates: {_format_dates(run.start_date, run.end_date)}",
            (
                f"- Results: {counts['passed']} passed, {counts['failed']} failed, "
                f"{counts['skipped']} skipped, {counts['error']} error"
            ),
        ]
    )

    if run.launch_error:
        launch_msg = " ".join(_sanitize(run.launch_error, output_dir).splitlines()).strip()
        lines.extend(["", f"Launch error: {launch_msg}"])

    lines.extend(["", "## Guardian", ""])
    guardian = run.guardian
    if guardian is None or (
        not guardian.restored and not guardian.moved and not guardian.anomalies
    ):
        lines.append("Nothing to report.")
    else:
        if guardian.restored:
            restored = ", ".join(f"`{name}`" for name in guardian.restored)
            lines.append(f"- Restored: {restored}")
        if guardian.moved:
            moved = ", ".join(f"`{_relative(path, output_dir)}`" for path in guardian.moved)
            lines.append(f"- Moved saves: {moved}")
        if guardian.anomalies:
            lines.append("- Anomalies:")
            for anomaly in guardian.anomalies:
                lines.append(f"  - {_sanitize(anomaly, output_dir)}")

    lines.extend(["", "## Tests"])
    if not tests:
        lines.extend(["", "No tests recorded."])
    else:
        for test in tests:
            lines.extend(
                [
                    "",
                    f"### {test.nodeid}",
                    "",
                    f"Status: {test.outcome} ({test.duration:.2f} s)",
                ]
            )
            if test.commands:
                lines.extend(["", "#### Commands", ""])
                for cmd in test.commands:
                    lines.append(f"- `{cmd}`")
            if test.captures:
                lines.extend(["", "#### Captures", ""])
                for capture in test.captures:
                    target = Path(capture)
                    rel = _relative(target, output_dir)
                    lines.append(f"- [{target.name}]({rel})")
            if test.error:
                sanitized_error = _sanitize(test.error, output_dir).strip()
                if sanitized_error:
                    fence = _code_fence(sanitized_error)
                    lines.extend(["", "#### Error", "", f"{fence}text", sanitized_error, fence])

    return "\n".join(lines) + "\n"


def write_report(path: Path, run: RunInfo, tests: list[TestRecord]) -> Path:
    """Render and write the Markdown report to ``path`` in UTF-8."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    content = render(run, tests, output_dir=target.parent)
    target.write_text(content, encoding="utf-8")
    return target
