"""Tests for the turn taken by each launch, with a simulated game."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from puppetking import debug_log, game_queue, guardian, keys, leftovers, timing
from puppetking import game as game_mod
from puppetking.game import Game, GameBusy, PilotError, game_turn
from puppetking.guardian import ProcessId
from puppetking.series import Series
from puppetking.timing import Journal, StepRecord


class FakeProcess:
    pid = 4242
    returncode = None

    def __init__(self) -> None:
        self.ended = False

    def poll(self) -> int | None:
        return 0 if self.ended else None

    def wait(self, timeout=None) -> int:
        self.ended = True
        return 0


class Bench:
    def __init__(self, tmp_path: Path, monkeypatch) -> None:
        self.user_dir = tmp_path / "ck3"
        (self.user_dir / "logs").mkdir(parents=True)
        saves = self.user_dir / "save games"
        saves.mkdir()
        (saves / "start.ck3").write_text("meta_date=1066.9.15\n", encoding="utf-8")
        self.output = tmp_path / "out"
        self.log = self.user_dir / "logs" / "debug.log"
        self.player_plays = False
        self.launched = 0
        self.slept: list[float] = []
        self.on_sleep = lambda: None
        monkeypatch.setenv("CK3_EXE", str(tmp_path / "ck3.exe"))
        monkeypatch.setattr(game_mod, "default_user_dir", lambda: self.user_dir)
        monkeypatch.setattr(game_mod, "is_game_running", lambda: self.player_plays)
        monkeypatch.setattr(game_mod, "is_another_game_running", lambda pid: self.player_plays)
        monkeypatch.setattr(game_mod.time, "sleep", lambda seconds: None)
        monkeypatch.setattr(debug_log.time, "sleep", lambda seconds: None)
        monkeypatch.setattr(keys, "process_window", lambda pid: 202)
        monkeypatch.setattr(game_mod.subprocess, "Popen", self.popen)
        monkeypatch.setattr(game_mod.subprocess, "run", lambda *args, **kwargs: None)
        monkeypatch.setattr(game_queue, "_sleep", self.sleep)
        monkeypatch.setattr(game_queue, "_held", None)
        monkeypatch.setattr(game_queue, "_process_start", lambda pid: 5.0)
        monkeypatch.setattr(game_queue, "CALM_SECONDS", 0.0)
        self.clock = 0.0
        monkeypatch.setattr(game_queue, "_clock", lambda: self.clock)

    def sleep(self, seconds: float) -> None:
        self.clock += seconds
        self.on_sleep()

    def popen(self, *args, **kwargs) -> FakeProcess:
        self.launched += 1
        self.log.write_text("[00:00:00] Setting idler 'In Game'\n", encoding="utf-8")
        return FakeProcess()

    def launch(self, save: str = "start", **options) -> Game:
        return Game.launch(save, output=self.output, background=False, **options)


@pytest.fixture
def bench(tmp_path, monkeypatch) -> Bench:
    return Bench(tmp_path, monkeypatch)


def names() -> list[str]:
    return [entry.what for entry in game_queue.read().entries]


def test_a_launch_has_its_turn_until_the_files_are_back(bench, monkeypatch):
    seen = []
    restore = guardian.Guardian.restore

    def watched(self, *args, **kwargs):
        seen.extend(names())
        return restore(self, *args, **kwargs)

    monkeypatch.setattr(guardian.Guardian, "restore", watched)
    with bench.launch():
        entry = game_queue.read().playing
        assert entry.what.endswith("(save start)") and entry.game.pid == 4242
    assert len(seen) == 1 and seen[0].endswith("(save start)")
    assert names() == []


def test_a_failed_launch_gives_its_turn_back(bench, monkeypatch):
    def refuse(*args, **kwargs):
        raise OSError("no")

    monkeypatch.setattr(game_mod.subprocess, "Popen", refuse)
    with pytest.raises(PilotError, match="failed to launch"):
        bench.launch()
    assert names() == []


def test_a_game_that_could_not_be_closed_keeps_its_turn(bench, monkeypatch):
    game = bench.launch()
    monkeypatch.setattr(game_mod, "is_game_running", lambda: True)
    with pytest.raises(PilotError, match="not restored"):
        game.close()
    assert len(names()) == 1
    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)
    game.close()
    assert names() == []


def test_the_game_of_the_player_is_waited_for(bench, capsys):
    bench.player_plays = True
    bench.on_sleep = lambda: setattr(bench, "player_plays", bench.clock < 60)
    with bench.launch():
        assert bench.clock >= 60
    assert "probably by the player" in capsys.readouterr().err


def test_without_a_wait_the_launch_is_refused_at_once(bench):
    bench.player_plays = True
    with pytest.raises(GameBusy, match="already running.*nothing was launched") as caught:
        bench.launch(wait=0)
    assert caught.value.queue["opened_by_the_player"] is True
    assert bench.launched == 0 and bench.clock == 0
    assert not bench.output.exists()


def test_the_wait_has_an_end(bench):
    bench.player_plays = True
    with pytest.raises(GameBusy, match="not free after 10 min"):
        bench.launch(wait=600)
    assert bench.clock == pytest.approx(600)


@pytest.mark.parametrize("save", ["missing", "autosave"])
def test_a_missing_save_is_said_before_the_wait(bench, save):
    bench.player_plays = True
    with pytest.raises(PilotError) as caught:
        bench.launch(save, wait=30)
    # An autosave can be missing for a moment, while the game that runs writes it.
    assert isinstance(caught.value, GameBusy) == (save == "autosave")
    assert bench.clock == (30 if save == "autosave" else 0)
    assert names() == []


def left_behind(user_dir: Path, session_runs: bool) -> leftovers.Leftover:
    session = ProcessId(77 if session_runs else 76, 1.0)
    record = leftovers.Record(Path("record"), "id", Path("backup"), str(user_dir), session)
    return leftovers.Leftover(Path("record"), "not put back", record, ProcessId(77, 1.0))


@pytest.mark.parametrize("session_runs", [True, False])
def test_the_files_of_a_killed_run_are_waited_for(bench, monkeypatch, session_runs):
    left = [left_behind(bench.user_dir, session_runs)]
    found = leftovers.Found(left, [])
    monkeypatch.setattr(leftovers, "find", lambda user_dir=None: found)
    monkeypatch.setattr(game_mod, "refuse_leftovers", lambda user_dir: None)
    bench.on_sleep = lambda: left.clear() if bench.clock > 20 else None
    with bench.launch():
        assert bench.clock > 20


def test_files_of_another_user_folder(tmp_path, monkeypatch):
    left = [left_behind(tmp_path / "copy", True)]
    monkeypatch.setattr(leftovers, "find", lambda user_dir=None: leftovers.Found(left, []))
    assert game_mod.being_put_back(tmp_path / "ck3") is None  # that program is still working
    left[:] = [left_behind(tmp_path / "copy", False)]
    # The process that puts them back gives up if a game starts.
    assert "process 77 looks after them" in game_mod.being_put_back(tmp_path / "ck3")
    assert "process 77 looks after them" in game_mod.being_put_back()


def test_files_that_nobody_puts_back_are_said_before_the_wait(bench, monkeypatch):
    left = [leftovers.Leftover(Path("record"), "not put back")]
    monkeypatch.setattr(leftovers, "find", lambda user_dir=None: leftovers.Found(left, []))
    bench.player_plays = True
    with pytest.raises(PilotError, match="not put back"):
        bench.launch()
    assert bench.clock == 0


def test_several_launches_can_keep_the_game(bench):
    with game_turn("night runs"):
        for number in range(2):
            with bench.launch():
                assert names() == ["night runs"]
            assert names() == ["night runs"], number
    assert names() == [] and bench.launched == 2


def test_the_others_see_how_long_a_series_takes(bench, tmp_path):
    journal = Journal(tmp_path / "timings.jsonl")
    for kind, scenario, seconds in (("scenario", "a", 60.0), ("series", None, 90.0)):
        journal.append(
            StepRecord(
                id=0,
                parent=None,
                at=timing._now().isoformat(timespec="seconds"),
                kind=kind,
                label=kind,
                seconds=seconds,
                ok=True,
                pk="0",
                series="bench",
                run="r1",
                scenario=scenario,
                outcome="passed",
            )
        )
    said = []
    with Series("bench", scenarios=["a"], journal=journal, printer=said.append) as series:
        with series.scenario("a"), bench.launch(series=series):
            assert game_queue.read().playing.expected == 60.0
        with bench.launch(series=series):
            assert game_queue.read().playing.expected == 90.0
        series._one_launch = True
        with series.scenario("a"), bench.launch(series=series):
            assert game_queue.read().playing.expected == 90.0


def test_the_wait_is_left_out_of_the_journal(bench, tmp_path, monkeypatch):
    monkeypatch.setattr(timing, "_clock", lambda: bench.clock)
    bench.player_plays = True
    bench.on_sleep = lambda: setattr(bench, "player_plays", bench.clock < 600)
    said = []
    path = tmp_path / "timings.jsonl"
    with Series("bench", journal=path, printer=said.append) as series:
        with series.scenario("a"), bench.launch(series=series):
            bench.clock += 50
    seconds = {r.kind: r.seconds for r in Journal(path).read() if r.id == 0}
    assert seconds == {"scenario": pytest.approx(50), "series": pytest.approx(50)}
    assert any("probably by the player" in line for line in said)


def test_settings_changed_by_the_game_of_the_player_are_kept(bench):
    settings = bench.user_dir / "pdx_settings.txt"
    settings.write_text("before", encoding="utf-8")
    with bench.launch():
        settings.write_text("changed by the first run", encoding="utf-8")
    assert settings.read_text(encoding="utf-8") == "before"

    def the_player_quits() -> None:
        if bench.player_plays and bench.clock > 60:
            settings.write_text("changed by the player", encoding="utf-8")
            bench.player_plays = False

    bench.player_plays, bench.on_sleep = True, the_player_quits
    game = bench.launch()
    settings.write_text("changed by the second run", encoding="utf-8")
    report = game.close()
    assert settings.read_text(encoding="utf-8") == "changed by the player"
    assert not report.anomalies


def test_the_queue_of_the_error_is_plain_data(bench):
    game_queue.reserve()
    with pytest.raises(GameBusy) as caught:
        bench.launch(wait=0)
    assert json.loads(json.dumps(caught.value.queue))["reserved_by_the_player"]["id"] == 1
