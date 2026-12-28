"""Repeat a scenario from the same save and compare several cases ("arms").

``compare`` reloads the starting save before every run, prepares one arm, advances
the game, and records the values returned by ``measure``. ``compare_launches`` does
the same with one launch of the game per run, for arms that need different mods or
options. Runs are written to a JSON Lines file as they finish, so a long
experiment that stops can continue.

Four rules keep the result honest:

- the arms take turns (A, B, B, A, ...), so a change over the night (a slower
  computer, a longer save list) does not fall on one arm only;
- a failed run is kept, counted, and shown; it is never silently replaced (a run that
  could not start because the person was using the mouse is not a failure: it waits);
- the in-game date is checked before every measure;
- runs that are copies of each other do not count as separate measurements.

After a reload, CK3 draws the same random events again with the AI off, and only
sometimes with the AI on (measured on CK3 1.21.1.1 ``[T]``, see
docs/measured-facts.md). ``Experiment.replayed`` checks it for each experiment by
comparing runs made in the same conditions.
"""

from __future__ import annotations

import csv
import json
import math
import os
import statistics
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from numbers import Real
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import dates, game_queue, timing
from .estimate import format_duration
from .experiment_stats import (
    CLEAR,
    NOT_VISIBLE,
    Difference,
    Summary,
    compare_groups,
    summarise,
)
from .status import print_line

if TYPE_CHECKING:
    from .game import Game

Prepare = Callable[["Game"], object]
Measure = Callable[["Game"], Mapping[str, object]]
Launch = Callable[[Path], "Game"]

FORMAT_VERSION = 1

REPLAYED = "identical runs, no conclusion"
"""Verdict when repeated runs are copies of each other."""

COPIES = "some runs are copies, no conclusion"
"""Verdict when some runs, not all, repeat the exact values of another run."""

UNCHECKED = "replay not checked, no conclusion"
"""Verdict with ``vary_start`` when the run that checks for replays is missing."""

STOP_AFTER = 3
"""Failed runs in a row after which the experiment stops."""

RELOAD_SECONDS = (36, 72)
"""Measured range of one ``Game.reload()`` (docs/measured-facts.md, CK3 1.21.1.1)."""

MOUSE_REST = 10
"""Seconds without any mouse movement before a refused run is tried again.

Longer than the 2 s that a loan asks for: a run needs several loans in a row.
"""

_BACKUP_FILE = "_guardian_backup/snapshot.json"
_PROBED_ADVANCE_DAYS = 10  # Game.advance() checks the date by itself above this
_ERROR_LIMIT = 300


@dataclass(frozen=True)
class Run:
    """One run of one arm. ``error`` is ``None`` when the run succeeded.

    ``start_day`` is the number of days between the starting save and the
    preparation of the arm. ``check`` marks the extra run that repeats the first
    one to see whether the game replays the same chance; its values are not part
    of the results. ``mods`` is a short hash of the mod list, for ``compare_launches``.
    """

    round: int
    arm: str
    values: Mapping[str, float | None]
    error: str | None
    date: str | None
    seconds: float
    at: str
    start_day: int = 0
    check: bool = False
    mods: str | None = None

    @property
    def ok(self) -> bool:
        """True when the values were measured."""
        return self.error is None

    def to_dict(self) -> dict[str, Any]:
        """Return the JSON object written to the file."""
        return {
            "type": "run",
            "round": self.round,
            "arm": self.arm,
            "ok": self.ok,
            "values": dict(self.values),
            "error": self.error,
            "date": self.date,
            "seconds": round(self.seconds, 1),
            "at": self.at,
            "start_day": self.start_day,
            "check": self.check,
            "mods": self.mods,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Run:
        """Read a JSON object written by :meth:`to_dict`."""
        return cls(
            round=int(data["round"]),
            arm=str(data["arm"]),
            values=dict(data["values"]),
            error=data["error"],
            date=data["date"],
            seconds=float(data["seconds"]),
            at=str(data["at"]),
            start_day=int(data["start_day"]),
            check=bool(data["check"]),
            mods=data["mods"],
        )


@dataclass(frozen=True)
class Comparison:
    """Difference between one arm and the baseline (the first arm) for one measure."""

    measure: str
    arm: str
    baseline: str
    difference: Difference

    @property
    def verdict(self) -> str:
        """Conclusion in plain words."""
        return self.difference.verdict


@dataclass
class Experiment:
    """Runs of an experiment, in the order they were made, and their analysis."""

    setup: dict[str, Any]
    runs: list[Run] = field(default_factory=list)
    path: Path | None = None
    planned: int | None = None
    stopped: str | None = None

    @property
    def arms(self) -> tuple[str, ...]:
        """Arm names; the first one is the baseline."""
        return tuple(self.setup["arms"])

    @property
    def measures(self) -> tuple[str, ...]:
        """Names of the measured values, in the order they first appeared."""
        return tuple(dict.fromkeys(name for run in self.runs for name in run.values))

    @property
    def failed(self) -> tuple[Run, ...]:
        """Runs that ended with an error."""
        return tuple(run for run in self.runs if not run.ok)

    @property
    def replayed(self) -> bool | None:
        """Whether runs made in the same conditions always gave the same values.

        ``True`` means that the game replays the same chance after a reload, or
        that the values do not depend on chance: the runs alone cannot tell.
        Either way, repeating adds no information. ``None`` when no two
        successful runs were made in the same conditions.
        """
        groups: dict[tuple[str, int], list[Mapping[str, float | None]]] = {}
        for run in self.runs:
            if run.ok:
                groups.setdefault((run.arm, run.start_day), []).append(run.values)
        repeated = [group for group in groups.values() if len(group) > 1]
        if not repeated:
            return None
        return all(values == group[0] for group in repeated for values in group)

    @property
    def copies(self) -> tuple[str, ...]:
        """Arms in which a run repeats exactly the values of another run.

        Only runs made in the same conditions are compared, and only results with at
        least one number that is not whole: chance gives the same 0 or 3 again, but
        practically never the same 212.437. Such a repeat means that some runs are
        copies, even when the others differ, so the intervals would be too narrow.
        """
        found: dict[str, None] = {}
        seen: set[tuple[str, int, tuple[tuple[str, float | None], ...]]] = set()
        for run in self.runs:
            if not run.ok or not any(_fractional(v) for v in run.values.values()):
                continue
            key = (run.arm, run.start_day, tuple(sorted(run.values.items())))
            if key in seen:
                found[run.arm] = None
            seen.add(key)
        return tuple(found)

    def values(self, arm: str, measure: str) -> list[float]:
        """Values of one measure for one arm, without failed runs and missing values."""
        found = (run.values.get(measure) for run in self._good(arm))
        return [value for value in found if value is not None]

    def missing(self, arm: str, measure: str) -> int:
        """Number of successful runs of ``arm`` that gave no value for ``measure``."""
        return sum(1 for run in self._good(arm) if run.values.get(measure) is None)

    def summary(self, arm: str, measure: str) -> Summary:
        """Count, mean, median, minimum and maximum of one measure for one arm."""
        return summarise(self.values(arm, measure))

    def comparisons(self) -> list[Comparison]:
        """Every other arm against the first one, for every measure."""
        baseline, *others = self.arms
        return [
            Comparison(measure, arm, baseline, self._compare(baseline, arm, measure))
            for measure in self.measures
            for arm in others
        ]

    def _compare(self, baseline: str, arm: str, measure: str) -> Difference:
        difference = compare_groups(self.values(baseline, measure), self.values(arm, measure))
        if difference.value is None:
            return difference
        if self.replayed:
            return Difference(difference.value, None, None, REPLAYED)
        if self.copies:
            return Difference(difference.value, None, None, COPIES)
        if self.setup["vary_start"] and self.replayed is None:
            return Difference(difference.value, None, None, UNCHECKED)
        return difference

    def by_start_day(self, arm: str, measure: str) -> dict[int, float]:
        """Difference with the baseline for each start day measured in both arms."""

        def means(name: str) -> dict[int, float]:
            days: dict[int, list[float]] = {}
            for run in self._good(name):
                value = run.values.get(measure)
                if value is not None:
                    days.setdefault(run.start_day, []).append(value)
            return {day: statistics.fmean(values) for day, values in days.items()}

        baseline, other = means(self.arms[0]), means(arm)
        return {day: other[day] - baseline[day] for day in sorted(baseline.keys() & other.keys())}

    def _good(self, arm: str) -> list[Run]:
        if arm not in self.arms:
            raise ValueError(f"unknown arm {arm!r}: expected one of {', '.join(self.arms)}")
        return [run for run in self.runs if run.arm == arm and run.ok and not run.check]

    def notes(self) -> list[str]:
        """What a reader must know before trusting the tables."""
        out = self._replay_notes()
        if self.failed:
            out.append(
                "Failed runs are left out of the values. If one arm fails more often than "
                "another, the comparison may be biased."
            )
        for measure in self.measures:
            gaps = [f"{n} in `{arm}`" for arm in self.arms if (n := self.missing(arm, measure))]
            if gaps:
                out.append(
                    f"`{measure}` had no value in some runs ({', '.join(gaps)}): "
                    "the other runs may not represent them."
                )
        compared = self.comparisons()
        if any(c.verdict == NOT_VISIBLE for c in compared):
            out.append(
                '"No visible difference" does not mean "no difference": '
                "the interval shows how large a difference could have been missed."
            )
        out += [note for item in compared if (note := self._spread_note(item))]
        if compared:
            out.append("The result holds for this starting save, these dates, and this setup only.")
        if len(compared) > 1:
            anyone = round(100 * (1 - 0.95 ** len(compared)))
            out.append(
                f"{len(compared)} comparisons were made. Without any real difference, each one "
                f"still has about 5 chances in 100 of looking clear, so about {anyone} in 100 "
                "that at least one does."
            )
        return out

    def _spread_note(self, item: Comparison) -> str | None:
        """Warn when a clear difference comes from arms spread very differently."""
        if item.verdict != CLEAR:
            return None
        spreads = [self.values(arm, item.measure) for arm in (item.baseline, item.arm)]
        if any(len(values) < 2 for values in spreads):
            return None
        low, high = sorted(statistics.stdev(values) for values in spreads)
        if high == 0 or high < 3 * low:
            return None
        return (
            f"`{item.measure}`: `{item.arm}` and `{item.baseline}` are spread very differently. "
            'A "clear difference" then appears by chance more often than 5 times in 100: '
            "up to about 12 with 5 runs per arm, and more when one arm has fewer runs."
        )

    def _replay_notes(self) -> list[str]:
        if self.replayed:
            cause = (
                "The AI was off, and in that case the game replays the same chance after a "
                "reload or a new launch (measured on CK3 1.21.1.1). "
                if self.setup.get("ai") is False
                else "Either the game replays the same chance after a reload, or these values do "
                "not depend on chance. "
            )
            out = [
                f"Runs made in the same conditions gave exactly the same values. {cause}"
                "Repeating adds nothing here: the runs count as one measurement per arm, and "
                "nothing says how much of a difference is due to chance."
            ]
            if not self.setup["vary_start"]:
                if self.setup.get("ai") is not False:
                    out.append(
                        "To tell the two cases apart, also measure a value that usually changes, "
                        "such as the gold of several characters."
                    )
                out.append("To go further, compare the arms from several starting saves.")
                return out
            out.append(
                "Starting later does not make the runs independent: an arm that changes nothing "
                "follows the same history, read a few days later."
            )
            for item in self.comparisons():
                found = self.by_start_day(item.arm, item.measure).values()
                if len(found) > 1:
                    out.append(
                        f"`{item.measure}`, `{item.arm}`: the difference goes from "
                        f"{_number(min(found), signed=True)} to {_number(max(found), signed=True)} "
                        f"over {len(found)} start days."
                    )
            return out
        out = []
        if self.setup["vary_start"] and self.replayed is None:
            out.append(
                "Whether the game replays the same chance after a reload could not be checked, "
                "so no conclusion is given: if it does, the runs are not independent and an "
                "interval would be too narrow. Start a new file to try again."
            )
        for arm in self.copies:
            out.append(
                f"`{arm}`: some runs gave exactly the same values as another run made in the "
                "same conditions, with numbers that chance practically never repeats. These "
                "runs are probably copies, so no conclusion is given. Run the replay test of "
                "docs/experiments.md before trusting experiments from this save."
            )
        for arm in self.arms:
            results = [tuple(sorted(run.values.items())) for run in self._good(arm)]
            different = len(set(results))
            if len(results) > 2 and different * 2 <= len(results):
                out.append(
                    f"`{arm}`: only {different} different "
                    f"result{'s' if different > 1 else ''} in {len(results)} runs. If some runs "
                    "are copies, the intervals are too narrow. Also measure a value that usually "
                    "changes to find out."
                )
        return out

    def to_csv(self, path: str | Path) -> Path:
        """Write one line per run, failed runs included (UTF-8 with BOM, for Excel)."""
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        columns = [name for name in Run.__dataclass_fields__ if name != "values"]
        with target.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream, lineterminator="\n")
            writer.writerow([*columns, *self.measures])
            for run in self.runs:
                cells = [getattr(run, name) for name in columns]
                cells += [run.values.get(name) for name in self.measures]
                writer.writerow(["" if cell is None else cell for cell in cells])
        return target

    def to_markdown(self) -> str:
        """Return the tables and the notes as Markdown."""
        planned = f" of {self.planned}" if self.planned is not None else ""
        lines = [
            f"# Experiment: {', '.join(self.arms)}",
            "",
            f"{len(self.runs)}{planned} runs, {len(self.failed)} failed. {self._setup_line()}",
        ]
        if self.stopped:
            lines += ["", f"**Stopped early: {self.stopped}**"]
        lines += ["", "## Values", ""]
        rows = []
        for measure in self.measures:
            for arm in self.arms:
                s = self.summary(arm, measure)
                numbers = [_number(v) for v in (s.mean, s.median, s.minimum, s.maximum)]
                rows.append([measure, arm, str(s.count), *numbers])
        lines += _table(["Measure", "Arm", "Runs", "Mean", "Median", "Min", "Max"], rows)
        compared = self.comparisons()
        if compared:
            lines += ["", f"## Differences from {self.arms[0]}", ""]
            lines += _table(
                ["Measure", "Arm", "Difference", "95 % interval", "Result"],
                [_comparison_row(c) for c in compared],
            )
        if self.failed:
            lines += ["", "## Failed runs", ""]
            lines += [f"- {run.arm}, round {run.round + 1}: {run.error}" for run in self.failed]
        notes = self.notes()
        if notes:
            lines += ["", "## Notes", "", *(f"- {note}" for note in notes)]
        return "\n".join(lines) + "\n"

    def _setup_line(self) -> str:
        days = self.setup["days"]
        if self.setup["save"] is None:
            return f"One launch per run, measured {days} days after the start."
        line = (
            f"Save {self.setup['save']} ({self.setup['date']}), "
            f"measured {days} days after preparing each arm."
        )
        step = self.setup["vary_start"]
        if step:
            line += f" Each round starts {step} day{'s' if step > 1 else ''} later than the last."
        if any(run.check for run in self.runs):
            line += " One extra run checks whether the game replays the same chance."
        return line

    def __str__(self) -> str:
        return self.to_markdown()


def _comparison_row(item: Comparison) -> list[str]:
    diff = item.difference
    interval = "-"
    if diff.low is not None and diff.high is not None:
        interval = f"{_number(diff.low, signed=True)} to {_number(diff.high, signed=True)}"
    return [item.measure, item.arm, _number(diff.value, signed=True), interval, item.verdict]


def _number(value: float | None, *, signed: bool = False) -> str:
    if value is None:
        return "-"
    sign = "+" if signed and value != 0 else ""
    if abs(value) >= 100:
        return f"{value:{sign}.1f}".removesuffix(".0")
    return f"{value:{sign}.4g}"


def _table(header: Sequence[str], rows: Iterable[Sequence[str]]) -> list[str]:
    def line(cells: Sequence[str]) -> str:
        return "| " + " | ".join(cell.replace("|", "\\|") for cell in cells) + " |"

    return [line(header), "|" + "---|" * len(header), *(line(row) for row in rows)]


# --- running -----------------------------------------------------------------
def compare(
    game: Game,
    arms: Mapping[str, Prepare | None],
    measure: Measure,
    *,
    days: int,
    repeat: int = 10,
    vary_start: int = 0,
    path: str | Path | None = None,
    mouse_wait: float = 30 * 60,
    printer: Callable[[str], None] = print_line,
) -> Experiment:
    """Run every arm ``repeat`` times from the starting save and compare them.

    Each run reloads the starting save, calls the function of the arm (``None``
    does nothing), advances ``days`` days, checks the date, and calls
    ``measure``, which returns a dict of numbers (``None`` for a missing value;
    ``True`` and ``False`` count as 1 and 0). The first arm is the baseline. With
    a single arm, the values are only described.

    With ``vary_start=N``, the arms of each new round are prepared ``N`` days
    later than those of the round before, to see whether the result holds on
    other days. One extra run repeats the very first one, to know whether the
    game replays the same chance after a reload. Starting later does not replace
    chance: see ``Experiment.replayed``.

    Runs are written to ``path`` as they finish. When the file already holds
    runs of the same experiment, they are kept, failed ones included, and only
    the missing ones are made. Without ``path``, a new file is created in
    ``game.output``.

    An error in a run is recorded and the next run starts. The experiment stops
    after 3 failed runs in a row or when the game has exited; ``stopped`` then
    says why. ``game.reload()`` borrows the mouse several times per run and
    needs the ``screen`` extra and an English user interface.

    When the mouse is in use, nothing is recorded: the experiment waits until it is
    free and makes the same run again. It stops if that takes more than
    ``mouse_wait`` seconds, or as soon as ``Pause`` is pressed during that wait or
    a loan. A game launched with ``mouse_policy="keyboard_only"`` is refused.
    """
    _check_plan(arms, days, repeat, vary_start)
    if isinstance(mouse_wait, bool) or not isinstance(mouse_wait, Real) or not mouse_wait >= 0:
        raise ValueError("mouse_wait must be a number of seconds of at least 0")
    if getattr(getattr(game, "mouse", None), "policy", None) == "keyboard_only":
        raise ValueError(
            'compare reloads the save with the mouse: launch the game with mouse_policy="shared" '
            'or "autonomous", not "keyboard_only"'
        )
    if not game.save_name or not game.save_date:
        raise ValueError("compare needs a game started by Game.launch: starting save unknown")
    setup = {
        "arms": list(arms),
        "days": days,
        "vary_start": vary_start,
        "save": Path(game.save_name).name,
        "date": game.save_date,
        "ai": _ai_enabled(game),
        "mods": getattr(game, "_mods_hash", None),
    }
    target = Path(path) if path is not None else _new_file(game.output)
    experiment = _open(target, setup, repeat)
    paused = False

    def one_run(round_index: int, arm: str) -> Run:
        def reload_and_measure() -> _Measured:
            nonlocal paused
            try:
                with game.step(f"{arm}, round {round_index + 1}"):
                    game.reload()
                    _advance(game, start_day)
                    return _prepare_and_measure(game, arms[arm], measure, days)
            except Exception as exc:
                paused = _pause_pressed(exc)
                if getattr(exc, "refusal", None) in ("in use", "pause"):
                    raise _MouseNotLent from exc
                raise

        start_day = round_index * vary_start
        deadline: float | None = None
        while True:
            try:
                return _record(round_index, arm, start_day, game.output, reload_and_measure)
            except _MouseNotLent:
                if paused:
                    raise _Stop(_PAUSE_REASON) from None
            if deadline is None:
                deadline = timing._clock() + mouse_wait
                printer(
                    f"{arm}, round {round_index + 1}: the mouse is in use. This run starts again "
                    f"once the mouse has not moved for {MOUSE_REST} s. Press Pause to stop."
                )
            _wait_for_mouse(game, deadline, mouse_wait)

    def stop_reason() -> str | None:
        return _exit_reason(game) or (_PAUSE_REASON if paused else None)

    left = len(_missing_runs(experiment, repeat))
    if left:
        low, high = (format_duration(seconds * left) for seconds in RELOAD_SECONDS)
        printer(
            f"{left} runs to do. Reloading the save alone took {RELOAD_SECONDS[0]} to "
            f"{RELOAD_SECONDS[1]} s per run when it was measured: {low} to {high} in total, "
            "plus the days to advance and the measures."
        )
        if setup["ai"] is False and repeat > 2 and not vary_start:
            printer(
                "Note: the AI is off. The game then replays the same chance after each reload "
                "(measured on CK3 1.21.1.1), so the runs of one arm should be copies of each "
                "other: repeat=2 is enough to check it."
            )
    return _run_all(experiment, repeat, one_run, printer, stop_reason)


_CONTINUE = "call again with the same path to continue"
_CONTINUE_LAUNCHES = "call again with the same output folder to continue"
_PAUSE_REASON = f"Pause was pressed; {_CONTINUE}"


class _MouseNotLent(BaseException):
    """The run could not be made because the person kept the mouse: not a failed run."""


class _Stop(Exception):
    """The experiment stops before the current run is made; the message says why."""


def _pause_pressed(exc: BaseException) -> bool:
    """Whether ``exc`` comes from a press of ``Pause``, even wrapped in another error."""
    found: BaseException | None = exc
    while found is not None:
        # Not isinstance: importing MouseRefused would load the Windows-only modules.
        if getattr(found, "refusal", None) == "pause":
            return True
        found = found.__cause__ or found.__context__
    return False


def _wait_for_mouse(game: Game, deadline: float, limit: float) -> None:
    """Return once the mouse is free; raise ``_Stop`` if the experiment must stop."""
    assert game.mouse is not None  # noqa: S101  it has just refused a loan
    left = deadline - timing._clock()
    free = False
    if left > 0:
        try:
            free = game.mouse.wait_until_free(
                left, MOUSE_REST, stop=lambda: _exit_reason(game) is not None
            )
        except Exception as exc:
            if _pause_pressed(exc):
                raise _Stop(_PAUSE_REASON) from exc
            raise
    if not free:
        raise _Stop(
            _exit_reason(game)
            or f"the mouse was not free long enough within {format_duration(limit)}; {_CONTINUE}"
        )


def compare_launches(
    launch: Mapping[str, Launch],
    measure: Measure,
    *,
    days: int,
    repeat: int = 10,
    output: str | Path,
    printer: Callable[[str], None] = print_line,
) -> Experiment:
    """Compare arms that need different launches, for example with and without a mod.

    ``launch`` gives one function per arm. It receives the output folder of the
    run and must return ``Game.launch(..., output=folder)``. Each run launches
    the game, advances ``days`` days, calls ``measure`` and closes the game, so
    the runs of an arm do not share one launch. Every run must start on the same
    date.

    Folders and results go to ``output``; calling again with the same folder
    makes only the missing runs. The experiment also stops as soon as the player
    files may not be fully restored, since the next launch would take the changed
    files for the player's own.
    """
    _check_plan(launch, days, repeat, 0)
    if any(action is None for action in launch.values()):
        raise TypeError("every arm of compare_launches must be a function that launches the game")
    folder = Path(output).resolve()
    for backup in folder.glob(f"run-*/{_BACKUP_FILE}"):
        raise RuntimeError(_unrestored(backup.parent))
    setup = {"arms": list(launch), "days": days, "vary_start": 0, "save": None, "date": None}
    experiment = _open(folder / "experiment.jsonl", setup, repeat)
    unsafe: list[str] = []

    def one_run(round_index: int, arm: str) -> Run:
        number = experiment.arms.index(arm) + 1
        run_folder = _free_folder(folder / f"run-{round_index + 1:03d}-{number}")
        mods: list[str | None] = [None]

        def launch_and_measure() -> _Measured:
            try:
                game = launch[arm](run_folder)
            except BaseException as exc:
                # By name: importing GameBusy would load the Windows-only modules.
                if type(exc).__name__ == "GameBusy":  # says nothing about the arm
                    raise _Stop(f"the game was not free: {exc}; {_CONTINUE_LAUNCHES}") from exc
                if (run_folder / _BACKUP_FILE).exists():
                    unsafe.append(_unrestored((run_folder / _BACKUP_FILE).parent))
                raise
            try:
                if Path(game.output) != run_folder:
                    raise RuntimeError("the launch function must pass output=<the folder it gets>")
                mods[0] = getattr(game, "_mods_hash", None)
                _check_same_start(experiment, arm, game.date, mods[0])
                with game.step(f"{arm}, round {round_index + 1}"):
                    return _prepare_and_measure(game, None, measure, days)
            finally:
                _close(game, unsafe)

        run = _record(round_index, arm, 0, run_folder, launch_and_measure)
        return replace(run, mods=mods[0])

    left = len(_missing_runs(experiment, repeat))
    if left:
        printer(
            f"{left} runs to do, with one launch of the game each. "
            "The time left is shown after the first run."
        )
    return _run_all(experiment, repeat, one_run, printer, lambda: unsafe[0] if unsafe else None)


def _close(game: Game, unsafe: list[str]) -> None:
    """Close the game; note in ``unsafe`` when the player files may not be restored."""
    backup = Path(game.guardian.backup_dir)
    try:
        report = game.close()
    except BaseException:
        unsafe.append(_unrestored(backup))
        raise
    if report.anomalies:
        unsafe.append(_unrestored(backup))


def _unrestored(backup: Path) -> str:
    # Folder names only: this text ends up in results that may be shared.
    return (
        f"the player files may not be fully restored, backup kept in "
        f"{backup.parent.name}/{backup.name}: follow docs/safety.md before launching again"
    )


def _check_same_start(experiment: Experiment, arm: str, date: str | None, mods: str | None) -> None:
    """Refuse a run that is not comparable with the earlier ones."""
    days = experiment.setup["days"]
    for run in experiment.runs:
        if run.date is None or date is None:
            continue
        if dates.add_days(date, days) != run.date:
            raise RuntimeError(
                f"this launch starts on {date}, but earlier runs started on "
                f"{dates.add_days(run.date, -days)}: use saves with the same date"
            )
        if run.arm == arm and run.mods != mods:
            raise RuntimeError(f"the mods of {arm!r} are not those of its earlier runs")


def _free_folder(path: Path) -> Path:
    """Return ``path``, or a numbered variant when an interrupted run already used it."""
    found, number = path, 2
    while found.exists():
        found, number = path.with_name(f"{path.name}-{number}"), number + 1
    return found


def read_experiment(path: str | Path) -> Experiment:
    """Read the file of an experiment, finished or not. Never needs the game."""
    source = Path(path)
    setup: dict[str, Any] | None = None
    runs: list[Run] = []
    text = source.read_text(encoding="utf-8", errors="replace")
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            data = json.loads(line)
        except json.JSONDecodeError:
            continue  # cut short by a crash
        try:
            if setup is None:
                if data["type"] != "experiment" or data["v"] != FORMAT_VERSION:
                    raise ValueError("unknown format")
                setup = dict(data["setup"])
                continue
            run = Run.from_dict(data)
            if run.arm not in setup["arms"]:
                raise ValueError(f"unknown arm {run.arm!r}")
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"{source.name}, line {number}: not an experiment record") from exc
        runs.append(run)
    if setup is None:
        raise ValueError(f"{source.name} is not an experiment file")
    return Experiment(setup=setup, runs=runs, path=source)


@dataclass(frozen=True)
class _Measured:
    values: dict[str, float | None]
    date: str | None


def _prepare_and_measure(
    game: Game, prepare: Prepare | None, measure: Measure, days: int
) -> _Measured:
    start = game.date
    if start is None:
        raise RuntimeError("in-game date unknown at the start of the run")
    if prepare is not None:
        prepare(game)
        if game.date != start:
            raise RuntimeError(
                f"preparing the arm moved the date from {start} to {game.date or 'unknown'}: "
                "the arms would not be measured on the same date"
            )
    _advance(game, days)
    expected = dates.add_days(start, days)
    if game.date != expected:
        raise RuntimeError(f"the date is {game.date or 'unknown'} instead of {expected}")
    return _Measured(_checked_values(measure(game)), expected)


def _advance(game: Game, days: int) -> None:
    """Advance ``days`` days and leave ``game.date`` read from the game."""
    if days > _PROBED_ADVANCE_DAYS:
        game.advance(days)
    elif days:
        # advance() does not check short advances, wait_until() does: the first call
        # of the condition is made before the advance, the second one after it.
        answers = iter((False, True))
        game.wait_until(
            lambda: next(answers),
            max_days=days,
            step_days=days,
            message=f"{days} days have passed",
        )


def _checked_values(values: object) -> dict[str, float | None]:
    if not isinstance(values, Mapping) or not values:
        raise TypeError("measure must return a non-empty dict of numbers")
    out: dict[str, float | None] = {}
    for name, value in values.items():
        if not isinstance(name, str) or not name.strip():
            raise TypeError("measure must use non-empty text as names")
        if value is None:
            out[name] = None
        elif isinstance(value, Real) and math.isfinite(value):
            out[name] = float(value)
        else:
            raise TypeError(f"measure gave {value!r} for {name!r}: expected a number or None")
    return out


def _record(
    round_index: int, arm: str, start_day: int, output: Path, action: Callable[[], _Measured]
) -> Run:
    """Call ``action`` and turn its result, or its error, into a run."""
    started = timing._clock() - game_queue.waited()
    measured = _Measured({}, None)
    error: str | None = None
    try:
        measured = action()
    except _Stop:
        raise
    except Exception as exc:  # noqa: BLE001  a failed run is a result: recorded and shown
        error = timing.clean_label(f"{type(exc).__name__}: {exc}", output)[:_ERROR_LIMIT]
    return Run(
        round=round_index,
        arm=arm,
        values=measured.values,
        error=error,
        date=measured.date,
        seconds=timing._clock() - game_queue.waited() - started,  # without the queue
        at=timing._now().isoformat(timespec="seconds"),
        start_day=start_day,
    )


def _run_all(
    experiment: Experiment,
    repeat: int,
    one_run: Callable[[int, str], Run],
    printer: Callable[[str], None],
    exit_reason: Callable[[], str | None],
) -> Experiment:
    assert experiment.path is not None  # noqa: S101  type narrowing, set by _open()
    todo = _missing_runs(experiment, repeat)
    printer(f"Results are written to {experiment.path}")
    if experiment.runs:
        printer(f"{len(experiment.runs)} runs already in this file are kept.")
    total = len(experiment.runs) + len(todo)
    in_a_row = 0
    warned = False
    for index, (round_index, arm, check) in enumerate(todo, start=1):
        try:
            run = replace(one_run(round_index, arm), check=check)
        except KeyboardInterrupt:
            printer(
                f"Interrupted. The finished runs are in {experiment.path}: call again with "
                "the same path or output folder to continue later."
            )
            raise
        except _Stop as stop:
            experiment.stopped = str(stop)
            printer(f"Stopped: {stop}")
            break
        experiment.runs.append(run)
        _append(experiment.path, run.to_dict())
        printer(_progress(experiment, run, total, len(todo) - index))
        warning = None if warned or index == len(todo) else _replay_warning(experiment)
        if warning:
            warned = True
            printer(warning)
        in_a_row = 0 if run.ok else in_a_row + 1
        reason = exit_reason()
        if reason is None and in_a_row >= STOP_AFTER:
            reason = f"{STOP_AFTER} failed runs in a row, last error: {run.error}"
        if reason is not None:
            experiment.stopped = reason
            printer(f"Stopped: {reason}")
            break
    return experiment


def _replay_warning(experiment: Experiment) -> str | None:
    """Warning to print once during the run, so that the user can stop early."""
    if _looks_replayed(experiment):
        return (
            "WARNING: so far, runs made in the same conditions gave exactly the same values. "
            "If this goes on, more runs add no information."
        )
    if experiment.replayed is False and experiment.copies:
        return (
            "WARNING: a run gave exactly the same values as an earlier one. Some runs are "
            "probably copies: the result will give no conclusion."
        )
    return None


def _fractional(value: float | None) -> bool:
    return value is not None and not float(value).is_integer()


def _looks_replayed(experiment: Experiment) -> bool:
    """True once every arm (or the check run) has been repeated with the same values."""
    if not experiment.replayed:
        return False
    if experiment.setup["vary_start"]:
        return True
    return all(len(experiment._good(arm)) > 1 for arm in experiment.arms)


def _progress(experiment: Experiment, run: Run, total: int, left: int) -> str:
    if run.ok:
        shown = ", ".join(f"{name}={_number(value)}" for name, value in run.values.items())
    else:
        shown = f"FAILED, {run.error}"
    kind = " (replay check)" if run.check else ""
    line = f"[{len(experiment.runs)}/{total}] {run.arm}, round {run.round + 1}{kind}: {shown}"
    usual = [r.seconds for r in experiment.runs if r.ok]
    if left and usual:
        line += f" - about {format_duration(statistics.median(usual) * left)} left"
    return line


def _order(arms: Sequence[str], round_index: int) -> list[str]:
    """Order of the arms in a round: A B, B A, B A, A B, ... for two arms."""
    shift = (round_index // 2) % len(arms)
    order = [*arms[shift:], *arms[:shift]]
    return order[::-1] if round_index % 2 else order


def _missing_runs(experiment: Experiment, repeat: int) -> list[tuple[int, str, bool]]:
    """Runs still to make: round, arm, and whether it is the replay check."""
    done = {(run.round, run.arm, run.check) for run in experiment.runs}
    plan = [(r, arm, False) for r in range(repeat) for arm in _order(experiment.arms, r)]
    if experiment.setup["vary_start"] and repeat > 1:
        plan.insert(1, (0, experiment.arms[0], True))
    return [item for item in plan if item not in done]


def _exit_reason(game: Game) -> str | None:
    process = getattr(game, "process", None)
    if process is not None and process.poll() is not None:
        return "the game has exited"
    return None


def _ai_enabled(game: Game) -> bool | None:
    args = getattr(getattr(game, "process", None), "args", None)
    return "-disable_ai" not in args if isinstance(args, (list, tuple)) else None


def _check_plan(
    arms: Mapping[str, Callable[..., object] | None], days: int, repeat: int, vary_start: int
) -> None:
    if not isinstance(arms, Mapping) or not arms:
        raise ValueError("arms must be a non-empty dict of names and functions")
    for name, action in arms.items():
        if not isinstance(name, str) or not name.strip() or len(name.splitlines()) != 1:
            raise ValueError(f"arm name {name!r} must be a single line of text")
        if action is not None and not callable(action):
            raise TypeError(f"arm {name!r} must be a function or None")
    counts = ((days, "days", 0), (repeat, "repeat", 1), (vary_start, "vary_start", 0))
    for value, name, least in counts:
        if isinstance(value, bool) or not isinstance(value, int) or value < least:
            raise ValueError(f"{name} must be an integer of at least {least}")


# --- file --------------------------------------------------------------------
def _new_file(folder: Path) -> Path:
    stem = f"experiment-{timing._now():%Y%m%d-%H%M%S}"
    path, number = Path(folder) / f"{stem}.jsonl", 2
    while path.exists():
        path, number = Path(folder) / f"{stem}-{number}.jsonl", number + 1
    return path


def _open(path: Path, setup: dict[str, Any], repeat: int) -> Experiment:
    """Create the file, or read it back after checking that it is the same experiment."""
    if path.exists() and path.stat().st_size:
        experiment = read_experiment(path)
        changed = [
            f"{key} was {experiment.setup.get(key)!r}, now {value!r}"
            for key, value in setup.items()
            if experiment.setup.get(key) != value
        ]
        if changed:
            raise ValueError(
                f"{path.name} belongs to another experiment ({'; '.join(changed)}): "
                "use another path"
            )
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        _append(
            path,
            {
                "type": "experiment",
                "v": FORMAT_VERSION,
                "pk": timing.pk_version(),
                "setup": setup,
            },
        )
        experiment = Experiment(setup=setup, path=path)
    experiment.planned = len(experiment.runs) + len(_missing_runs(experiment, repeat))
    return experiment


def _append(path: Path, data: Mapping[str, Any]) -> None:
    """Write one JSON line at once; start a new line after one cut short by a crash."""
    line = json.dumps(data, separators=(",", ":")) + "\n"
    with path.open("ab+") as stream:
        if stream.seek(0, os.SEEK_END):
            stream.seek(-1, os.SEEK_END)
            if stream.read(1) != b"\n":
                line = "\n" + line
        stream.write(line.encode("utf-8"))
        stream.flush()


__all__ = [
    "COPIES",
    "REPLAYED",
    "UNCHECKED",
    "Comparison",
    "Experiment",
    "Run",
    "compare",
    "compare_launches",
    "read_experiment",
]
