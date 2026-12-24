"""Offline unit tests for Series, scenarios, and Game timing journal integration."""

from __future__ import annotations

import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import puppetking
from puppetking import debug_log as debug_log_mod
from puppetking import game as game_mod
from puppetking import keys as keys_mod
from puppetking import timing
from puppetking.debug_log import DebugLog
from puppetking.game import Game
from puppetking.guardian import Guardian
from puppetking.series import Series
from puppetking.timing import Journal

_FIXED_NOW = datetime(2026, 12, 17, 10, 0, 5, tzinfo=timezone(timedelta(hours=1)))
_FIXED_AT = _FIXED_NOW.isoformat(timespec="seconds")


def _patch_clocks(monkeypatch, values) -> None:
    ticks = iter(values)
    monkeypatch.setattr(timing, "_clock", lambda: next(ticks))
    monkeypatch.setattr(timing, "_now", lambda: _FIXED_NOW)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class _FakeRunningProcess:
    def __init__(self, pid: int = 1234) -> None:
        self.pid = pid
        self.returncode: int | None = None

    def poll(self) -> int | None:
        return self.returncode

    def wait(self, timeout: float | None = None) -> int:
        self.returncode = 0
        return 0


class _FakeConsoleInput:
    def __init__(self, on_enter) -> None:
        self.on_enter = on_enter
        self._buffer = ""

    def key(self, sc: int) -> None:
        if sc == game_mod.keys.SC_ENTER:
            self.on_enter(self._buffer)
            self._buffer = ""

    def text(self, s: str) -> None:
        self._buffer += s


def _make_game(tmp_path: Path, monkeypatch) -> Game:
    user_dir = tmp_path / "ck3"
    hist = user_dir / "console_history.txt"
    _write(hist, "init\n")
    mtime = [hist.stat().st_mtime_ns]
    debug_log_path = tmp_path / "debug.log"
    _write(debug_log_path, "")
    monkeypatch.setattr(game_mod.time, "sleep", lambda _: None)
    guardian = Guardian(user_dir, tmp_path / "backups")
    game = Game(
        _FakeRunningProcess(),
        DebugLog(debug_log_path),
        guardian,
        tmp_path / "out",
        "1066.9.15",
    )

    def _on_enter(cmd: str) -> None:
        with hist.open("a", encoding="utf-8") as f:
            f.write(f"{cmd}\n")
        mtime[0] += 1_000_000_000
        os.utime(hist, ns=(mtime[0], mtime[0]))

    game._keys = _FakeConsoleInput(_on_enter)
    return game


def test_series_run_id_set_on_enter(tmp_path, monkeypatch):
    _patch_clocks(monkeypatch, [0.0, 5.0])
    series = Series(
        "bench-c1",
        scenarios=["c1-1066", "c1-1178"],
        journal=tmp_path / "timings.jsonl",
    )
    assert series.run is None
    assert series.scenarios == ("c1-1066", "c1-1178")

    with series as entered:
        assert entered is series
        assert series.run == "20261217-100005"

    assert series.run == "20261217-100005"


def test_series_scenario_passed_writes_scenario_then_series_records(tmp_path, monkeypatch):
    _patch_clocks(monkeypatch, [10.0, 12.0, 17.5, 25.0])
    journal_path = tmp_path / "timings.jsonl"

    with Series("bench-c1", scenarios=["other"], journal=journal_path) as series:
        with series.scenario("c1-1066"):
            assert series.current_scenario == "c1-1066"
        assert series.current_scenario is None
        mid_records = series.journal.read()
        assert len(mid_records) == 1
        assert mid_records[0].kind == "scenario"

    records = Journal(journal_path).read()
    assert len(records) == 2
    scen_rec, series_rec = records

    assert scen_rec.id == 0
    assert scen_rec.parent is None
    assert scen_rec.at == _FIXED_AT
    assert scen_rec.kind == "scenario"
    assert scen_rec.label == "c1-1066"
    assert scen_rec.scenario == "c1-1066"
    assert scen_rec.series == "bench-c1"
    assert scen_rec.run == "20261217-100005"
    assert scen_rec.outcome == "passed"
    assert scen_rec.ok is True
    assert scen_rec.seconds == 5.5
    assert scen_rec.pk == timing.pk_version()

    assert series_rec.id == 0
    assert series_rec.parent is None
    assert series_rec.at == _FIXED_AT
    assert series_rec.kind == "series"
    assert series_rec.label == "bench-c1"
    assert series_rec.scenario is None
    assert series_rec.series == "bench-c1"
    assert series_rec.run == "20261217-100005"
    assert series_rec.outcome == "passed"
    assert series_rec.ok is True
    assert series_rec.seconds == 15.0
    assert series_rec.pk == timing.pk_version()


def test_series_scenario_value_error_marks_failed_and_reraises(tmp_path, monkeypatch):
    _patch_clocks(monkeypatch, [0.0, 1.0, 4.0, 6.0])
    journal_path = tmp_path / "timings.jsonl"
    boom = ValueError("scenario failure")

    with (
        pytest.raises(ValueError) as exc_info,
        Series("bench-c1", journal=journal_path) as series,
        series.scenario("c1-1066"),
    ):
        raise boom

    assert exc_info.value is boom
    records = Journal(journal_path).read()
    assert len(records) == 2
    scen_rec, series_rec = records
    assert scen_rec.kind == "scenario"
    assert scen_rec.outcome == "failed"
    assert scen_rec.ok is False
    assert scen_rec.seconds == 3.0
    assert series_rec.kind == "series"
    assert series_rec.outcome == "failed"
    assert series_rec.ok is False
    assert series_rec.seconds == 6.0


def test_series_scenario_keyboard_interrupt_marks_interrupted(tmp_path, monkeypatch):
    _patch_clocks(monkeypatch, [0.0, 1.0, 2.5, 3.0])
    journal_path = tmp_path / "timings.jsonl"
    interrupt = KeyboardInterrupt()

    with (
        pytest.raises(KeyboardInterrupt) as exc_info,
        Series("bench-c1", journal=journal_path) as series,
        series.scenario("c1-1066"),
    ):
        raise interrupt

    assert exc_info.value is interrupt
    records = Journal(journal_path).read()
    assert len(records) == 2
    scen_rec, series_rec = records
    assert scen_rec.kind == "scenario"
    assert scen_rec.outcome == "interrupted"
    assert scen_rec.ok is False
    assert series_rec.kind == "series"
    assert series_rec.outcome == "interrupted"
    assert series_rec.ok is False


def test_series_nested_scenario_raises_and_preserves_outer(tmp_path, monkeypatch):
    _patch_clocks(monkeypatch, [0.0, 1.0, 5.0, 6.0])
    journal_path = tmp_path / "timings.jsonl"

    with Series("bench-c1", journal=journal_path) as series, series.scenario("outer"):
        with pytest.raises(RuntimeError, match="nested scenarios"), series.scenario("inner"):
            pass
        assert series.current_scenario == "outer"

    records = Journal(journal_path).read()
    assert [(r.kind, r.label, r.outcome) for r in records] == [
        ("scenario", "outer", "passed"),
        ("series", "bench-c1", "passed"),
    ]


def test_series_lifecycle_errors(tmp_path, monkeypatch):
    _patch_clocks(monkeypatch, [0.0, 1.0])
    series = Series("bench-c1", journal=tmp_path / "timings.jsonl")

    with pytest.raises(RuntimeError, match="with Series"), series.scenario("s1"):
        pass

    with series, pytest.raises(RuntimeError, match="already started"), series:
        pass

    with pytest.raises(RuntimeError, match="already finished"), series:
        pass

    with pytest.raises(RuntimeError, match="with Series"), series.scenario("s1"):
        pass


_BAD_NAMES = [
    r"C:\Users\x",
    "c:/x",
    "/home/x",
    r"\\server\share",
    r"  C:\x",
    "",
    "   ",
    "a\nb",
]


@pytest.mark.parametrize("bad", _BAD_NAMES)
def test_series_rejects_bad_names_without_leaking_value(tmp_path, monkeypatch, bad):
    _patch_clocks(monkeypatch, [0.0, 1.0])
    journal_path = tmp_path / "timings.jsonl"

    with pytest.raises(ValueError) as exc_series:
        Series(bad, journal=journal_path)
    if bad:
        assert bad not in str(exc_series.value)

    with pytest.raises(ValueError) as exc_list:
        Series("bench-c1", scenarios=[bad], journal=journal_path)
    if bad:
        assert bad not in str(exc_list.value)

    with Series("bench-c1", journal=journal_path) as series:
        with pytest.raises(ValueError) as exc_scen, series.scenario(bad):
            pass
        if bad:
            assert bad not in str(exc_scen.value)


def test_series_accepts_valid_names_and_rejects_string_scenarios(tmp_path, monkeypatch):
    _patch_clocks(monkeypatch, [0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0])
    journal_path = tmp_path / "timings.jsonl"
    valid = ["c1-1066", "bench c1 / patch 1.18", "éclair"]

    with Series("éclair", scenarios=valid, journal=journal_path) as series:
        assert series.scenarios == tuple(valid)
        for name in valid:
            with series.scenario(name):
                assert series.current_scenario == name

    with pytest.raises(TypeError, match="not a string"):
        Series("bench-c1", scenarios="abc", journal=journal_path)


def test_series_write_error_logged_once_without_secret(tmp_path, monkeypatch):
    _patch_clocks(monkeypatch, [0.0, 1.0, 2.0, 3.0, 4.0, 5.0])
    journal = Journal(tmp_path / "timings.jsonl")

    def _fail_append(_record) -> None:
        raise OSError(r"disk full C:\secret")

    monkeypatch.setattr(journal, "append", _fail_append)
    out = tmp_path / "out"

    with Series("bench-c1", output=out, journal=journal) as series:
        with series.scenario("s1"):
            pass
        with series.scenario("s2"):
            pass

    lines = (out / "pilot_log.txt").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    assert re.fullmatch(
        r"\[\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\] timing journal write error: OSError",
        lines[0],
    )
    assert "secret" not in lines[0]


def test_game_attached_to_series_writes_step_records_immediately(tmp_path, monkeypatch):
    _patch_clocks(monkeypatch, [0.0, 1.0, 2.0, 4.0, 5.0, 6.0, 8.5, 10.0])
    journal_path = tmp_path / "timings.jsonl"
    game = _make_game(tmp_path, monkeypatch)

    with Series("bench-c1", journal=journal_path) as series:
        game._series = series
        series._log = game._log

        with series.scenario("c1-1066"):
            game.run("x")
            in_scenario = Journal(journal_path).read()
            assert len(in_scenario) == 1
            run_rec = in_scenario[0]
            assert run_rec.kind == "run"
            assert run_rec.label == "x"
            assert run_rec.series == "bench-c1"
            assert run_rec.run == "20261217-100005"
            assert run_rec.scenario == "c1-1066"
            assert run_rec.seconds == 2.0
            assert game.timings == (run_rec,)

        game.run("y")

    records = Journal(journal_path).read()
    assert [(r.kind, r.label, r.series, r.run, r.scenario) for r in records] == [
        ("run", "x", "bench-c1", "20261217-100005", "c1-1066"),
        ("scenario", "c1-1066", "bench-c1", "20261217-100005", "c1-1066"),
        ("run", "y", "bench-c1", "20261217-100005", None),
        ("series", "bench-c1", "bench-c1", "20261217-100005", None),
    ]
    assert game.timings[1].scenario is None
    assert game.timings[1].series == "bench-c1"
    assert game.timings[1].run == "20261217-100005"


def test_game_launch_with_series_parameter(tmp_path, monkeypatch):
    user_dir = tmp_path / "ck3"
    _write(user_dir / "save games" / "my_save.ck3", "meta_date=1066.9.15\n")
    debug_log_path = user_dir / "logs" / "debug.log"
    output = (tmp_path / "out").resolve()
    journal_path = tmp_path / "timings.jsonl"

    monkeypatch.setattr(game_mod, "default_user_dir", lambda: user_dir)
    monkeypatch.setenv("CK3_EXE", str(tmp_path / "fake_ck3.exe"))
    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)
    monkeypatch.setattr(game_mod.time, "sleep", lambda _: None)
    monkeypatch.setattr(keys_mod, "process_window", lambda pid: 202)

    sleep_calls = {"n": 0}

    def _fake_log_sleep(_) -> None:
        sleep_calls["n"] += 1
        if sleep_calls["n"] == 1:
            with debug_log_path.open("a", encoding="utf-8") as f:
                f.write("[00:00:01] Setting idler 'In Game'\n")

    monkeypatch.setattr(debug_log_mod.time, "sleep", _fake_log_sleep)

    def _fake_popen(*args, **kwargs):
        _write(debug_log_path, "[00:00:00] startup\n")
        return _FakeRunningProcess(pid=4242)

    monkeypatch.setattr(game_mod.subprocess, "Popen", _fake_popen)
    monkeypatch.setattr(
        game_mod.subprocess,
        "run",
        lambda *a, **kw: type("R", (), {"stdout": "", "returncode": 0})(),
    )
    _patch_clocks(monkeypatch, [0.0, 1.0, 2.0, 2.5, 6.0, 6.0, 14.0, 15.0, 17.0, 18.0, 20.0])

    with (
        Series("bench-c1", journal=journal_path) as series,
        series.scenario("c1-1066"),
        Game.launch("my_save", output=output, background=False, series=series) as game,
    ):
        assert game._series is series
        assert series._log == game._log

    records = Journal(journal_path).read()
    assert [(r.id, r.kind, r.series, r.run, r.scenario, r.outcome) for r in records] == [
        (1, "launch", "bench-c1", "20261217-100005", "c1-1066", None),
        (2, "load", "bench-c1", "20261217-100005", "c1-1066", None),
        (3, "close", "bench-c1", "20261217-100005", "c1-1066", None),
        (0, "scenario", "bench-c1", "20261217-100005", "c1-1066", "passed"),
        (0, "series", "bench-c1", "20261217-100005", None, "passed"),
    ]


def test_game_without_series_writes_no_journal(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    _patch_clocks(monkeypatch, [0.0, 1.5])
    game = _make_game(tmp_path, monkeypatch)

    game.run("x")

    assert not timing.default_path().exists()
    assert len(game.timings) == 1
    rec = game.timings[0]
    assert rec.series is None
    assert rec.run is None
    assert rec.scenario is None


def test_game_write_error_logs_once_to_game_pilot_log(tmp_path, monkeypatch):
    _patch_clocks(monkeypatch, [0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0])
    journal = Journal(tmp_path / "timings.jsonl")

    def _fail_append(_record) -> None:
        raise OSError(r"disk full C:\private\timings.jsonl")

    monkeypatch.setattr(journal, "append", _fail_append)
    game = _make_game(tmp_path, monkeypatch)

    with Series("bench-c1", journal=journal) as series:
        game._series = series
        series._log = game._log
        with series.scenario("s1"):
            game.run("x")
            game.run("y")

    assert len(game.timings) == 2
    lines = (game.output / "pilot_log.txt").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    assert "timing journal write error: OSError" in lines[0]
    assert "private" not in lines[0]


def test_series_exported_from_package():
    from puppetking import Series as ExportedSeries

    assert ExportedSeries is Series
    assert "Series" in puppetking.__all__


def test_untimed_step_labels_commands_but_writes_no_record(tmp_path, monkeypatch):
    _patch_clocks(monkeypatch, [0.0, 1.0, 2.0, 3.0, 4.0, 5.0])
    game = _make_game(tmp_path, monkeypatch)
    with game._step("tests/test_a.py::test_x", timed=False), game.step("author step"):
        game.run("x")
    assert [entry.step_path for entry in game.history][-1] == (
        "tests/test_a.py::test_x",
        "author step",
    )
    assert [(r.kind, r.label, r.parent) for r in game.timings] == [
        ("run", "x", 1),
        ("step", "author step", None),
    ]
