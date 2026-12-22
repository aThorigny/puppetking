"""Repeat a scenario from the same save and compare several cases ("arms").

``compare`` reloads the starting save before every run, prepares one arm, advances
the game, and records the values returned by ``measure``. Runs are written to a
JSON Lines file as they finish, so a long experiment that stops can continue.

Three rules keep the result honest:

- the arms take turns (A, B, B, A, ...), so a change over the night (a slower
  computer, a longer save list) does not fall on one arm only;
- a failed run is kept, counted, and shown; it is never silently replaced;
- every run is measured on the same in-game date, which is checked.
"""

from __future__ import annotations

import csv
import json
import math
import os
import statistics
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from numbers import Real
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import dates, timing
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

FORMAT_VERSION = 1

STOP_AFTER = 3
"""Failed runs in a row after which the experiment stops."""

RELOAD_SECONDS = (36, 72)
"""Measured range of one ``Game.reload()`` (docs/measured-facts.md, CK3 1.21.1.1)."""

_PROBED_ADVANCE_DAYS = 10  # Game.advance() checks the date by itself above this
_ERROR_LIMIT = 300


@dataclass(frozen=True)
class Run:
    """One run of one arm. ``error`` is ``None`` when the run succeeded."""

    round: int
    arm: str
    values: Mapping[str, float | None]
    error: str | None
    date: str | None
    seconds: float
    at: str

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
        return compare_groups(self.values(baseline, measure), self.values(arm, measure))

    def _good(self, arm: str) -> list[Run]:
        if arm not in self.arms:
            raise ValueError(f"unknown arm {arm!r}: expected one of {', '.join(self.arms)}")
        return [run for run in self.runs if run.arm == arm and run.ok]

    def notes(self) -> list[str]:
        """What a reader must know before trusting the tables."""
        out: list[str] = []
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
        return (
            f"Save {self.setup['save']} ({self.setup['date']}), "
            f"{self.setup['days']} days after the start of each run."
        )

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
    path: str | Path | None = None,
    printer: Callable[[str], None] = print_line,
) -> Experiment:
    """Run every arm ``repeat`` times from the starting save and compare them.

    Each run reloads the starting save, calls the function of the arm (``None``
    does nothing), advances ``days`` days, checks the date, and calls
    ``measure``, which returns a dict of numbers (``None`` for a missing value;
    ``True`` and ``False`` count as 1 and 0). The first arm is the baseline. With
    a single arm, the values are only described.

    Runs are written to ``path`` as they finish. When the file already holds
    runs of the same experiment, they are kept, failed ones included, and only
    the missing ones are made. Without ``path``, a new file is created in
    ``game.output``.

    An error in a run is recorded and the next run starts. The experiment stops
    after 3 failed runs in a row or when the game has exited; ``stopped`` then
    says why. ``game.reload()`` borrows the mouse several times per run and
    needs the ``screen`` extra and an English user interface.
    """
    _check_plan(arms, days, repeat)
    if not game.save_name or not game.save_date:
        raise ValueError("compare needs a game started by Game.launch: starting save unknown")
    setup = {
        "arms": list(arms),
        "days": days,
        "save": Path(game.save_name).name,
        "date": game.save_date,
        "ai": _ai_enabled(game),
        "mods": getattr(game, "_mods_hash", None),
    }
    target = Path(path) if path is not None else _new_file(game.output)
    experiment = _open(target, setup, len(arms) * repeat)

    def one_run(round_index: int, arm: str) -> Run:
        def reload_and_measure() -> _Measured:
            with game.step(f"{arm}, round {round_index + 1}"):
                game.reload()
                return _prepare_and_measure(game, arms[arm], measure, days)

        return _record(round_index, arm, game.output, reload_and_measure)

    left = len(_missing_runs(experiment, repeat))
    if left:
        low, high = (format_duration(seconds * left) for seconds in RELOAD_SECONDS)
        printer(
            f"{left} runs to do. Reloading the save alone took {RELOAD_SECONDS[0]} to "
            f"{RELOAD_SECONDS[1]} s per run when it was measured: {low} to {high} in total, "
            "plus the days to advance and the measures."
        )
    return _run_all(experiment, repeat, one_run, printer, lambda: _exit_reason(game))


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


def _record(round_index: int, arm: str, output: Path, action: Callable[[], _Measured]) -> Run:
    """Call ``action`` and turn its result, or its error, into a run."""
    started = timing._clock()
    measured = _Measured({}, None)
    error: str | None = None
    try:
        measured = action()
    except Exception as exc:  # noqa: BLE001  a failed run is a result: recorded and shown
        error = timing.clean_label(f"{type(exc).__name__}: {exc}", output)[:_ERROR_LIMIT]
    return Run(
        round=round_index,
        arm=arm,
        values=measured.values,
        error=error,
        date=measured.date,
        seconds=timing._clock() - started,
        at=timing._now().isoformat(timespec="seconds"),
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
    for index, (round_index, arm) in enumerate(todo, start=1):
        try:
            run = one_run(round_index, arm)
        except KeyboardInterrupt:
            printer(f"Interrupted. Pass path={str(experiment.path)!r} to continue later.")
            raise
        experiment.runs.append(run)
        _append(experiment.path, run.to_dict())
        printer(_progress(experiment, run, total, len(todo) - index))
        in_a_row = 0 if run.ok else in_a_row + 1
        reason = exit_reason()
        if reason is None and in_a_row >= STOP_AFTER:
            reason = f"{STOP_AFTER} failed runs in a row, last error: {run.error}"
        if reason is not None and (index < len(todo) or not run.ok):
            experiment.stopped = reason
            printer(f"Stopped: {reason}")
            break
    return experiment


def _progress(experiment: Experiment, run: Run, total: int, left: int) -> str:
    if run.ok:
        shown = ", ".join(f"{name}={_number(value)}" for name, value in run.values.items())
    else:
        shown = f"FAILED, {run.error}"
    line = f"[{len(experiment.runs)}/{total}] {run.arm}, round {run.round + 1}: {shown}"
    usual = [r.seconds for r in experiment.runs if r.ok]
    if left and usual:
        line += f" - about {format_duration(statistics.median(usual) * left)} left"
    return line


def _order(arms: Sequence[str], round_index: int) -> list[str]:
    """Order of the arms in a round: A B, B A, B A, A B, ... for two arms."""
    shift = (round_index // 2) % len(arms)
    order = [*arms[shift:], *arms[:shift]]
    return order[::-1] if round_index % 2 else order


def _missing_runs(experiment: Experiment, repeat: int) -> list[tuple[int, str]]:
    done = {(run.round, run.arm) for run in experiment.runs}
    plan = [(r, arm) for r in range(repeat) for arm in _order(experiment.arms, r)]
    return [item for item in plan if item not in done]


def _exit_reason(game: Game) -> str | None:
    process = getattr(game, "process", None)
    if process is not None and process.poll() is not None:
        return "the game has exited"
    return None


def _ai_enabled(game: Game) -> bool | None:
    args = getattr(getattr(game, "process", None), "args", None)
    return "-disable_ai" not in args if isinstance(args, (list, tuple)) else None


def _check_plan(arms: Mapping[str, Callable[..., object] | None], days: int, repeat: int) -> None:
    if not isinstance(arms, Mapping) or not arms:
        raise ValueError("arms must be a non-empty dict of names and functions")
    for name, action in arms.items():
        if not isinstance(name, str) or not name.strip() or len(name.splitlines()) != 1:
            raise ValueError(f"arm name {name!r} must be a single line of text")
        if action is not None and not callable(action):
            raise TypeError(f"arm {name!r} must be a function or None")
    for value, name, least in ((days, "days", 0), (repeat, "repeat", 1)):
        if isinstance(value, bool) or not isinstance(value, int) or value < least:
            raise ValueError(f"{name} must be an integer of at least {least}")


# --- file --------------------------------------------------------------------
def _new_file(folder: Path) -> Path:
    stem = f"experiment-{timing._now():%Y%m%d-%H%M%S}"
    path, number = Path(folder) / f"{stem}.jsonl", 2
    while path.exists():
        path, number = Path(folder) / f"{stem}-{number}.jsonl", number + 1
    return path


def _open(path: Path, setup: dict[str, Any], planned: int) -> Experiment:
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
    experiment.planned = max(planned, len(experiment.runs))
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
    "Comparison",
    "Experiment",
    "Run",
    "compare",
    "read_experiment",
]
