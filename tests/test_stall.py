"""Offline unit tests for the stall warning (fake timer, no real waiting)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from puppetking import stall as stall_mod
from puppetking import status as status_mod
from puppetking import timing
from puppetking.series import Series
from puppetking.stall import StallWatchdog, stall_threshold
from puppetking.timing import Journal, StepRecord

_NOW = datetime(2026, 12, 17, 10, 0, 5, tzinfo=timezone(timedelta(hours=1)))


class _FakeTimer:
    def __init__(self, interval: float, function) -> None:
        self.interval = interval
        self.function = function
        self.daemon = False
        self.started = False
        self.cancelled = False

    def start(self) -> None:
        self.started = True

    def cancel(self) -> None:
        self.cancelled = True

    def fire(self) -> None:
        self.function()


@pytest.fixture
def timers(monkeypatch) -> list[_FakeTimer]:
    created: list[_FakeTimer] = []

    def _factory(interval, function):
        timer = _FakeTimer(interval, function)
        created.append(timer)
        return timer

    monkeypatch.setattr(stall_mod, "_thread_timer", _factory)
    monkeypatch.setattr(timing, "_clock", lambda: 0.0)
    monkeypatch.setattr(timing, "_now", lambda: _NOW)
    monkeypatch.setattr(status_mod, "current_process_start", lambda: 1.0)
    return created


def _rec(kind: str, label: str, seconds: float, **extra) -> StepRecord:
    return StepRecord(
        id=1,
        parent=None,
        at="2026-12-16T10:00:00+01:00",
        kind=kind,
        label=label,
        seconds=seconds,
        ok=True,
        pk="0.2.0",
        series="bench",
        run="old",
        scenario="c1",
        **extra,
    )


def _series(tmp_path: Path, records, lines: list[str]) -> Series:
    journal = Journal(tmp_path / "timings.jsonl")
    for record in records:
        journal.append(record)
    return Series(
        "bench",
        scenarios=["c1"],
        output=tmp_path / "out",
        journal=journal,
        printer=lines.append,
    )


def _state(tmp_path: Path) -> str:
    data = json.loads((tmp_path / "out" / "status.json").read_text(encoding="utf-8"))
    return data["state"]


# --- threshold ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("usual", "expected"),
    [
        (10.0, 130.0),  # short step: usual + 2 min wins
        (60.0, 180.0),  # both rules agree
        (600.0, 1800.0),  # long step: 3x wins
    ],
)
def test_threshold(usual, expected):
    assert stall_threshold(usual) == expected


def test_no_timer_without_measurement(timers):
    watchdog = StallWatchdog(lambda step: None)
    step = {"label": "x", "expected_s": None}
    watchdog.arm(step)
    assert timers == []
    watchdog.disarm(step)


def test_timer_is_daemon_fires_once_and_cancel_on_end(timers):
    fired = []
    watchdog = StallWatchdog(fired.append)
    step = {"label": "save a", "expected_s": 10.0}
    watchdog.arm(step)
    (timer,) = timers
    assert timer.interval == 130.0
    assert timer.daemon is True
    assert timer.started is True
    timer.fire()
    timer.fire()
    assert fired == [step]
    watchdog.disarm(step)
    assert timer.cancelled is True


def test_timer_after_end_does_nothing(timers):
    fired = []
    watchdog = StallWatchdog(fired.append)
    step = {"label": "save a", "expected_s": 10.0}
    watchdog.arm(step)
    watchdog.disarm(step)
    timers[0].fire()
    assert fired == []


def test_timer_callback_never_raises(timers):
    def _boom(step):
        raise RuntimeError("callback failed")

    watchdog = StallWatchdog(_boom)
    watchdog.arm({"label": "x", "expected_s": 1.0})
    timers[0].fire()


# --- Series integration ----------------------------------------------------------


def test_advance_threshold_per_day(tmp_path, timers):
    lines: list[str] = []
    records = [_rec("advance", "advance 10", 5.0, days=10, seconds_per_day=0.5)]
    series = _series(tmp_path, records, lines)
    with series, series.scenario("c1"):
        series.on_step_start("advance", "advance 365")
        (timer,) = timers
        assert timer.interval == pytest.approx(stall_threshold(0.5 * 365))
        series.on_step_end(None)
        assert timer.cancelled is True


def test_stall_warns_once_sets_stalled_then_back_to_running(tmp_path, timers):
    lines: list[str] = []
    signals = []
    series = _series(tmp_path, [_rec("save", "save a", 10.0)], lines)
    series._signals.append(
        lambda kind, data: signals.append((kind, data)) if kind == "stalled" else None
    )
    with series, series.scenario("c1"):
        series.on_step_start("save", "save a")
        assert series._step_is_slow() is False
        timers[0].fire()
        timers[0].fire()
        assert _state(tmp_path) == "stalled"
        assert series._step_is_slow() is True
        warnings = [line for line in lines if line.startswith("WARNING")]
        assert warnings == [
            "WARNING: [c1] save a is taking much longer than usual: 2 min so far, usually 10 s"
        ]
        assert signals == [
            (
                "stalled",
                {
                    "scenario": "c1",
                    "kind": "save",
                    "label": "save a",
                    "expected_s": 10.0,
                    "threshold_s": 130.0,
                },
            )
        ]
        log = (tmp_path / "out" / "pilot_log.txt").read_text(encoding="utf-8")
        assert log.count("stall warning:") == 1
        series.on_step_end(None)
        assert _state(tmp_path) == "running"
    assert _state(tmp_path) == "finished"


def test_no_timer_for_unmeasured_step_in_series(tmp_path, timers):
    series = _series(tmp_path, [], [])
    with series, series.scenario("c1"):
        series.on_step_start("save", "save a")
        series.on_step_end(None)
    assert timers == []


def test_series_exit_cancels_pending_timers(tmp_path, timers):
    series = _series(tmp_path, [_rec("save", "save a", 10.0)], [])
    with series, series.scenario("c1"):
        series.on_step_start("save", "save a")
    assert timers[0].cancelled is True
    timers[0].fire()
    assert _state(tmp_path) == "finished"


def test_slow_record_written_to_journal(tmp_path, timers, monkeypatch):
    from tests.test_series import _make_game

    game = _make_game(tmp_path, monkeypatch)
    journal = Journal(tmp_path / "timings.jsonl")
    journal.append(_rec("run", "observe", 10.0))
    series = Series(
        "bench", scenarios=["c1"], output=tmp_path / "out", journal=journal, printer=lambda _l: None
    )
    with series, series.scenario("c1"):
        game._series = series
        series._log = game._log
        game._listeners.append(series)
        original = game._keys.on_enter

        def _slow_enter(cmd: str) -> None:
            timers[-1].fire()
            original(cmd)

        game._keys.on_enter = _slow_enter
        game.run("observe")
        game._keys.on_enter = original
        game.run("observe")
        assert _state(tmp_path) == "running"
    records = [r for r in journal.read() if r.run == series.run and r.kind == "run"]
    assert [r.slow for r in records] == [True, None]
    assert '"slow":true' in journal.path.read_text(encoding="utf-8")


def test_slow_field_round_trip():
    record = _rec("run", "x", 1.0, slow=True)
    assert record.to_dict()["slow"] is True
    assert StepRecord.from_dict(record.to_dict()).slow is True
    assert "slow" not in _rec("run", "x", 1.0).to_dict()
    data = record.to_dict()
    data["slow"] = "yes"
    with pytest.raises(TypeError):
        StepRecord.from_dict(data)
