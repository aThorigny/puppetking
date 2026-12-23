"""Command ``compare-runs``: what changed between two pytest runs of the same tests.

Nothing to do with :func:`puppetking.compare`, which repeats an experiment in the game:
this command reads two ``results.json`` files and never launches the game.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass, field
from typing import TextIO

from .run_results import ResultsError, RunResults, TestResult, read_results

Change = tuple[TestResult, TestResult]


@dataclass
class RunChanges:
    """The tests of two runs, sorted by what changed. Each test is in one list only.

    ``not_checked`` holds the tests that ran before and are now skipped, or expected to
    fail. ``not_run`` holds the missing tests of a new run that was stopped.
    """

    newly_failing: list[Change] = field(default_factory=list)
    other_error: list[Change] = field(default_factory=list)
    newly_flaky: list[Change] = field(default_factory=list)
    newly_passing: list[Change] = field(default_factory=list)
    not_checked: list[Change] = field(default_factory=list)
    unchanged: list[Change] = field(default_factory=list)
    missing: list[TestResult] = field(default_factory=list)
    not_run: list[TestResult] = field(default_factory=list)
    new: list[TestResult] = field(default_factory=list)

    @property
    def exit_code(self) -> int:
        return 1 if self.newly_failing or self.missing else 0


def _kind(result: TestResult) -> str:
    if result.failing:
        return "failing"
    if result.flaky:
        return "flaky"
    return "passing" if result.status in ("passed", "xpassed") else "not checked"


def find_changes(old: RunResults, new: RunResults) -> RunChanges:
    """Sort the tests of two runs by what changed."""
    changes = RunChanges()
    lists = {
        "failing": changes.newly_failing,
        "flaky": changes.newly_flaky,
        "passing": changes.newly_passing,
        "not checked": changes.not_checked,
    }
    before = {result.test: result for result in old.tests}
    for result in new.tests:
        earlier = before.pop(result.test, None)
        if earlier is None:
            changes.new.append(result)
        elif _kind(result) != _kind(earlier):
            lists[_kind(result)].append((earlier, result))
        elif result.failing and result.error != earlier.error:
            changes.other_error.append((earlier, result))
        else:
            changes.unchanged.append((earlier, result))
    (changes.not_run if new.stopped else changes.missing).extend(before.values())
    return changes


def _printable(text: str) -> str:
    """One line without control characters: the file may come from someone else."""
    return "".join(char if char.isprintable() else " " for char in text)


def _status(result: TestResult) -> str:
    return "flaky" if result.flaky else result.status


def _run_lines(title: str, run: RunResults) -> list[str]:
    date = f"{run.date:%Y-%m-%d %H:%M}" if run.date else "unknown date"
    return [
        f"{title}: {date}, CK3 {run.game_version or 'unknown version'}, "
        f"Puppet King {run.puppetking_version}"
        + (", STOPPED BEFORE THE END" if run.stopped else ""),
        f"  save: {run.save or 'unknown'}",
        f"  mods: {', '.join(run.mods) or 'none'}",
    ]


def _notices(old: RunResults, new: RunResults) -> list[str]:
    notices: list[str] = []
    if old.save != new.save:
        notices.append("the saves differ: a change can come from the save.")
    if sorted(old.mods) != sorted(new.mods):
        notices.append("the mods differ: a change can come from the mods.")
    elif old.mods != new.mods:
        notices.append("the mods are the same, but in another order.")
    if old.stopped:
        notices.append("the old run was stopped: tests it did not reach are listed as new.")
    if new.stopped:
        notices.append(
            "the new run was stopped: tests it did not reach are not counted as missing."
        )
    if old.date and new.date and old.date.timestamp() > new.date.timestamp():
        notices.append("the first run is more recent than the second one: OLD comes first.")
    return [f"Notice: {notice}" for notice in notices]


def _change_lines(title: str, changes: list[Change], *, errors: bool = False) -> list[str]:
    if not changes:
        return []
    lines = ["", f"{title} ({len(changes)})"]
    for old, new in changes:
        lines.append(f"  {new.test}: {_status(old)} -> {_status(new)}")
        if errors and old.failing and old.error:
            lines.append(f"    before: {old.error}")
        if errors and new.error:
            lines.append(f"    now:    {new.error}")
    return lines


def _test_lines(title: str, results: list[TestResult]) -> list[str]:
    if not results:
        return []
    lines = ["", f"{title} ({len(results)})"]
    for result in results:
        lines.append(f"  {result.test}: {_status(result)}")
        if result.failing and result.error:
            lines.append(f"    {result.error}")
    return lines


def format_changes(old: RunResults, new: RunResults, changes: RunChanges) -> list[str]:
    """Return the lines printed by the command."""
    lines = [*_run_lines("Old run", old), *_run_lines("New run", new), *_notices(old, new)]
    lines += _change_lines("Newly failing", changes.newly_failing, errors=True)
    lines += _change_lines(
        "Still failing, with another error", changes.other_error, errors=True
    )
    lines += _change_lines("Newly flaky", changes.newly_flaky, errors=True)
    lines += _change_lines("Newly passing", changes.newly_passing)
    lines += _change_lines("Now skipped or expected to fail", changes.not_checked)
    lines += _test_lines("Missing: in the old run only", changes.missing)
    lines += _test_lines("Not run: the new run was stopped", changes.not_run)
    lines += _test_lines("New: in the new run only", changes.new)
    totals = [
        f"{len(changes.newly_failing)} newly failing",
        f"{len(changes.other_error)} failing with another error",
        f"{len(changes.newly_flaky)} newly flaky",
        f"{len(changes.newly_passing)} newly passing",
        f"{len(changes.missing)} missing",
        f"{len(changes.new)} new",
        f"{len(changes.unchanged)} unchanged",
    ]
    if changes.not_checked:
        totals.append(f"{len(changes.not_checked)} now skipped or expected to fail")
    if changes.not_run:
        totals.append(f"{len(changes.not_run)} not run")
    still = sum(new.failing for _old, new in changes.unchanged)
    if still:
        totals[6] += f" ({still} still failing)"
    lines += ["", f"Totals: {', '.join(totals)}"]
    return [_printable(line) for line in lines]


def add_command(subparsers: argparse._SubParsersAction) -> None:
    """Add the ``compare-runs`` command to the main parser."""
    parser = subparsers.add_parser(
        "compare-runs",
        help="Show which tests changed between two pytest runs (never launches the game)",
        description=(
            "Show which tests changed between two pytest runs, for example before and after a "
            "game update, from the results.json files they wrote. Exit code: 1 when a test is "
            "newly failing or missing, 2 when a file cannot be read, 0 otherwise."
        ),
    )
    for name, which in (("old", "earlier"), ("new", "later")):
        parser.add_argument(
            name,
            metavar=name.upper(),
            help=f"results file of the {which} run, or its output folder",
        )


def run_command(
    args: argparse.Namespace, out: TextIO | None = None, err: TextIO | None = None
) -> int:
    """Compare two runs; see the exit codes in the help of the command."""
    try:
        old, new = read_results(args.old), read_results(args.new)
    except ResultsError as exc:
        (sys.stderr if err is None else err).write(f"error: {exc}\n")
        return 2
    changes = find_changes(old, new)
    stream = sys.stdout if out is None else out
    for line in format_changes(old, new, changes):
        stream.write(line + "\n")
    return changes.exit_code
