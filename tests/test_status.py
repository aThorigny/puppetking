"""Offline unit tests for status.json, progress lines and the status command."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import puppetking
from puppetking import __main__ as cli
from puppetking import status as status_mod
from puppetking import timing
from puppetking.series import Series
from puppetking.status import format_status, read_status, write_status
from puppetking.timing import Journal, StepRecord

_NOW = datetime(2026, 12, 17, 10, 0, 5, tzinfo=timezone(timedelta(hours=1)))


class _Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


@pytest.fixture
def clock(monkeypatch) -> _Clock:
    c = _Clock()
    monkeypatch.setattr(timing, "_clock", c)
    monkeypatch.setattr(timing, "_now", lambda: _NOW)
    monkeypatch.setattr(status_mod, "current_process_start", lambda: 111.0)
    return c


def _scenario_rec(name: str, seconds: float, run: str = "old") -> StepRecord:
    return StepRecord(
        id=0,
        parent=None,
        at="2026-12-16T10:00:00+01:00",
        kind="scenario",
        label=name,
        seconds=seconds,
        ok=True,
        pk="0.2.0",
        series="bench",
        run=run,
        scenario=name,
        outcome="passed",
    )


def _step_rec(**fields) -> StepRecord:
    base = {
        "id": 1,
        "parent": None,
        "at": "2026-12-16T10:00:00+01:00",
        "kind": "advance",
        "label": "advance 10",
        "seconds": 5.0,
        "ok": True,
        "pk": "0.2.0",
        "series": "bench",
        "run": "old",
        "scenario": "c1",
        "days": 10,
        "seconds_per_day": 0.5,
    }
    base.update(fields)
    return StepRecord(**base)


def _journal(tmp_path: Path, records=()) -> Journal:
    journal = Journal(tmp_path / "timings.jsonl")
    for record in records:
        journal.append(record)
    return journal


def _status(folder: Path) -> dict:
    return json.loads((folder / "status.json").read_text(encoding="utf-8"))


# --- write_status ----------------------------------------------------------------


def test_write_status_uses_temp_file_and_rename(tmp_path, monkeypatch):
    calls = []
    real_replace = os.replace

    def _spy(src, dst):
        calls.append((Path(src), Path(dst)))
        real_replace(src, dst)

    monkeypatch.setattr(status_mod.os, "replace", _spy)
    assert write_status(tmp_path, {"v": 1, "state": "running", "series": "Château"}) is True
    ((src, dst),) = calls
    assert src.parent == tmp_path
    assert src.name.startswith("status.") and src.name.endswith(".tmp")
    assert dst == tmp_path / "status.json"
    assert _status(tmp_path)["series"] == "Château"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["status.json"]


def test_write_status_retries_then_succeeds(tmp_path, monkeypatch):
    sleeps = []
    attempts = {"n": 0}
    real_replace = os.replace

    def _flaky(src, dst):
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise PermissionError("held open by a reader")
        real_replace(src, dst)

    monkeypatch.setattr(status_mod.os, "replace", _flaky)
    monkeypatch.setattr(status_mod, "_sleep", sleeps.append)
    assert write_status(tmp_path, {"v": 1}) is True
    assert attempts["n"] == 3
    assert sleeps == [status_mod.REPLACE_DELAY] * 2


def test_write_status_skips_after_retries_and_logs_one_line(tmp_path, monkeypatch):
    sleeps = []

    def _locked(src, dst):
        raise PermissionError(f"cannot replace {dst}")

    monkeypatch.setattr(status_mod.os, "replace", _locked)
    monkeypatch.setattr(status_mod, "_sleep", sleeps.append)
    assert write_status(tmp_path, {"v": 1}) is False
    assert len(sleeps) == status_mod.REPLACE_RETRIES - 1
    assert sum(sleeps) == pytest.approx(0.8)
    log = (tmp_path / "pilot_log.txt").read_text(encoding="utf-8")
    assert log.count("\n") == 1
    assert "status.json update skipped: PermissionError" in log
    assert str(tmp_path) not in log
    assert not (tmp_path / "status.json").exists()
    assert [p.name for p in tmp_path.iterdir()] == ["pilot_log.txt"]


# --- Series progress -----------------------------------------------------------


def test_status_at_each_stage(tmp_path, clock):
    out = tmp_path / "out"
    journal = _journal(tmp_path, [_scenario_rec("c1", 100), _scenario_rec("c2", 200)])
    lines: list[str] = []
    series = Series(
        "bench",
        scenarios=["c1", "c2"],
        output=out,
        journal=journal,
        printer=lines.append,
        milestones=(50,),
    )
    with series:
        first = _status(out)
        assert first["v"] == 1
        assert first["state"] == "running"
        assert first["series"] == "bench"
        assert first["run"] == "20261217-100005"
        assert first["pid"] == os.getpid()
        assert first["pid_started"] == 111.0
        assert first["scenario"] is None
        assert first["remaining"] == 2
        assert first["eta_s"] == 300
        assert first["eta_basis"] == "median of 1 run, rough"
        assert lines == ["[bench] estimated duration: about 5 min"]  # milestones on

        with series.scenario("c1"):
            clock.t = 40.0
            in_c1 = _status(out)
            assert in_c1["scenario"] == {"name": "c1", "index": 1, "total": 2}
            assert in_c1["remaining"] == 1
            series.on_step_start("advance", "advance 30")
            step = _status(out)["step"]
            assert step["kind"] == "advance"
            assert step["label"] == "advance 30"
            assert step["started"] == _NOW.isoformat(timespec="seconds")
            assert step["expected_s"] is None
            assert _status(out)["eta_s"] == 260
            assert lines[-1] == "[1/2 c1] advance 30 days - about 4 min left"
            series.on_step_end(None)
            assert _status(out)["step"] is None
            clock.t = 150.0
        after_c1 = _status(out)
        assert after_c1["done"] == 1
        assert after_c1["scenario"] is None
        assert after_c1["eta_s"] == 200

        with pytest.raises(ValueError), series.scenario("c2"):
            raise ValueError("boom")
        assert _status(out)["failed"] == 1
    final = _status(out)
    assert final["state"] == "finished"
    assert final["done"] == 1
    assert final["failed"] == 1
    assert final["remaining"] == 0
    assert final["eta_s"] == 0


def test_status_failed_when_series_raises(tmp_path, clock):
    out = tmp_path / "out"
    with pytest.raises(RuntimeError), Series("bench", output=out, journal=_journal(tmp_path)):
        raise RuntimeError("crash")
    data = _status(out)
    assert data["state"] == "failed"
    assert data["eta_s"] is None


def test_status_interrupted_on_ctrl_c(tmp_path, clock):
    out = tmp_path / "out"
    series = Series("bench", scenarios=["c1"], output=out, journal=_journal(tmp_path))
    with pytest.raises(KeyboardInterrupt), series, series.scenario("c1"):
        raise KeyboardInterrupt
    data = _status(out)
    assert data["state"] == "interrupted"
    assert data["remaining"] == 1


def test_eta_without_measurements_is_null(tmp_path, clock):
    out = tmp_path / "out"
    lines: list[str] = []
    series = Series(
        "bench", scenarios=["c1"], output=out, journal=_journal(tmp_path), printer=lines.append
    )
    with series, series.scenario("c1"):
        series.on_step_start("run", "observe")
        data = _status(out)
        assert data["eta_s"] is None
        assert data["eta_basis"] is None
    assert lines[0].startswith(
        "[bench] estimated duration: no estimate for bench (never measured). "
        "Progress milestones are off"
    )
    assert lines[1:] == ["[1/1 c1] observe"]


def test_eta_lower_bound_and_expected_step(tmp_path, clock):
    records = [_scenario_rec("c1", 60, run=f"r{i}") for i in range(3)]
    records.append(_step_rec())
    out = tmp_path / "out"
    series = Series(
        "bench",
        scenarios=["c1", "new"],
        output=out,
        journal=_journal(tmp_path, records),
        printer=lambda _line: None,
    )
    with series, series.scenario("c1"):
        series.on_step_start("advance", "advance 30")
        data = _status(out)
        assert data["step"]["expected_s"] == 15.0
        assert data["eta_s"] == 60
        assert data["eta_basis"] == "median of 3 runs, lower bound"


def test_scenarios_default_to_last_run(tmp_path, clock):
    out = tmp_path / "out"
    journal = _journal(tmp_path, [_scenario_rec("a", 10), _scenario_rec("b", 20)])
    with Series("bench", output=out, journal=journal, printer=lambda _l: None) as series:
        assert _status(out)["remaining"] == 2
        assert series._planned == ("a", "b")


def test_no_output_means_no_file_but_lines_are_printed(tmp_path, clock, monkeypatch):
    monkeypatch.chdir(tmp_path)
    lines: list[str] = []
    series = Series("bench", scenarios=["c1"], journal=_journal(tmp_path), printer=lines.append)
    with series, series.scenario("c1"):
        series.on_step_start("save", "save x")
    assert not list(tmp_path.rglob("status.json"))
    assert lines[-1] == "[1/1 c1] save x"


def test_status_never_fails_the_series(tmp_path, clock, monkeypatch):
    out = tmp_path / "out"

    def _broken_printer(_line):
        raise OSError("console gone")

    monkeypatch.setattr(status_mod.os, "replace", lambda *a: (_ for _ in ()).throw(OSError()))
    monkeypatch.setattr(status_mod, "_sleep", lambda _s: None)
    series = Series(
        "bench", scenarios=["c1"], output=out, journal=_journal(tmp_path), printer=_broken_printer
    )
    with series, series.scenario("c1"):
        series.on_step_start("run", "x")
        series.on_step_end(None)
    log = (out / "pilot_log.txt").read_text(encoding="utf-8")
    assert "series progress error: OSError" in log
    assert "status.json update skipped" in log


def test_status_has_no_full_path(tmp_path, clock):
    out = tmp_path / "out"
    series = Series("bench", scenarios=["c1"], output=out, journal=_journal(tmp_path))
    with series, series.scenario("c1"):
        series.on_step_start("save", "save my_save")
        text = (out / "status.json").read_text(encoding="utf-8")
    assert str(tmp_path) not in text
    assert str(Path.home()) not in text


def test_game_launch_registers_series_as_listener():
    source = Path(puppetking.__file__).with_name("game.py").read_text(encoding="utf-8")
    assert "game._listeners.append(series)" in source


# --- read_status and stale detection -------------------------------------------


def _write_raw(folder: Path, **fields) -> None:
    data = {"v": 1, "series": "bench", "run": "r1", "state": "running", "pid": 4242}
    data.update(fields)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "status.json").write_text(json.dumps(data), encoding="utf-8")


def test_read_status_alive(tmp_path, monkeypatch):
    _write_raw(tmp_path, pid_started=500.0)
    monkeypatch.setattr(status_mod, "_process_start", lambda pid: 500.0)
    assert read_status(tmp_path)["stale"] is False


def test_read_status_dead_pid_is_stale(tmp_path, monkeypatch):
    _write_raw(tmp_path, pid_started=500.0)
    monkeypatch.setattr(status_mod, "_process_start", lambda pid: None)
    assert read_status(tmp_path)["stale"] is True


def test_read_status_reused_pid_is_stale(tmp_path, monkeypatch):
    _write_raw(tmp_path, pid_started=500.0)
    monkeypatch.setattr(status_mod, "_process_start", lambda pid: 900.0)
    assert read_status(tmp_path)["stale"] is True


def test_read_status_finished_is_never_stale(tmp_path, monkeypatch):
    _write_raw(tmp_path, state="finished", pid_started=500.0)
    monkeypatch.setattr(status_mod, "_process_start", lambda pid: None)
    assert read_status(tmp_path)["stale"] is False


def test_read_status_missing_or_broken(tmp_path):
    assert read_status(tmp_path) is None
    (tmp_path / "status.json").write_text("{half", encoding="utf-8")
    assert read_status(tmp_path) is None


def test_current_process_is_alive():
    if os.name != "nt" and not Path("/proc/self/stat").exists():
        pytest.skip("no process start time on this platform")
    start = status_mod._process_start(os.getpid())
    assert start is not None
    assert status_mod._process_start(os.getpid()) == start


def test_read_status_exported_from_package():
    assert puppetking.read_status is read_status


# --- status command ------------------------------------------------------------


def test_status_command_output(tmp_path, monkeypatch):
    _write_raw(
        tmp_path,
        pid_started=500.0,
        scenario={"name": "c1-1178", "index": 2, "total": 5},
        step={"kind": "advance", "label": "advance 365", "started": "10:00", "expected_s": 660},
        done=1,
        failed=0,
        remaining=3,
        eta_s=660,
        eta_basis="median of 5 runs",
    )
    monkeypatch.setattr(status_mod, "_process_start", lambda pid: None)
    out = io.StringIO()
    assert cli.run_status(str(tmp_path), out=out) == 0
    assert out.getvalue().splitlines() == [
        "series: bench (run r1): running",
        "scenario: 2/5 c1-1178",
        "step: advance 365 (started 10:00, usually 11 min)",
        "done: 1, failed: 0, remaining: 3",
        "time left: about 11 min (median of 5 runs)",
        "stale: the run is no longer alive",
    ]


def test_status_command_without_file(tmp_path):
    err = io.StringIO()
    assert cli.run_status(str(tmp_path), out=io.StringIO(), err=err) == 1
    assert "no readable status.json" in err.getvalue()


def test_status_command_on_cp1252_console(tmp_path, monkeypatch):
    _write_raw(tmp_path, state="finished", scenario={"name": "Château ✓", "index": 1})
    raw = io.BytesIO()
    console = io.TextIOWrapper(raw, encoding="cp1252", errors="strict")
    monkeypatch.setattr(cli.sys, "stdout", console)
    assert cli.main(["status", str(tmp_path)]) == 0
    console.flush()
    assert "Château ?".encode("cp1252") in raw.getvalue()


def test_format_status_unknown_time_left():
    lines = format_status({"series": "s", "run": "r", "state": "running", "done": 0})
    assert "time left: unknown" in lines


def test_steps_after_the_series_ended_are_ignored(tmp_path, clock):
    lines: list[str] = []
    out = tmp_path / "out"
    with Series("bench", output=out, journal=_journal(tmp_path), printer=lines.append) as series:
        pass
    before = (out / "status.json").read_text(encoding="utf-8")
    count = len(lines)
    series.on_step_start("close", "close")
    series.on_step_end(None)
    assert len(lines) == count
    assert (out / "status.json").read_text(encoding="utf-8") == before
    assert _status(out)["state"] == "finished"


@pytest.mark.skipif(os.name != "nt", reason="only Windows says when a process ended")
def test_process_end_is_the_time_of_the_exit():
    before = time.time()
    process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(0.5)"])  # noqa: S603
    process.wait(60)
    after = time.time()
    time.sleep(0.5)
    ended = status_mod.process_end(process)
    assert before < ended <= after + 0.1


def test_process_end_is_unknown_while_the_process_runs():
    running = type("Running", (), {"poll": lambda self: None})()
    assert status_mod.process_end(running) is None
    assert status_mod.process_end(type("Fake", (), {"poll": lambda self: 0})()) is None
