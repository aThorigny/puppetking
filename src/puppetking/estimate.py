"""Duration estimates computed from the timing journal.

The estimate of a series is the sum of the median durations of its scenarios,
measured over their last passed runs, plus the usual time spent outside
scenarios (for example a shared launch). The median is used rather than the
mean so that one slow run does not skew the estimate. Nothing is made up: a
scenario that was never measured has no estimate, and the series total then
becomes a lower bound.
"""

from __future__ import annotations

import csv
import statistics
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import TextIO

from .timing import StepRecord

LAST_RUNS = 5
"""Number of most recent measurements used for a median."""

ROUGH_BELOW = 3
"""Below this many measurements, an estimate is flagged as rough."""

CSV_COLUMNS: tuple[str, ...] = (
    "v",
    "id",
    "parent",
    "at",
    "series",
    "run",
    "scenario",
    "kind",
    "label",
    "seconds",
    "ok",
    "game",
    "pk",
    "mods",
    "days",
    "seconds_per_day",
    "save",
    "size_bytes",
    "outcome",
    "slow",
)


def format_duration(seconds: float) -> str:
    """Return a short human form: seconds under 1 min, minutes under 2 h, then h and min."""
    total = max(0, round(seconds))
    if total < 60:
        return f"{total} s"
    minutes = round(total / 60)
    if minutes < 120:
        return f"{minutes} min"
    hours, rest = divmod(minutes, 60)
    return f"{hours} h {rest:02d} min"


def _median(values: Sequence[float]) -> float | None:
    if not values:
        return None
    return float(statistics.median(values))


@dataclass(frozen=True)
class ScenarioEstimate:
    """Estimated duration of one scenario of a series."""

    name: str
    seconds: float | None
    measurements: int
    message: str


@dataclass(frozen=True)
class SeriesEstimate:
    """Estimated duration of a whole series.

    ``seconds`` is the sum of the known scenario medians plus ``overhead``
    (median time spent outside scenarios in past runs, when known). When any
    scenario has no measurement, ``lower_bound`` is true and ``seconds`` is
    only a minimum. When none has one, ``known`` is false.
    """

    series: str
    seconds: float
    lower_bound: bool
    scenarios: tuple[ScenarioEstimate, ...]
    overhead: float | None = None

    @property
    def known(self) -> bool:
        """True when a scenario was measured, or the series itself if it has no scenario.

        The time outside scenarios alone says nothing: it can be known, and be 0 s, after a
        run whose only scenario failed.
        """
        if self.scenarios:
            return any(s.seconds is not None for s in self.scenarios)
        return self.overhead is not None

    @property
    def message(self) -> str:
        """One-line summary of the total, for example ``about 54 min``."""
        if not self.known:
            return "not known yet (needs a passed run)"
        prefix = "at least" if self.lower_bound else "about"
        return f"{prefix} {format_duration(self.seconds)}"

    def lines(self) -> list[str]:
        """Human-readable lines: one per scenario, then the total."""
        out = [f"{s.name}: {s.message}" for s in self.scenarios]
        if self.overhead is not None:
            out.append(f"outside scenarios: about {format_duration(self.overhead)}")
        out.append(f"total: {self.message}")
        return out


def _scenario_message(name: str, median: float | None, count: int) -> str:
    if median is None:
        return f"no estimate for {name} (never measured)"
    text = format_duration(median)
    if count < ROUGH_BELOW:
        runs = "run" if count == 1 else "runs"
        return f"about {text}, rough estimate ({count} {runs})"
    return f"about {text} (median of the last {count} runs)"


def _summary_records(records: Iterable[StepRecord], series: str, kind: str) -> list[StepRecord]:
    return [
        r
        for r in records
        if r.id == 0 and r.kind == kind and r.series == series and r.outcome == "passed"
    ]


def scenario_estimate(
    records: Sequence[StepRecord], series: str, scenario: str
) -> ScenarioEstimate:
    """Estimate one scenario from its last passed runs in the same series."""
    durations = [
        r.seconds for r in _summary_records(records, series, "scenario") if r.scenario == scenario
    ][-LAST_RUNS:]
    median = _median(durations)
    return ScenarioEstimate(
        name=scenario,
        seconds=median,
        measurements=len(durations),
        message=_scenario_message(scenario, median, len(durations)),
    )


def series_overhead(records: Sequence[StepRecord], series: str) -> float | None:
    """Median time spent outside scenarios in the last passed runs of ``series``.

    Every scenario of a run counts as inside, whatever its outcome: a series
    can end normally after a failed scenario (a failed pytest test), and that
    time must not be counted as overhead.
    """
    inside: dict[str | None, float] = {}
    for r in records:
        if r.id == 0 and r.kind == "scenario" and r.series == series:
            inside[r.run] = inside.get(r.run, 0.0) + r.seconds
    gaps = [
        max(0.0, r.seconds - inside.get(r.run, 0.0))
        for r in _summary_records(records, series, "series")
        if r.run is not None
    ][-LAST_RUNS:]
    return _median(gaps)


def last_run_scenarios(records: Sequence[StepRecord], series: str) -> tuple[str, ...]:
    """Scenario names of the last recorded run of ``series``, in run order."""
    last_run: str | None = None
    for r in records:
        if r.series == series and r.run is not None:
            last_run = r.run
    if last_run is None:
        return ()
    names: list[str] = []
    for r in records:
        if (
            r.id == 0
            and r.kind == "scenario"
            and r.series == series
            and r.run == last_run
            and r.scenario is not None
            and r.scenario not in names
        ):
            names.append(r.scenario)
    return tuple(names)


def estimate_series(
    records: Sequence[StepRecord],
    series: str,
    scenarios: Iterable[str] | None = None,
) -> SeriesEstimate:
    """Estimate a series duration from journal ``records``.

    Without ``scenarios``, the scenarios of the last recorded run of the
    series are used.
    """
    names = tuple(scenarios) if scenarios else last_run_scenarios(records, series)
    per_scenario = tuple(scenario_estimate(records, series, name) for name in names)
    overhead = series_overhead(records, series)
    total = sum(s.seconds for s in per_scenario if s.seconds is not None)
    if overhead is not None:
        total += overhead
    lower_bound = any(s.seconds is None for s in per_scenario) or (
        not per_scenario and overhead is None
    )
    return SeriesEstimate(
        series=series,
        seconds=total,
        lower_bound=lower_bound,
        scenarios=per_scenario,
        overhead=overhead,
    )


def usual_step_seconds(
    records: Sequence[StepRecord],
    *,
    series: str | None,
    scenario: str | None,
    kind: str,
    label: str,
    days: int | None = None,
) -> float | None:
    """Usual duration of a step, or ``None`` when it was never measured.

    Median of the last successful records with the same series, scenario, kind
    and label. For ``advance``, the median ``seconds_per_day`` (over any
    number of days) times ``days``.
    """
    matching = [
        r
        for r in records
        if r.id >= 1 and r.ok and r.kind == kind and r.series == series and r.scenario == scenario
    ]
    if kind == "advance":
        if days is None or days <= 0:
            return None
        per_day = [r.seconds_per_day for r in matching if r.seconds_per_day is not None]
        median = _median(per_day[-LAST_RUNS:])
        return None if median is None else median * days
    return _median([r.seconds for r in matching if r.label == label][-LAST_RUNS:])


def _csv_cell(value: object) -> object:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return value


def write_csv(records: Iterable[StepRecord], stream: TextIO) -> None:
    """Write ``records`` as CSV with a fixed column order and empty missing cells."""
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(CSV_COLUMNS)
    for record in records:
        data = record.to_dict()
        writer.writerow([_csv_cell(data.get(col)) for col in CSV_COLUMNS])


__all__ = [
    "CSV_COLUMNS",
    "ScenarioEstimate",
    "SeriesEstimate",
    "estimate_series",
    "format_duration",
    "last_run_scenarios",
    "scenario_estimate",
    "series_overhead",
    "usual_step_seconds",
    "write_csv",
]
