"""Offline unit tests for series duration estimates and the CSV export."""

from __future__ import annotations

import io
from pathlib import Path

import pytest

from puppetking import __main__ as cli
from puppetking import estimate as est
from puppetking.estimate import (
    estimate_series,
    format_duration,
    last_run_scenarios,
    scenario_estimate,
    series_overhead,
    usual_step_seconds,
    write_csv,
)
from puppetking.series import Series
from puppetking.timing import Journal, StepRecord

_AT = "2026-12-17T10:00:00+01:00"


def _rec(**fields) -> StepRecord:
    base = {
        "id": 0,
        "parent": None,
        "at": _AT,
        "kind": "scenario",
        "label": "s",
        "seconds": 60.0,
        "ok": True,
        "pk": "0.2.0",
    }
    base.update(fields)
    return StepRecord(**base)


def _scenario(series: str, run: str, name: str, seconds: float, outcome: str = "passed"):
    return _rec(
        kind="scenario",
        label=name,
        series=series,
        run=run,
        scenario=name,
        seconds=seconds,
        ok=outcome == "passed",
        outcome=outcome,
    )


def _series(series: str, run: str, seconds: float, outcome: str = "passed"):
    return _rec(
        kind="series",
        label=series,
        series=series,
        run=run,
        seconds=seconds,
        ok=outcome == "passed",
        outcome=outcome,
    )


def _step(series: str, scenario: str, kind: str, label: str, seconds: float, **extra):
    fields = {"ok": True}
    fields.update(extra)
    return _rec(
        id=1,
        kind=kind,
        label=label,
        series=series,
        run="r",
        scenario=scenario,
        seconds=seconds,
        **fields,
    )


# --- format_duration -----------------------------------------------------------


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [
        (0, "0 s"),
        (42.4, "42 s"),
        (59.4, "59 s"),
        (60, "1 min"),
        (18 * 60 + 10, "18 min"),
        (119 * 60, "119 min"),
        (120 * 60, "2 h 00 min"),
        (3 * 3600 + 5 * 60, "3 h 05 min"),
        (-5, "0 s"),
    ],
)
def test_format_duration(seconds, expected):
    assert format_duration(seconds) == expected


# --- scenario estimates ------------------------------------------------------


def test_no_measurement():
    result = scenario_estimate([], "bench", "c1-1178")
    assert result.seconds is None
    assert result.measurements == 0
    assert result.message == "no estimate for c1-1178 (never measured)"


@pytest.mark.parametrize(("count", "label"), [(1, "1 run"), (2, "2 runs")])
def test_rough_estimate_with_one_or_two_runs(count, label):
    records = [_scenario("bench", f"r{i}", "c1", 18 * 60) for i in range(count)]
    result = scenario_estimate(records, "bench", "c1")
    assert result.measurements == count
    assert result.seconds == 18 * 60
    assert result.message == f"about 18 min, rough estimate ({label})"


def test_three_runs_median():
    durations = [10 * 60, 30 * 60, 18 * 60]
    records = [_scenario("bench", f"r{i}", "c1", d) for i, d in enumerate(durations)]
    result = scenario_estimate(records, "bench", "c1")
    assert result.seconds == 18 * 60
    assert result.message == "about 18 min (median of the last 3 runs)"


def test_seven_runs_keeps_last_five():
    durations = [1000, 1000, 60, 120, 180, 240, 300]
    records = [_scenario("bench", f"r{i}", "c1", d) for i, d in enumerate(durations)]
    result = scenario_estimate(records, "bench", "c1")
    assert result.measurements == 5
    assert result.seconds == 180
    assert result.message == "about 3 min (median of the last 5 runs)"


def test_failed_and_interrupted_runs_ignored():
    records = [
        _scenario("bench", "r1", "c1", 600),
        _scenario("bench", "r2", "c1", 5, outcome="failed"),
        _scenario("bench", "r3", "c1", 9999, outcome="interrupted"),
    ]
    result = scenario_estimate(records, "bench", "c1")
    assert result.measurements == 1
    assert result.seconds == 600


def test_same_scenario_name_in_two_series_kept_apart():
    records = [
        _scenario("project-a", "r1", "smoke", 60),
        _scenario("project-b", "r1", "smoke", 3600),
    ]
    assert scenario_estimate(records, "project-a", "smoke").seconds == 60
    assert scenario_estimate(records, "project-b", "smoke").seconds == 3600


def test_step_records_are_not_scenario_measurements():
    records = [_step("bench", "c1", "advance", "advance 30", 500, days=30)]
    assert scenario_estimate(records, "bench", "c1").measurements == 0


# --- series totals -------------------------------------------------------------


def test_overhead_outside_scenarios():
    records = [
        _scenario("bench", "r1", "c1", 100),
        _scenario("bench", "r1", "c2", 200),
        _series("bench", "r1", 360),
        _scenario("bench", "r2", "c1", 100),
        _scenario("bench", "r2", "c2", 200),
        _series("bench", "r2", 340),
        _series("bench", "r3", 999, outcome="failed"),
    ]
    assert series_overhead(records, "bench") == 50
    result = estimate_series(records, "bench", ["c1", "c2"])
    assert result.overhead == 50
    assert result.seconds == 350
    assert result.lower_bound is False
    assert result.message == "about 6 min"
    assert result.lines()[-2] == "outside scenarios: about 50 s"


def test_overhead_ignores_failed_scenarios_of_a_passed_series():
    records = [
        _scenario("bench", "r1", "c1", 100),
        _scenario("bench", "r1", "c2", 600, outcome="failed"),
        _series("bench", "r1", 730),
    ]
    assert series_overhead(records, "bench") == 30


def test_lower_bound_when_a_scenario_was_never_measured():
    records = [_scenario("bench", "r1", "c1", 12 * 60)]
    result = estimate_series(records, "bench", ["c1", "c1-1178"])
    assert result.lower_bound is True
    assert result.seconds == 12 * 60
    assert result.message == "at least 12 min"
    assert result.lines() == [
        "c1: about 12 min, rough estimate (1 run)",
        "c1-1178: no estimate for c1-1178 (never measured)",
        "total: at least 12 min",
    ]


def test_nothing_measured():
    result = estimate_series([], "bench", ["c1"])
    assert result.known is False
    assert result.message == "not known yet (needs a passed run)"


def test_not_known_yet_after_a_run_whose_only_scenario_failed():
    records = [_scenario("bench", "r1", "c1", 90, outcome="failed"), _series("bench", "r1", 90)]
    result = estimate_series(records, "bench", ["c1"])
    assert result.overhead == 0
    assert result.known is False
    assert result.message == "not known yet (needs a passed run)"
    assert result.lines()[-1] == "total: not known yet (needs a passed run)"


def test_series_without_scenarios_is_known_from_its_own_duration():
    result = estimate_series([_series("bench", "r1", 90)], "bench")
    assert result.known is True
    assert result.message == "about 2 min"


def test_default_scenarios_come_from_last_run():
    records = [
        _scenario("bench", "r1", "old", 10),
        _scenario("bench", "r2", "c2", 20),
        _scenario("bench", "r2", "c1", 30),
        _scenario("other", "r9", "x", 1),
    ]
    assert last_run_scenarios(records, "bench") == ("c2", "c1")
    assert [s.name for s in estimate_series(records, "bench").scenarios] == ["c2", "c1"]
    assert last_run_scenarios(records, "missing") == ()


def test_series_estimate_method(tmp_path: Path):
    journal = Journal(tmp_path / "timings.jsonl")
    for i in range(3):
        journal.append(_scenario("bench", f"r{i}", "c1", 120))
    by_default = Series("bench", journal=journal).estimate()
    assert [s.name for s in by_default.scenarios] == ["c1"]
    named = Series("bench", scenarios=["c1", "c2"], journal=journal).estimate()
    assert named.lower_bound is True
    assert named.seconds == 120


# --- usual step duration -------------------------------------------------------


def test_usual_step_plain():
    records = [
        _step("bench", "c1", "save", "save a", 4),
        _step("bench", "c1", "save", "save a", 6),
        _step("bench", "c1", "save", "save a", 100, ok=False),
        _step("bench", "c1", "save", "save b", 50),
        _step("bench", "c2", "save", "save a", 50),
        _step("other", "c1", "save", "save a", 50),
        _rec(kind="save", label="save a", series="bench", scenario="c1", seconds=70),
    ]
    assert (
        usual_step_seconds(records, series="bench", scenario="c1", kind="save", label="save a") == 5
    )
    assert usual_step_seconds(records, series="bench", scenario="c1", kind="run", label="x") is None


def test_usual_step_advance_uses_seconds_per_day():
    records = [
        _step("bench", "c1", "advance", "advance 10", 5, days=10, seconds_per_day=0.5),
        _step("bench", "c1", "advance", "advance 100", 70, days=100, seconds_per_day=0.7),
        _step("bench", "c1", "advance", "advance 30", 18, days=30, seconds_per_day=0.6),
    ]
    usual = usual_step_seconds(
        records, series="bench", scenario="c1", kind="advance", label="advance 365", days=365
    )
    assert usual == pytest.approx(0.6 * 365)
    assert (
        usual_step_seconds(
            records, series="bench", scenario="c1", kind="advance", label="advance", days=None
        )
        is None
    )


# --- CSV -------------------------------------------------------------------------


def test_write_csv_column_order_and_empty_cells():
    buf = io.StringIO()
    write_csv(
        [_step("bench", "c1", "advance", "advance 30", 12.5, days=30, seconds_per_day=0.4)],
        buf,
    )
    header, row = buf.getvalue().splitlines()
    assert header.split(",") == list(est.CSV_COLUMNS)
    cells = dict(zip(est.CSV_COLUMNS, row.split(","), strict=True))
    assert cells["kind"] == "advance"
    assert cells["ok"] == "true"
    assert cells["days"] == "30"
    assert cells["save"] == ""
    assert cells["outcome"] == ""


def _sample_journal(tmp_path: Path) -> Path:
    journal = Journal(tmp_path / "timings.jsonl")
    for i in range(3):
        journal.append(_scenario("bench", f"r{i}", "c1", 18 * 60))
        journal.append(_scenario("bench", f"r{i}", "Château", 60))
        journal.append(_series("bench", f"r{i}", 19 * 60 + 30))
    return journal.path


def test_cli_estimate_output(tmp_path: Path):
    path = _sample_journal(tmp_path)
    out = io.StringIO()
    assert cli.run_estimate("bench", journal=str(path), out=out) == 0
    assert out.getvalue().splitlines() == [
        "c1: about 18 min (median of the last 3 runs)",
        "Château: about 1 min (median of the last 3 runs)",
        "outside scenarios: about 30 s",
        "total: about 20 min",
    ]


def test_cli_estimate_with_unknown_scenario(tmp_path: Path):
    path = _sample_journal(tmp_path)
    out = io.StringIO()
    code = cli.run_estimate("bench", ["c1", "new"], journal=str(path), out=out)
    assert code == 0
    assert out.getvalue().splitlines()[-1] == "total: at least 18 min"


def test_cli_estimate_unknown_series(tmp_path: Path):
    out = io.StringIO()
    assert cli.run_estimate("nope", journal=str(tmp_path / "none.jsonl"), out=out) == 0
    assert "no recorded run" in out.getvalue()


def test_cli_estimate_bad_journal(tmp_path: Path):
    path = tmp_path / "timings.jsonl"
    path.write_text('{"not": "a record"}\n{"also": "bad"}\n', encoding="utf-8")
    err = io.StringIO()
    assert cli.run_estimate("bench", journal=str(path), out=io.StringIO(), err=err) == 1
    assert err.getvalue().startswith("error: cannot read the timing journal")


def test_cli_timings_csv_stdout_has_no_bom(tmp_path: Path):
    path = _sample_journal(tmp_path)
    out = io.StringIO()
    assert cli.run_timings_csv(journal=str(path), out=out) == 0
    text = out.getvalue()
    assert not text.startswith("\ufeff")
    assert text.splitlines()[0].startswith("v,id,parent,at,series")
    assert len(text.splitlines()) == 10
    assert "Château" in text


def test_cli_timings_csv_file_has_bom(tmp_path: Path):
    path = _sample_journal(tmp_path)
    target = tmp_path / "timings.csv"
    assert cli.run_timings_csv(journal=str(path), output=str(target)) == 0
    raw = target.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")
    assert "Château".encode() in raw


def test_main_dispatches_without_launching_the_game(tmp_path: Path, monkeypatch, capsys):
    path = _sample_journal(tmp_path)

    def _boom(*args, **kwargs):
        raise AssertionError("the game must not be launched")

    monkeypatch.setattr(cli.game.Game, "launch", _boom)
    assert cli.main(["estimate", "--series", "bench", "--journal", str(path)]) == 0
    assert "total: about 20 min" in capsys.readouterr().out
    assert cli.main(["timings", "--csv", "--journal", str(path)]) == 0
    assert capsys.readouterr().out.startswith("v,id,")
