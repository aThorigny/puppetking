"""Tests for experiments with one launch per run (fake game, no CK3)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from experiment_game import FakeGame, read_gold

from puppetking import experiment as exp
from puppetking.experiment_stats import CLEAR


class LaunchedGame(FakeGame):
    """Fake game with a guardian folder that ``close`` removes."""

    def __init__(self, output: Path, *, gold: float, mods: str | None, seed: int) -> None:
        super().__init__(output, seed=seed)
        self.reload()
        self.calls.clear()
        self.gold += gold
        self._mods_hash = mods
        self.closed = 0
        self.anomalies: list[str] = []
        self.close_error: Exception | None = None
        backup = output / "_guardian_backup"
        backup.mkdir(parents=True)
        (backup / "snapshot.json").write_text("{}", encoding="utf-8")
        self.guardian = SimpleNamespace(backup_dir=backup)

    def close(self) -> SimpleNamespace:
        self.closed += 1
        if self.close_error is not None:
            raise self.close_error
        if not self.anomalies:
            (self.guardian.backup_dir / "snapshot.json").unlink()
            self.guardian.backup_dir.rmdir()
        return SimpleNamespace(anomalies=self.anomalies)


class Launcher:
    def __init__(self) -> None:
        self.games: list[LaunchedGame] = []
        self.change = lambda game: None

    def __call__(self, gold: float, mods: str | None = None):
        def launch(folder: Path) -> LaunchedGame:
            assert all(game.closed for game in self.games), "one game at a time"
            game = LaunchedGame(folder, gold=gold, mods=mods, seed=len(self.games))
            self.games.append(game)
            self.change(game)
            return game

        return launch


@pytest.fixture
def launcher() -> Launcher:
    return Launcher()


@pytest.fixture
def run(tmp_path: Path, launcher: Launcher):
    def _run(arms=None, measure=read_gold, **options):
        arms = arms or {"without": launcher(0), "with_mod": launcher(300, "abc")}
        options = {"days": 30, "repeat": 5, "output": tmp_path, **options}
        return exp.compare_launches(arms, measure, printer=lambda line: None, **options)

    return _run


def test_each_run_has_its_own_launch_and_folder(run, launcher, tmp_path) -> None:
    result = run()
    assert result.comparisons()[0].verdict == CLEAR
    assert len(launcher.games) == 10
    assert [game.closed for game in launcher.games] == [1] * 10
    assert len({game.output for game in launcher.games}) == 10
    assert all(game.reloads == 1 for game in launcher.games), "no reload during a run"
    assert result.path == tmp_path / "experiment.jsonl"
    assert result.runs[1].mods == "abc"
    assert "One launch per run, measured 30 days after the start." in str(result)


def test_the_game_is_closed_when_the_measure_fails(run, launcher) -> None:
    def broken(game: FakeGame) -> dict[str, object]:
        raise RuntimeError("no value")

    result = run(measure=broken)
    assert [game.closed for game in launcher.games] == [1, 1, 1]
    assert "3 failed runs in a row" in result.stopped


def test_the_game_is_closed_on_ctrl_c(run, launcher) -> None:
    def interrupt(game: FakeGame) -> dict[str, object]:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        run(measure=interrupt)
    assert launcher.games[0].closed == 1


def test_anomalies_stop_the_experiment_before_the_next_launch(run, launcher, tmp_path) -> None:
    launcher.change = lambda game: game.anomalies.append("missing save: x.ck3")
    result = run()
    assert len(launcher.games) == 1
    assert "may not be fully restored" in result.stopped
    assert str(tmp_path) not in str(result)
    with pytest.raises(RuntimeError, match="may not be fully restored"):
        run()
    assert len(launcher.games) == 1


def test_anomalies_are_shown_after_the_last_run_too(run, launcher) -> None:
    launcher.change = lambda game: game.anomalies.append("missing save: x.ck3")
    result = run({"only": launcher(0)}, repeat=1)
    assert result.runs[0].ok
    assert "may not be fully restored" in str(result)


def test_a_failed_close_stops_the_experiment(run, launcher) -> None:
    def refuse_to_close(game: LaunchedGame) -> None:
        game.close_error = RuntimeError("game did not exit")

    launcher.change = refuse_to_close
    result = run()
    assert len(launcher.games) == 1
    assert not result.runs[0].ok
    assert "may not be fully restored" in result.stopped


def test_a_failed_launch_that_left_a_backup_stops_the_experiment(run, launcher) -> None:
    def fail(game: LaunchedGame) -> None:
        raise RuntimeError("load failed")

    launcher.change = fail
    result = run()
    assert len(launcher.games) == 1
    assert "run-001-1/_guardian_backup" in result.stopped


def test_a_game_that_is_not_free_stops_the_experiment_without_a_failed_run(run) -> None:
    class GameBusy(RuntimeError):
        pass

    def busy(folder: Path):
        raise GameBusy("in use by another script")

    result = run({"a": busy})
    assert result.runs == []
    assert "in use by another script" in result.stopped and "to continue" in result.stopped


def test_a_refused_launch_is_only_a_failed_run(run) -> None:
    def refused(folder: Path):
        raise RuntimeError("CK3 is already running")

    result = run({"a": refused})
    assert len(result.runs) == 3
    assert "CK3 is already running" in result.stopped


def test_runs_must_start_on_the_same_date(run, launcher) -> None:
    def later(game: LaunchedGame) -> None:
        if len(launcher.games) == 2:
            game.date = "1070.1.1"

    launcher.change = later
    result = run()
    assert "starts on 1070.1.1, but earlier runs started on 1066.9.15" in result.failed[0].error


def test_other_mods_cannot_join_an_arm(run, launcher) -> None:
    run(repeat=1)
    result = run({"without": launcher(0), "with_mod": launcher(300, "changed")}, repeat=2)
    assert [r.arm for r in result.failed] == ["with_mod"]
    assert "not those of its earlier runs" in result.failed[0].error


def test_the_launch_must_use_the_folder_it_receives(run, launcher, tmp_path) -> None:
    launch = launcher(0)
    result = run({"a": lambda folder: launch(tmp_path / f"mine-{folder.name}")})
    assert "must pass output=" in result.failed[0].error
    assert all(game.closed for game in launcher.games)


def test_calling_again_makes_only_the_missing_runs(run, launcher) -> None:
    run(repeat=2)
    result = run(repeat=3)
    assert len(launcher.games) == 6
    assert len(result.runs) == 6


def test_an_interrupted_run_folder_is_not_reused(run, launcher, tmp_path) -> None:
    (tmp_path / "run-001-1").mkdir()
    run(repeat=1)
    assert launcher.games[0].output.name == "run-001-1-2"


def test_speed_can_be_measured_without_advancing_first(run, launcher) -> None:
    result = run(days=0, measure=lambda game: {"speed": 50})
    assert launcher.games[0].calls == []
    assert not result.failed


def test_an_arm_without_a_function_is_refused(run) -> None:
    with pytest.raises(TypeError, match="must be a function"):
        run({"without": None})
