"""Offline unit tests for the core Game driver, discovery, and safety guards."""

from __future__ import annotations

import errno
import io
import json
import os
import shutil
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from conftest import FakeWatcher

from puppetking import debug_log as debug_log_mod
from puppetking import game as game_mod
from puppetking import guardian as guardian_mod
from puppetking import load_check
from puppetking import safe_move
from puppetking.__main__ import main
from puppetking.debug_log import DebugLog, LogSilent, LogTimeout
from puppetking.game import (
    Game,
    HistoryEntry,
    PilotError,
    WaitTimeout,
    find_exe,
    find_user_dir,
)
from puppetking.guardian import Guardian, lock_path
from puppetking.measured_versions import describe_version
from puppetking.mouse import MouseRefused
from puppetking.restore_lock import file_lock
from puppetking.starting_save import read_header, save_kind
from puppetking.system_tool import system_tool


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class _FakeStoppedProcess:
    pid = 0
    returncode = 0

    def poll(self):
        return 0


class _FakeRunningProcess:
    pid = 1234
    returncode = None

    def poll(self):
        return None


class _FakeConsoleInput:
    """Simulate console input: record typed text and fire callback on Enter."""

    def __init__(self, on_enter):
        self.on_enter = on_enter
        self.enter_count = 0
        self.scancodes: list[int] = []
        self._buffer = ""

    def key(self, sc: int) -> None:
        self.scancodes.append(sc)
        if sc == game_mod.keys.SC_ENTER:
            self.enter_count += 1
            self.on_enter(self._buffer)
            self._buffer = ""

    def text(self, s: str) -> None:
        self._buffer += s


# --- Close & restore ---------------------------------------------------------


def test_close_does_not_restore_if_ck3_running(tmp_path, monkeypatch):
    user_dir = tmp_path / "ck3"
    backups = tmp_path / "backups"
    _write(user_dir / "save games" / "autosave.ck3", "player")
    guardian = Guardian(user_dir, backups)
    guardian.protect()
    _write(user_dir / "save games" / "autosave.ck3", "run")
    monkeypatch.setattr(game_mod, "is_game_running", lambda: True)
    monkeypatch.setattr(game_mod.time, "sleep", lambda _: None)
    game = Game(
        _FakeStoppedProcess(), DebugLog(tmp_path / "debug.log"), guardian, tmp_path / "out", None
    )
    game._watcher = watcher = FakeWatcher(None)
    with pytest.raises(PilotError):
        game.close()
    assert watcher.events == []  # still on watch
    assert (user_dir / "save games" / "autosave.ck3").read_text(encoding="utf-8") == "run"
    assert backups.is_dir()
    assert (backups / "snapshot.json").is_file()
    assert game.report is None


def test_close_restores_if_no_ck3_running(tmp_path, monkeypatch):
    user_dir = tmp_path / "ck3"
    backups = tmp_path / "backups"
    _write(user_dir / "save games" / "autosave.ck3", "player")
    guardian = Guardian(user_dir, backups)
    guardian.protect()
    _write(user_dir / "save games" / "autosave.ck3", "run")
    checks = []

    def _fake_running():
        checks.append(True)
        return False

    monkeypatch.setattr(game_mod, "is_game_running", _fake_running)
    monkeypatch.setattr(game_mod.time, "sleep", lambda _: None)
    game = Game(
        _FakeStoppedProcess(), DebugLog(tmp_path / "debug.log"), guardian, tmp_path / "out", None
    )
    report = game.close()
    assert checks == [True]
    assert report.anomalies == []
    assert (user_dir / "save games" / "autosave.ck3").read_text(encoding="utf-8") == "player"
    assert not backups.exists()


def test_close_restores_nothing_when_windows_cannot_tell_if_ck3_runs(tmp_path, monkeypatch):
    guardian = Guardian(tmp_path / "ck3", tmp_path / "backups")
    autosave = guardian.saves_dir / "autosave.ck3"
    _write(autosave, "before")
    guardian.protect()
    _write(autosave, "being played")

    def _tasklist_fails(cmd, **kwargs):
        return type("R", (), {"stdout": "", "stderr": "ERROR", "returncode": 1})()

    monkeypatch.setattr(game_mod.subprocess, "run", _tasklist_fails)
    monkeypatch.setattr(game_mod.time, "sleep", lambda _: None)
    game = Game(
        _FakeStoppedProcess(), DebugLog(tmp_path / "debug.log"), guardian, tmp_path / "out", None
    )
    with pytest.raises(PilotError, match="player files not restored"):
        game.close()
    assert autosave.read_text(encoding="utf-8") == "being played"
    assert (guardian.backup_dir / "snapshot.json").is_file()

    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)
    game.close()
    assert autosave.read_text(encoding="utf-8") == "before"
    kept = tmp_path / "out" / "_replaced_by_restore" / "autosave.ck3"
    assert kept.read_text(encoding="utf-8") == "being played"


def _closed_after_the_player_played(tmp_path, monkeypatch, *, minutes):
    """Close a run whose game ended ``minutes`` before the player's last autosave."""
    guardian = Guardian(tmp_path / "ck3", tmp_path / "backups")
    autosave = guardian.saves_dir / "autosave.ck3"
    _write(autosave, "before")
    guardian.protect()
    _write(autosave, "played since")
    ended = guardian_mod.latest_change(guardian.user_dir) - minutes * 60
    monkeypatch.setattr(game_mod, "process_end", lambda process: ended)
    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)
    monkeypatch.setattr(game_mod.time, "sleep", lambda _: None)
    game = Game(
        _FakeStoppedProcess(), DebugLog(tmp_path / "debug.log"), guardian, tmp_path / "out", None
    )
    report = game.close()
    assert autosave.read_text(encoding="utf-8") == "before"
    assert report.restored == ["autosave.ck3"] and report.anomalies == []
    return tmp_path / "out" / "_replaced_by_restore" / "autosave.ck3", report


def test_close_keeps_what_the_player_did_after_the_game_had_ended(tmp_path, monkeypatch):
    kept, report = _closed_after_the_player_played(tmp_path, monkeypatch, minutes=10)
    assert kept.read_text(encoding="utf-8") == "played since"
    assert report.kept == [kept]
    assert "you may have played since" in (tmp_path / "out" / "pilot_log.txt").read_text("utf-8")


def test_close_keeps_no_file_written_by_the_game_as_it_ended(tmp_path, monkeypatch):
    kept, report = _closed_after_the_player_played(tmp_path, monkeypatch, minutes=1)
    assert not kept.exists() and report.kept == []


def test_close_changes_nothing_after_another_process_restored(tmp_path, monkeypatch):
    guardian = Guardian(tmp_path / "ck3", tmp_path / "backups")
    autosave = guardian.saves_dir / "autosave.ck3"
    _write(autosave, "before")
    guardian.protect()
    late = Guardian.resume(guardian.user_dir, guardian.backup_dir)
    with late.locked(0):
        late.restore(tmp_path / "out")
        late.discard()
    _write(autosave, "played since")
    _write(guardian.user_dir / "dlc_load.json", "chosen since")
    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)
    monkeypatch.setattr(game_mod.time, "sleep", lambda _: None)
    game = Game(
        _FakeStoppedProcess(), DebugLog(tmp_path / "debug.log"), guardian, tmp_path / "out", None
    )
    game._dlc_load_created = guardian.user_dir / "dlc_load.json"
    report = game.close()
    assert report.already_restored and report.anomalies == [] and game.close() is report
    assert autosave.read_text(encoding="utf-8") == "played since"
    assert (guardian.user_dir / "dlc_load.json").is_file()
    assert "already restored" in (tmp_path / "out" / "pilot_log.txt").read_text(encoding="utf-8")


def test_close_gives_up_when_the_backup_stays_locked(tmp_path, monkeypatch):
    guardian = Guardian(tmp_path / "ck3", tmp_path / "backups")
    autosave = guardian.saves_dir / "autosave.ck3"
    _write(autosave, "before")
    guardian.protect()
    _write(autosave, "run")
    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)
    monkeypatch.setattr(guardian_mod, "LOCK_WAIT", 0.0)
    game = Game(
        _FakeStoppedProcess(), DebugLog(tmp_path / "debug.log"), guardian, tmp_path / "out", None
    )
    monkeypatch.setattr(game_mod.time, "sleep", lambda _: None)
    with file_lock(lock_path(guardian.backup_dir), {"pid": 99}, 0):
        with pytest.raises(PilotError, match="process 99 is using the backup"):
            game.close()
    assert (guardian.backup_dir / "snapshot.json").is_file()
    assert game.close().restored == ["autosave.ck3"]


@pytest.mark.parametrize("refusal", [None, "another CK3", "still open", "locked", "played"])
def test_no_save_the_player_may_have_written_counts_as_one_of_the_run(
    tmp_path, monkeypatch, refusal
):
    guardian = Guardian(tmp_path / "ck3", tmp_path / "backups")
    typed = guardian.saves_dir / "Typed.ck3"
    guardian.saves_dir.mkdir(parents=True)
    guardian.protect()
    _write(typed, "written by the run")
    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)
    monkeypatch.setattr(game_mod.time, "sleep", lambda _: None)
    monkeypatch.setattr(guardian_mod, "LOCK_WAIT", 0.0)
    output = tmp_path / "out"
    game = Game(_FakeStoppedProcess(), DebugLog(tmp_path / "debug.log"), guardian, output, None)
    game.history.append(SimpleNamespace(command="save Typed"))

    def _does_not_exit(*args, **kwargs):
        raise PilotError("the game did not exit")

    if refusal == "played":  # before the first close(), which then raises nothing
        _write(typed, "written by the player since")
        monkeypatch.setattr(game_mod, "process_end", lambda process: time.time() - 600)
    elif refusal is not None:
        with monkeypatch.context() as patch, ExitStack() as stack:
            if refusal == "another CK3":
                patch.setattr(game_mod, "is_game_running", lambda: True)
            elif refusal == "still open":
                patch.setattr(game, "_close", _does_not_exit)
            else:
                stack.enter_context(file_lock(lock_path(guardian.backup_dir), {"pid": 99}, 0))
            with pytest.raises(PilotError):
                game.close()
        assert game.report is None
        _write(typed, "written by the player since")
    assert game.close().moved == [output / "Typed.ck3"]

    # The next run writes a save of the same name.
    second = Guardian(guardian.user_dir, tmp_path / "second")
    second.protect()
    _write(typed, "second run")
    kept = second.restore(output, commands=["save Typed"]).kept
    if refusal is None:
        assert kept == []
    else:
        assert [p.read_text(encoding="utf-8") for p in kept] == ["written by the player since"]


def test_close_removes_created_dlc_load(tmp_path, monkeypatch):
    user_dir = tmp_path / "ck3"
    backups = tmp_path / "backups"
    _write(user_dir / "save games" / "autosave.ck3", "player")
    guardian = Guardian(user_dir, backups)
    guardian.protect()
    dlc_load = user_dir / "dlc_load.json"
    _write(dlc_load, '{"enabled_mods": ["mod/pk_test_mod.mod"], "disabled_dlcs": []}')
    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)
    monkeypatch.setattr(game_mod.time, "sleep", lambda _: None)
    game = Game(
        _FakeStoppedProcess(), DebugLog(tmp_path / "debug.log"), guardian, tmp_path / "out", None
    )
    game._dlc_load_created = dlc_load
    report = game.close()
    assert report.anomalies == []
    assert not dlc_load.exists()
    assert not backups.exists()


def _changed_run(tmp_path, monkeypatch, process):
    """Return a run that changed the settings, and those settings."""
    guardian = Guardian(tmp_path / "ck3", tmp_path / "backups")
    settings = guardian.user_dir / "pdx_settings.txt"
    _write(settings, "before")
    guardian.protect()
    _write(settings, "changed by the run")
    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)
    monkeypatch.setattr(game_mod.time, "sleep", lambda _: None)
    game = Game(process, DebugLog(tmp_path / "debug.log"), guardian, tmp_path / "out", None)
    return game, settings


def test_close_restores_nothing_under_a_game_that_does_not_exit(tmp_path, monkeypatch):
    class Stuck(_FakeRunningProcess):
        def wait(self, timeout):
            raise game_mod.subprocess.TimeoutExpired("ck3.exe", timeout)

    game, settings = _changed_run(tmp_path, monkeypatch, Stuck())
    monkeypatch.setattr(game_mod.subprocess, "run", lambda *args, **kwargs: None)
    with pytest.raises(PilotError, match="did not exit: restore skipped"):
        game.close()
    assert settings.read_text(encoding="utf-8") == "changed by the run"
    assert (game.guardian.backup_dir / "snapshot.json").is_file()


def test_close_says_that_the_backup_could_not_be_deleted(tmp_path, monkeypatch):
    game, settings = _changed_run(tmp_path, monkeypatch, _FakeStoppedProcess())
    monkeypatch.setattr(game.guardian, "discard", lambda: False)
    assert game.close().anomalies == []
    assert settings.read_text(encoding="utf-8") == "before"
    assert "the backup stays in" in (tmp_path / "out" / "pilot_log.txt").read_text("utf-8")


def test_close_keeps_dlc_load_when_not_created(tmp_path, monkeypatch):
    user_dir = tmp_path / "ck3"
    backups = tmp_path / "backups"
    dlc_load = user_dir / "dlc_load.json"
    _write(dlc_load, '{"enabled_mods": [], "disabled_dlcs": []}')
    guardian = Guardian(user_dir, backups)
    guardian.protect()
    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)
    monkeypatch.setattr(game_mod.time, "sleep", lambda _: None)
    game = Game(
        _FakeStoppedProcess(), DebugLog(tmp_path / "debug.log"), guardian, tmp_path / "out", None
    )
    assert game._dlc_load_created is None
    report = game.close()
    assert report.anomalies == []
    assert dlc_load.is_file()
    assert not backups.exists()


def test_watch_ends_after_a_restore_with_anomalies(tmp_path, monkeypatch):
    guardian = Guardian(tmp_path / "ck3", tmp_path / "backups")
    _write(guardian.saves_dir / "campaign.ck3", "player")
    guardian.protect()
    (guardian.saves_dir / "campaign.ck3").unlink()
    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)
    monkeypatch.setattr(game_mod.time, "sleep", lambda _: None)
    game = Game(
        _FakeStoppedProcess(), DebugLog(tmp_path / "debug.log"), guardian, tmp_path / "out", None
    )
    game._watcher = watcher = FakeWatcher(None)
    assert game.close().anomalies == ["missing save: campaign.ck3"]
    assert watcher.events == ["released"]


# --- Launch, backup, and mods ------------------------------------------------


def test_launch_is_watched_before_any_player_file_changes(tmp_path, monkeypatch, watchers):
    user_dir = tmp_path / "ck3"
    _write(user_dir / "save games" / "my_save.ck3", "meta_date=1066.9.15\n")
    _write(user_dir / "dlc_load.json", "{}")
    output = (tmp_path / "output").resolve()
    monkeypatch.setattr(game_mod, "default_user_dir", lambda: user_dir)
    monkeypatch.setenv("CK3_EXE", str(tmp_path / "fake_ck3.exe"))
    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)
    fake_start = game_mod.restore_watch.start
    seen = []

    def start(watch):
        backup = output / "_guardian_backup" / "snapshot.json"
        seen.append((backup.is_file(), (user_dir / "dlc_load.json").read_text(encoding="utf-8")))
        return fake_start(watch)

    def popen(*args, **kwargs):
        assert watchers[0].events == []
        raise OSError("executable not found (test)")

    monkeypatch.setattr(game_mod.restore_watch, "start", start)
    monkeypatch.setattr(game_mod.subprocess, "Popen", popen)
    with pytest.raises(PilotError):
        Game.launch("my_save", output=output, mods=("mod/x.mod",))
    assert seen == [(True, "{}")]
    assert Path(watchers[0].watch.output) == output
    assert watchers[0].events == ["released"]  # nothing left to restore


@pytest.mark.parametrize("problem", ["not started", "in a job"])
def test_launch_goes_on_and_says_when_the_watch_is_missing_or_weak(
    tmp_path, monkeypatch, problem
):
    user_dir, output = tmp_path / "ck3", (tmp_path / "output").resolve()
    guardian = Guardian(user_dir, output / "_guardian_backup")
    watcher = FakeWatcher(None)
    watcher.in_job = True
    answer = None if problem == "not started" else watcher
    monkeypatch.setattr(game_mod.restore_watch, "start", lambda watch: answer)
    assert Game._start_watcher(guardian, output) is answer
    (line,) = (output / "pilot_log.txt").read_text(encoding="utf-8").splitlines()
    expected = "puppetking restore" if answer is None else "together with this terminal"
    assert expected in line


def test_launch_backs_up_loaded_save_before_starting(tmp_path, monkeypatch):
    user_dir = tmp_path / "ck3"
    save = user_dir / "save games" / "my_save.ck3"
    _write(save, "meta_date=1066.9.15\n")
    output = (tmp_path / "output").resolve()
    monkeypatch.setattr(game_mod, "default_user_dir", lambda: user_dir)
    monkeypatch.setenv("CK3_EXE", str(tmp_path / "fake_ck3.exe"))
    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)
    seen_copies: dict[str, str] = {}

    def _fake_popen(*args, **kwargs):
        snapshot = json.loads(
            (output / "_guardian_backup" / "snapshot.json").read_text(encoding="utf-8")
        )
        seen_copies.update(snapshot["copies"])
        raise OSError("executable not found (test)")

    monkeypatch.setattr(game_mod.subprocess, "Popen", _fake_popen)
    with pytest.raises(PilotError) as exc_info:
        Game.launch("my_save", output=output)
    assert isinstance(exc_info.value.__cause__, OSError)
    assert any(Path(c).name == "my_save.ck3" for c in seen_copies.values())
    assert not (output / "_guardian_backup").exists()
    assert save.read_text(encoding="utf-8") == "meta_date=1066.9.15\n"


def test_launch_refuses_if_previous_run_not_restored(tmp_path, monkeypatch):
    user_dir = tmp_path / "ck3"
    _write(user_dir / "save games" / "my_save.ck3", "meta_date=1066.9.15\n")
    _write(user_dir / "save games" / "autosave.ck3", "player")
    output = (tmp_path / "output").resolve()
    backups = output / "_guardian_backup"
    Guardian(user_dir, backups).protect()
    _write(user_dir / "save games" / "autosave.ck3", "run")
    monkeypatch.setattr(game_mod, "default_user_dir", lambda: user_dir)
    monkeypatch.setenv("CK3_EXE", str(tmp_path / "fake_ck3.exe"))
    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)
    popen_calls = []

    def _fake_popen(*args, **kwargs):
        popen_calls.append((args, kwargs))
        raise AssertionError("Popen must not be called")

    monkeypatch.setattr(game_mod.subprocess, "Popen", _fake_popen)
    with pytest.raises(PilotError, match="were not put back"):
        Game.launch("my_save", output=output)
    assert popen_calls == []
    assert (backups / "snapshot.json").is_file()
    assert (backups / "save games" / "autosave.ck3").read_text(encoding="utf-8") == "player"


@pytest.fixture
def launch_save(tmp_path, monkeypatch):
    """Call Game.launch for a save, and stop it when it starts the game."""
    user_dir = tmp_path / "ck3"
    _write(user_dir / "save games" / "campaign.ck3", "meta_date=1066.9.15\n")
    monkeypatch.setattr(game_mod, "default_user_dir", lambda: user_dir)
    monkeypatch.setenv("CK3_EXE", str(tmp_path / "fake_ck3.exe"))
    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)
    resumed = []

    def _popen(*args, **kwargs):
        # As the restore command, after a sudden stop.
        guardian = Guardian.resume(user_dir, tmp_path / "output" / "_guardian_backup")
        resumed.extend(str(path) for path in guardian._copies)
        raise OSError("stopped here")

    monkeypatch.setattr(game_mod.subprocess, "Popen", _popen)

    def launch(save):
        with pytest.raises(PilotError, match="stopped here"):
            Game.launch(str(save), output=tmp_path / "output")
        return resumed

    launch.user_dir = user_dir
    return launch


@pytest.mark.parametrize("save", ["../../other/name", "../other", "old/../../other", "absolute"])
def test_launch_refuses_a_save_outside_save_games(tmp_path, launch_save, save):
    for path in ("other/name.ck3", "ck3/other.ck3"):
        _write(tmp_path / path, "meta_date=1066.9.15\n")
    if save == "absolute":
        save = str(tmp_path / "other" / "name")
    with pytest.raises(PilotError, match="is not inside"):
        Game.launch(save, output=tmp_path / "output")
    assert not (tmp_path / "output" / "_guardian_backup").exists()


@pytest.mark.parametrize("save", ["campaign", "old/campaign", "old/../campaign", "absolute"])
def test_launch_accepts_a_save_that_restore_can_put_back(launch_save, save):
    saves = launch_save.user_dir / "save games"
    _write(saves / "old" / "campaign.ck3", "meta_date=1066.9.15\n")
    if save == "absolute":
        save = str(saves / "old" / "campaign")
        expected = saves / "old" / "campaign.ck3"
    else:
        expected = Path(os.path.abspath(saves / f"{save}.ck3"))
    assert str(expected) in launch_save(save)


def test_launch_accepts_a_save_of_a_linked_subfolder(tmp_path, launch_save):
    _write(tmp_path / "drive" / "campaign.ck3", "meta_date=1066.9.15\n")
    link = launch_save.user_dir / "save games" / "linked"
    try:
        link.symlink_to(tmp_path / "drive", target_is_directory=True)
    except OSError:
        pytest.skip("links are not allowed here")
    assert str(link / "campaign.ck3") in launch_save("linked/campaign")


def test_launch_mods_writes_dlc_load_after_backup(tmp_path, monkeypatch):
    user_dir = tmp_path / "ck3"
    _write(user_dir / "save games" / "my_save.ck3", "meta_date=1066.9.15\n")
    dlc_orig = {"enabled_mods": [], "disabled_dlcs": ["dlc/dlc001.dlc"]}
    _write(user_dir / "dlc_load.json", json.dumps(dlc_orig, indent=2))
    output = (tmp_path / "output").resolve()
    monkeypatch.setattr(game_mod, "default_user_dir", lambda: user_dir)
    monkeypatch.setenv("CK3_EXE", str(tmp_path / "fake_ck3.exe"))
    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)

    seen_in_popen: dict[str, object] = {}

    def _fake_popen(*args, **kwargs):
        dlc_backup = output / "_guardian_backup" / "root" / "dlc_load.json"
        seen_in_popen["backup"] = json.loads(dlc_backup.read_text(encoding="utf-8"))
        seen_in_popen["active"] = json.loads(
            (user_dir / "dlc_load.json").read_text(encoding="utf-8")
        )
        seen_in_popen["bom"] = (user_dir / "dlc_load.json").read_bytes().startswith(b"\xef\xbb\xbf")
        raise OSError("controlled stop (test)")

    monkeypatch.setattr(game_mod.subprocess, "Popen", _fake_popen)
    with pytest.raises(PilotError):
        Game.launch("my_save", output=output, mods=("mod/example_mod.mod",))

    assert seen_in_popen["backup"] == dlc_orig
    assert seen_in_popen["active"] == {
        "enabled_mods": ["mod/example_mod.mod"],
        "disabled_dlcs": ["dlc/dlc001.dlc"],
    }
    assert seen_in_popen["bom"] is False


def test_launch_mods_restores_dlc_load_if_popen_fails(tmp_path, monkeypatch):
    user_dir = tmp_path / "ck3"
    _write(user_dir / "save games" / "my_save.ck3", "meta_date=1066.9.15\n")
    dlc_orig_text = json.dumps(
        {"enabled_mods": ["mod/existing.mod"], "disabled_dlcs": ["dlc/x.dlc"]},
        indent=2,
    )
    _write(user_dir / "dlc_load.json", dlc_orig_text)
    output = (tmp_path / "output").resolve()
    monkeypatch.setattr(game_mod, "default_user_dir", lambda: user_dir)
    monkeypatch.setenv("CK3_EXE", str(tmp_path / "fake_ck3.exe"))
    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)

    def _fake_popen(*args, **kwargs):
        raise OSError("executable not found (test)")

    monkeypatch.setattr(game_mod.subprocess, "Popen", _fake_popen)
    with pytest.raises(PilotError) as exc_info:
        Game.launch("my_save", output=output, mods=("mod/example_mod.mod",))

    assert isinstance(exc_info.value.__cause__, OSError)
    assert (user_dir / "dlc_load.json").read_text(encoding="utf-8") == dlc_orig_text
    assert not (output / "_guardian_backup").exists()


@pytest.mark.parametrize("mod_list", ['{"enabled_mods": ["mod/mine.mod"]}', None, "\xe9"])
@pytest.mark.parametrize("step", ["write", "log", "ctrl_c"])
def test_launch_that_fails_before_the_game_puts_the_mod_list_back(
    tmp_path, monkeypatch, mod_list, step
):
    user_dir = tmp_path / "ck3"
    _write(user_dir / "save games" / "my_save.ck3", "meta_date=1066.9.15\n")
    dlc_load = user_dir / "dlc_load.json"
    if mod_list is not None:
        dlc_load.write_text(mod_list, encoding="latin-1")
    output = (tmp_path / "output").resolve()
    monkeypatch.setattr(game_mod, "default_user_dir", lambda: user_dir)
    monkeypatch.setenv("CK3_EXE", str(tmp_path / "fake_ck3.exe"))
    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)
    error = KeyboardInterrupt() if step == "ctrl_c" else OSError(errno.ENOSPC, "disk full")

    def _fail(*args, **kwargs):
        raise error

    if step == "write":
        real_write = Path.write_text

        def _half_written(self, text, *args, **kwargs):
            if self == dlc_load:
                real_write(self, text[:10], *args, **kwargs)
                raise error
            return real_write(self, text, *args, **kwargs)

        monkeypatch.setattr(Path, "write_text", _half_written)
    elif step == "log":
        monkeypatch.setattr(game_mod.error_log_probe.ErrorLog, "skip_existing", _fail)
    else:
        monkeypatch.setattr(game_mod.subprocess, "Popen", _fail)

    with pytest.raises(type(error)):
        Game.launch("my_save", output=output, mods=("mod/x.mod",))
    after = dlc_load.read_text(encoding="latin-1") if dlc_load.exists() else None
    assert after == mod_list
    assert not (output / "_guardian_backup").exists()


@pytest.mark.parametrize("launch", ["game", "check_load"])
@pytest.mark.parametrize("known", [True, False])
def test_ctrl_c_just_after_the_game_started_keeps_the_backup(
    tmp_path, monkeypatch, launch, known
):
    user_dir = tmp_path / "ck3"
    _write(user_dir / "save games" / "my_save.ck3", "meta_date=1066.9.15\n")
    output = (tmp_path / "output").resolve()
    monkeypatch.setattr(game_mod, "default_user_dir", lambda: user_dir)
    monkeypatch.setenv("CK3_EXE", str(tmp_path / "fake_ck3.exe"))
    started = []

    def _running():
        if started and not known:
            raise PilotError("cannot tell whether Crusader Kings III is running")
        return bool(started)

    def _popen(*args, **kwargs):
        started.append(True)
        raise KeyboardInterrupt

    monkeypatch.setattr(game_mod, "is_game_running", _running)
    monkeypatch.setattr(load_check, "is_game_running", _running)
    monkeypatch.setattr(game_mod.subprocess, "Popen", _popen)
    with pytest.raises(KeyboardInterrupt) as exc_info:
        if launch == "game":
            Game.launch("my_save", output=output, mods=("mod/x.mod",))
        else:
            load_check.check_load(output=output, mods=("mod/x.mod",))
    assert "puppetking restore" in exc_info.value.__notes__[0]
    assert (output / "_guardian_backup" / "snapshot.json").is_file()


def test_launch_keeps_the_backup_when_the_mod_list_cannot_be_put_back(tmp_path, monkeypatch):
    user_dir = tmp_path / "ck3"
    _write(user_dir / "save games" / "my_save.ck3", "meta_date=1066.9.15\n")
    _write(user_dir / "dlc_load.json", "{}")
    output = (tmp_path / "output").resolve()
    monkeypatch.setattr(game_mod, "default_user_dir", lambda: user_dir)
    monkeypatch.setenv("CK3_EXE", str(tmp_path / "fake_ck3.exe"))
    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)

    def _fail(*args, **kwargs):
        raise OSError(errno.ENOSPC, "disk full")

    def _popen(*args, **kwargs):
        monkeypatch.setattr(guardian_mod.shutil, "copy2", _fail)
        _fail()

    monkeypatch.setattr(game_mod.subprocess, "Popen", _popen)
    with pytest.raises(PilotError) as exc_info:
        Game.launch("my_save", output=output, mods=("mod/x.mod",))
    assert "puppetking restore" in exc_info.value.__notes__[0]
    assert (output / "_guardian_backup" / "snapshot.json").is_file()


class _MenuLaunch:
    """A launch whose game writes ``steps`` to debug.log, one second per look at the log."""

    def __init__(self, tmp_path, monkeypatch, steps, *, errors="", steam="steam.exe 7 Console"):
        self.output = (tmp_path / "output").resolve()
        self.killed = []
        self.seconds = 0
        user_dir = tmp_path / "ck3"
        _write(user_dir / "save games" / "my_save.ck3", "meta_date=1066.9.15\n")
        log = user_dir / "logs" / "debug.log"
        monkeypatch.setattr(game_mod, "default_user_dir", lambda: user_dir)
        monkeypatch.setenv("CK3_EXE", str(tmp_path / "fake_ck3.exe"))
        monkeypatch.setattr(game_mod, "is_game_running", lambda: False)
        monkeypatch.setattr(game_mod.time, "monotonic", lambda: float(self.seconds))

        def sleep(_):
            self.seconds += 1
            if self.seconds in steps:
                with log.open("a", encoding="utf-8") as f:
                    f.write(f"[00:00:01] Setting idler '{steps[self.seconds]}'\n")

        def popen(*args, **kwargs):
            _write(log, "[00:00:00] startup\n")
            _write(user_dir / "logs" / "error.log", errors)
            return _FakeAliveProcessWithWait(pid=4242)

        def run(cmd, *args, **kwargs):
            if cmd[0] == system_tool("taskkill"):
                self.killed.append(cmd)
            found = steam if "IMAGENAME eq steam.exe" in cmd else ""
            return type("R", (), {"stdout": found, "stderr": "", "returncode": 0})()

        monkeypatch.setattr(game_mod.time, "sleep", sleep)
        monkeypatch.setattr(game_mod.subprocess, "Popen", popen)
        monkeypatch.setattr(game_mod.subprocess, "run", run)

    def start(self, **options):
        return Game.launch("my_save", output=self.output, background=False, **options)


def test_launch_says_why_the_game_stays_on_its_main_menu(tmp_path, monkeypatch):
    errors = (
        '[00:00:01][E][x.cpp:216]: Error: "\x16warning_icon! \x15X Missing DLCs:\x15!\n'
        "\x15indent_newline:2 • Coronations\x15!\n"
        '\x15indent_newline:2 • Wards & Wardens\x15!: }, near line: 546" in file: ""\n'
    )
    launch = _MenuLaunch(tmp_path, monkeypatch, {20: "Frontend"}, errors=errors, steam="")
    with pytest.raises(PilotError, match="stayed on its main menu for 61 s") as failure:
        launch.start()
    assert "'Missing DLCs': Coronations, Wards & Wardens" in str(failure.value)
    assert "Steam is not running" in str(failure.value)
    assert launch.seconds < 100
    assert launch.killed
    assert not (launch.output / "_guardian_backup").exists()


def test_launch_stuck_on_the_menu_does_not_show_the_path_of_the_save(tmp_path, monkeypatch):
    launch = _MenuLaunch(tmp_path, monkeypatch, {20: "Frontend"})
    full = tmp_path / "ck3" / "save games" / "my_save"
    with pytest.raises(PilotError, match="did not load 'my_save'") as failure:
        Game.launch(str(full), output=launch.output, background=False)
    assert str(tmp_path) not in str(failure.value)


def test_launch_notices_a_load_that_the_game_gives_up(tmp_path, monkeypatch):
    # As with Steam closed (CK3 1.21.2): menu, load, then menu again
    steps = {135: "Frontend", 138: "Load Save", 187: "Frontend"}
    launch = _MenuLaunch(tmp_path, monkeypatch, steps, steam="")
    with pytest.raises(PilotError, match="stayed on its main menu for 6[89] s"):
        launch.start()
    assert launch.killed


def test_launch_waits_for_a_slow_menu(tmp_path, monkeypatch):
    from puppetking import keys as keys_mod

    monkeypatch.setattr(keys_mod, "process_window", lambda pid: 202)
    steps = {200: "Frontend", 290: "Load Save", 500: "In Game"}
    launch = _MenuLaunch(tmp_path, monkeypatch, steps, steam="")
    launch.start().close()
    assert launch.seconds > 500


def test_launch_blames_the_menu_when_load_timeout_ends_first(tmp_path, monkeypatch):
    launch = _MenuLaunch(tmp_path, monkeypatch, {20: "Frontend"})
    with pytest.raises(PilotError, match="stayed on its main menu for 31 s"):
        launch.start(load_timeout=50)


@pytest.mark.parametrize("steps", [{}, {45: "Frontend"}, {5: "Frontend", 8: "Load Save"}])
def test_launch_keeps_the_plain_timeout_elsewhere(tmp_path, monkeypatch, steps):
    launch = _MenuLaunch(tmp_path, monkeypatch, steps)
    with pytest.raises(LogTimeout, match="In Game"):
        launch.start(load_timeout=50)


def test_steam_is_unknown_when_windows_cannot_tell(monkeypatch):
    def fail(*args, **kwargs):
        raise OSError("no tasklist")

    monkeypatch.setattr(game_mod.subprocess, "run", fail)
    assert game_mod._is_steam_running() is None


def test_missing_mods_confirmed():
    lines = [
        "Mod:",
        "PK Test Mod|mod/pk_test_mod.mod|Enabled",
    ]
    assert game_mod._missing_mods(lines, ("mod/pk_test_mod.mod",)) == []


def test_missing_mods_absent_and_disabled():
    lines = [
        "Mod:",
        "PK Test Mod|mod/pk_test_mod.mod|Disabled",
    ]
    assert game_mod._missing_mods(lines, ("mod/other.mod",)) == ["mod/other.mod"]
    assert game_mod._missing_mods(lines, ("mod/pk_test_mod.mod",)) == ["mod/pk_test_mod.mod"]


def test_missing_mods_preserves_order():
    lines = [
        "Mod:",
        "Second Mod|mod/second.mod|Enabled",
    ]
    assert game_mod._missing_mods(
        lines, ("mod/third.mod", "mod/second.mod", "mod/first.mod")
    ) == ["mod/third.mod", "mod/first.mod"]


def test_missing_mods_normalizes_backslashes_and_trailing_whitespace():
    lines = [
        "Mod:",
        "PK Test Mod|mod/pk_test_mod.mod|Enabled   \r",
        "Backslash Mod|mod\\win_mod.mod|Enabled\t\r",
    ]
    assert game_mod._missing_mods(lines, ("mod\\pk_test_mod.mod", "mod/win_mod.mod")) == []


def test_missing_mods_is_case_insensitive():
    lines = [
        "Mod:",
        "PK Test Mod|Mod/PK_Test_Mod.mod|Enabled",
    ]
    assert game_mod._missing_mods(lines, ("mod/pk_test_mod.mod",)) == []
    assert game_mod._missing_mods(lines, ("MOD\\PK_TEST_MOD.MOD",)) == []


@pytest.mark.parametrize("had_dlc_load", [True, False])
def test_launch_missing_mod_closes_game_and_restores_dlc_load(tmp_path, monkeypatch, had_dlc_load):
    from puppetking import keys as keys_mod

    user_dir = tmp_path / "ck3"
    _write(user_dir / "save games" / "my_save.ck3", "meta_date=1066.9.15\n")
    dlc_load = user_dir / "dlc_load.json"
    dlc_orig = json.dumps(
        {"enabled_mods": ["mod/existing.mod"], "disabled_dlcs": ["dlc/x.dlc"]},
        indent=2,
    )
    if had_dlc_load:
        _write(dlc_load, dlc_orig)
    debug_log_path = user_dir / "logs" / "debug.log"
    output = (tmp_path / "output").resolve()

    monkeypatch.setattr(game_mod, "default_user_dir", lambda: user_dir)
    monkeypatch.setenv("CK3_EXE", str(tmp_path / "fake_ck3.exe"))
    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)
    monkeypatch.setattr(game_mod.time, "sleep", lambda _: None)
    monkeypatch.setattr(keys_mod, "process_window", lambda pid: 202)

    sleep_calls = {"n": 0}

    def _fake_log_sleep(_):
        sleep_calls["n"] += 1
        if sleep_calls["n"] == 1:
            with debug_log_path.open("a", encoding="utf-8") as f:
                f.write("[00:00:01] Setting idler 'In Game'\n")

    monkeypatch.setattr(debug_log_mod.time, "sleep", _fake_log_sleep)

    def _fake_popen(*args, **kwargs):
        _write(debug_log_path, "[00:00:00] startup\nMod:\n")
        return _FakeAliveProcessWithWait(pid=4242)

    run_calls: list[list[str]] = []

    def _fake_run(cmd, *args, **kwargs):
        run_calls.append(list(cmd))
        return type("R", (), {"stdout": "", "returncode": 0})()

    monkeypatch.setattr(game_mod.subprocess, "Popen", _fake_popen)
    monkeypatch.setattr(game_mod.subprocess, "run", _fake_run)

    with pytest.raises(PilotError, match="mod/x.mod"):
        Game.launch("my_save", output=output, mods=("mod/x.mod",), background=False)

    assert any(cmd[0] == system_tool("taskkill") and "4242" in cmd for cmd in run_calls)
    if had_dlc_load:
        assert dlc_load.read_text(encoding="utf-8") == dlc_orig
    else:
        assert not dlc_load.exists()
    assert not (output / "_guardian_backup").exists()


def test_launch_confirmed_mod_without_dlc_load_removes_file_on_close(
    tmp_path, monkeypatch, watchers
):
    from puppetking import keys as keys_mod

    user_dir = tmp_path / "ck3"
    _write(user_dir / "save games" / "my_save.ck3", "meta_date=1066.9.15\n")
    dlc_load = user_dir / "dlc_load.json"
    debug_log_path = user_dir / "logs" / "debug.log"
    output = (tmp_path / "output").resolve()

    monkeypatch.setattr(game_mod, "default_user_dir", lambda: user_dir)
    monkeypatch.setenv("CK3_EXE", str(tmp_path / "fake_ck3.exe"))
    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)
    monkeypatch.setattr(game_mod.time, "sleep", lambda _: None)
    monkeypatch.setattr(keys_mod, "process_window", lambda pid: 202)

    sleep_calls = {"n": 0}

    def _fake_log_sleep(_):
        sleep_calls["n"] += 1
        if sleep_calls["n"] == 1:
            with debug_log_path.open("a", encoding="utf-8") as f:
                f.write("[00:00:01] Setting idler 'In Game'\n")

    monkeypatch.setattr(debug_log_mod.time, "sleep", _fake_log_sleep)

    def _fake_popen(*args, **kwargs):
        _write(debug_log_path, "[00:00:00] startup\nMod:\nX Mod|mod/x.mod|Enabled\n")
        return _FakeAliveProcessWithWait(pid=4242)

    monkeypatch.setattr(game_mod.subprocess, "Popen", _fake_popen)
    monkeypatch.setattr(
        game_mod.subprocess,
        "run",
        lambda *a, **kw: type("R", (), {"stdout": "", "returncode": 0})(),
    )

    game = Game.launch("my_save", output=output, mods=("mod/x.mod",), background=False)
    assert game.save_name == "my_save"
    assert game.save_date == "1066.9.15"
    assert game._dlc_load_created == dlc_load
    assert dlc_load.is_file()
    assert watchers[0].events == [4242]
    game.close()
    assert watchers[0].events == [4242, "released"]
    assert not dlc_load.exists()
    assert not (output / "_guardian_backup").exists()


# --- Console commands & duplicate detection ----------------------------------


def test_run_new_command_unchanged(tmp_path, monkeypatch):
    user_dir = tmp_path / "ck3"
    hist = user_dir / "console_history.txt"
    _write(hist, "observe\n")
    os.utime(hist, (time.time() - 10, time.time() - 10))
    debug_log_path = tmp_path / "debug.log"
    debug_log = DebugLog(debug_log_path)

    log_reads = []
    orig_read = debug_log.read

    def _spy_read():
        log_reads.append(True)
        return orig_read()

    monkeypatch.setattr(debug_log, "read", _spy_read)
    monkeypatch.setattr(game_mod.time, "sleep", lambda _: None)

    guardian = Guardian(user_dir, tmp_path / "backups")
    game = Game(_FakeRunningProcess(), debug_log, guardian, tmp_path / "out", None)

    def _simulate_game(cmd: str) -> None:
        with hist.open("a", encoding="utf-8") as f:
            f.write(f"{cmd}\n")

    game._keys = _FakeConsoleInput(_simulate_game)

    game.run("tick_day 10")
    assert log_reads == []
    assert [cmd for _, cmd in game.history] == ["tick_day 10"]


def _ck3_like_history(hist: Path, typed: list[str], mtime: list[int]):
    """Return a fake console callback that mirrors CK3's console_history.txt behavior."""

    def _on_enter(cmd: str) -> None:
        typed.append(cmd)
        lines = [
            line.strip()
            for line in hist.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        if lines and lines[-1] == cmd.strip():
            return
        with hist.open("a", encoding="utf-8") as f:
            f.write(f"{cmd}\n")
        mtime[0] += 1_000_000_000
        os.utime(hist, ns=(mtime[0], mtime[0]))

    return _on_enter


_LINE_CHECK = 'effect debug_log = "puppetking line 1"'


class _ConsoleLine:
    """A console whose line keeps what is typed until Backspace or Enter, as in CK3.

    The console key adds a character when it opens the console and when it closes it.
    ``receive`` says what the game makes of a line: ``None`` when Enter is lost.
    """

    def __init__(self, hist: Path):
        self.hist = hist
        self.line = ""
        self.sent: list[str] = []
        self.backspaces: list[int] = []
        self.receive = lambda line: line
        self._count = 0
        self._mtime = 1_700_000_000_000_000_000

    def key(self, sc: int) -> None:
        if sc == game_mod.keys.SC_BACKSPACE:
            self.line = self.line[:-1]
            self._count += 1
        elif sc == game_mod.keys.SC_ENTER:
            self.sent.append(self.line)
            received = self.receive(self.line)
            if received is not None:
                self.line = ""
                self._write(received)
        else:
            self.line += "²"

    def text(self, s: str) -> None:
        self.backspaces.append(self._count)
        self._count = 0
        self.line += s

    def _write(self, line: str) -> None:
        with self.hist.open("a", encoding="utf-8") as f:
            f.write(f"{line}\n")
        self._mtime += 1_000_000_000
        os.utime(self.hist, ns=(self._mtime, self._mtime))


def _game_with_console_line(tmp_path, monkeypatch) -> tuple[Game, _ConsoleLine]:
    user_dir = tmp_path / "ck3"
    _write(user_dir / "console_history.txt", "")
    _write(tmp_path / "debug.log", "")
    orig_sleep = time.sleep
    monkeypatch.setattr(game_mod.time, "sleep", lambda s: orig_sleep(min(s, 0.001)))
    guardian = Guardian(user_dir, tmp_path / "backups")
    game = Game(
        _FakeRunningProcess(), DebugLog(tmp_path / "debug.log"), guardian, tmp_path / "out", None
    )
    console = _ConsoleLine(user_dir / "console_history.txt")
    game._keys = console
    return game, console


def test_few_backspaces_after_a_confirmed_command(tmp_path, monkeypatch):
    game, console = _game_with_console_line(tmp_path, monkeypatch)
    console.line = "x" * 60  # nobody knows what is there before the first command
    for days in (1, 2, 3):
        game.run(f"tick_day {days}")
    assert console.sent == ["tick_day 1", "tick_day 2", "tick_day 3"]
    assert console.backspaces == [80, 4, 4]


def test_backspaces_cover_every_command_not_confirmed(tmp_path, monkeypatch):
    game, console = _game_with_console_line(tmp_path, monkeypatch)
    game.run("tick_day 1")
    console.receive = lambda line: None
    commands = [f'effect debug_log = "{n}{"x" * 178}"' for n in range(2)]
    assert all(len(command) == 200 for command in commands)
    for command in commands:
        with pytest.raises(PilotError, match="nothing in console_history.txt"):
            game.run(command, timeout=0.02)
    console.receive = lambda line: line
    game.run("tick_day 2")
    game.run("tick_day 3")
    assert console.sent == ["tick_day 1", *commands, "tick_day 2", "tick_day 3"]
    assert console.backspaces == [80, 4, 203, 405, 4]


def test_at_least_80_backspaces_after_a_short_command_not_confirmed(tmp_path, monkeypatch):
    game, console = _game_with_console_line(tmp_path, monkeypatch)
    game.run("tick_day 1")
    console.receive = lambda line: None
    with pytest.raises(PilotError):
        game.run("observe", timeout=0.02)
    console.receive = lambda line: line
    game.run("tick_day 2")
    assert console.backspaces == [80, 4, 80]


def test_command_interrupted_while_typed_is_not_confirmed(tmp_path, monkeypatch):
    game, console = _game_with_console_line(tmp_path, monkeypatch)
    game.run("tick_day 1")
    type_text = console.text

    def _interrupted(s: str) -> None:
        type_text(s[:5])
        raise KeyboardInterrupt

    console.text = _interrupted
    with pytest.raises(KeyboardInterrupt):
        game.run("observe")
    console.text = type_text
    with pytest.raises(PilotError, match="did not confirm 'observe'"):
        game.run("save after")
    game.run("tick_day 2")
    assert console.sent == ["tick_day 1", "tick_day 2"]
    assert console.backspaces == [80, 4, 80]


def test_full_clearing_when_somebody_else_may_have_typed(tmp_path, monkeypatch):
    game, console = _game_with_console_line(tmp_path, monkeypatch)
    game.run("tick_day 1")
    console.line += "typed by hand"
    game._forget_console_line()
    game.run("tick_day 2")
    assert console.sent == ["tick_day 1", "tick_day 2"]
    assert console.backspaces == [80, 80]


@pytest.mark.parametrize("save", ["save after", "SAVE after"])
def test_run_refuses_save_until_another_command_is_confirmed(tmp_path, monkeypatch, save):
    game, console = _game_with_console_line(tmp_path, monkeypatch)
    console.receive = lambda line: None
    with pytest.raises(PilotError):
        game.run("observe", timeout=0.02)
    console.receive = lambda line: line
    with pytest.raises(PilotError, match="not sent: the game did not confirm 'observe'"):
        game.run(save)
    assert console.sent == ["observe"]
    game.run("tick_day 1")
    game.run(save)
    assert console.sent == ["observe", "tick_day 1", save]
    assert console.backspaces == [80, 89, 80]  # all of them before a save, whatever is known


@pytest.mark.parametrize("answers", [True, False])
def test_save_first_proves_that_the_line_is_empty(tmp_path, monkeypatch, answers):
    game, console = _game_with_console_line(tmp_path, monkeypatch)
    console.receive = lambda line: None
    with pytest.raises(PilotError):
        game.run("observe", timeout=0.02)
    if answers:
        console.receive = lambda line: line
    else:
        clock = [time.time()]
        monkeypatch.setattr(game_mod.time, "time", lambda: clock.append(clock[-1] + 5) or clock[-1])
    with pytest.raises(PilotError) as failure:
        game.save("after", timeout=0.02)
    if answers:  # this fake game writes no save
        assert "not written" in str(failure.value)
        assert console.sent == ["observe", _LINE_CHECK, "save after"]
        assert game.history[0].probe
    else:
        assert "not received" in str(failure.value)
        assert console.sent == ["observe", _LINE_CHECK]


def test_late_first_copy_is_not_taken_for_the_second_one(tmp_path, monkeypatch):
    game, console = _game_with_console_line(tmp_path, monkeypatch)
    console.receive = lambda line: None
    with pytest.raises(PilotError):
        game.run("tick_day 1", timeout=0.02)
    console.receive = lambda line: line
    game.run("tick_day 1")
    assert console.sent == ["tick_day 1", _LINE_CHECK, "tick_day 1"]


def test_command_not_typed_twice_when_the_game_stays_silent(tmp_path, monkeypatch):
    game, console = _game_with_console_line(tmp_path, monkeypatch)
    console.receive = lambda line: None
    with pytest.raises(PilotError):
        game.run("tick_day 1", timeout=0.02)
    with pytest.raises(PilotError, match="'tick_day 1' not sent again: the game does not answer"):
        game.run("tick_day 1", timeout=0.02)
    assert console.sent == ["tick_day 1", _LINE_CHECK]


def test_days_of_an_advance_confirmed_too_late_also_get_their_time(tmp_path, monkeypatch):
    game, console = _game_with_console_line(tmp_path, monkeypatch)
    console.receive = lambda line: None
    with pytest.raises(PilotError):
        game.run("tick_day 10", timeout=0.02)
    console.receive = lambda line: line
    game.run("observe")  # proves that tick_day was read before
    assert game._days_end is not None
    assert game._days_end - time.monotonic() > 4


def test_next_command_leaves_time_for_the_days_of_a_short_advance(tmp_path, monkeypatch):
    game, console = _game_with_console_line(tmp_path, monkeypatch)
    now = [100.0]
    slept: list[float] = []
    monkeypatch.setattr(game_mod.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(game_mod.time, "sleep", slept.append)
    longest = {}
    short = ("tick_day 10", "tick_day 1", "tick_day 30", "AI.Enabled", "observe")
    for command in (*short, "tick_day 2", "debug_mode"):
        slept.clear()
        game.run(command)
        longest[command] = max(slept)
    # The wait comes before the command that follows tick_day; opening the console takes 0.5 s.
    assert longest == {
        "tick_day 10": 0.5,
        "tick_day 1": 5.0,
        "tick_day 30": 1.0,
        "AI.Enabled": 5.0,
        "observe": 0.5,
        "tick_day 2": 0.5,
        "debug_mode": 1.0,
    }


def test_altered_command_is_reported_and_not_sent_again(tmp_path, monkeypatch):
    game, console = _game_with_console_line(tmp_path, monkeypatch)
    console.receive = lambda line: line.replace("gold", "god")
    with pytest.raises(PilotError) as failure:
        game.run("effect add_gold = 100", timeout=0.02)
    message = str(failure.value)
    assert "command not received by the game: effect add_gold = 100" in message
    assert "it received 'effect add_god = 100' instead; it was not sent again" in message
    assert console.sent == ["effect add_gold = 100"]
    assert game.history == []


def test_run_duplicate_sends_separator_first(tmp_path, monkeypatch):
    user_dir = tmp_path / "ck3"
    hist = user_dir / "console_history.txt"
    _write(hist, "AI.Enabled\n")
    mtime = [hist.stat().st_mtime_ns]
    debug_log_path = tmp_path / "debug.log"
    _write(debug_log_path, "")
    debug_log = DebugLog(debug_log_path)

    monkeypatch.setattr(game_mod.time, "sleep", lambda _: None)

    guardian = Guardian(user_dir, tmp_path / "backups")
    game = Game(_FakeRunningProcess(), debug_log, guardian, tmp_path / "out", None)
    typed: list[str] = []
    game._keys = _FakeConsoleInput(_ck3_like_history(hist, typed, mtime))

    game.run("AI.Enabled")
    assert typed == [game_mod._DATE_PROBES[0], "AI.Enabled"]
    assert [cmd for _, cmd in game.history] == [game_mod._DATE_PROBES[0], "AI.Enabled"]
    assert debug_log_path.read_text(encoding="utf-8") == ""


def test_run_duplicate_of_probe_uses_other_probe(tmp_path, monkeypatch):
    user_dir = tmp_path / "ck3"
    hist = user_dir / "console_history.txt"
    _write(hist, f"{game_mod._DATE_PROBES[0]}\n")
    mtime = [hist.stat().st_mtime_ns]
    debug_log = DebugLog(tmp_path / "debug.log")

    monkeypatch.setattr(game_mod.time, "sleep", lambda _: None)

    guardian = Guardian(user_dir, tmp_path / "backups")
    game = Game(_FakeRunningProcess(), debug_log, guardian, tmp_path / "out", None)
    typed: list[str] = []
    game._keys = _FakeConsoleInput(_ck3_like_history(hist, typed, mtime))

    game.run(game_mod._DATE_PROBES[0])
    assert typed == [game_mod._DATE_PROBES[1], game_mod._DATE_PROBES[0]]
    assert [cmd for _, cmd in game.history] == [game_mod._DATE_PROBES[1], game_mod._DATE_PROBES[0]]


def test_run_duplicate_not_confirmed_raises(tmp_path, monkeypatch):
    user_dir = tmp_path / "ck3"
    hist = user_dir / "console_history.txt"
    _write(hist, "AI.Enabled\n")
    mtime = [hist.stat().st_mtime_ns]
    debug_log = DebugLog(tmp_path / "debug.log")

    orig_sleep = time.sleep
    monkeypatch.setattr(game_mod.time, "sleep", lambda s: orig_sleep(min(s, 0.02)))

    guardian = Guardian(user_dir, tmp_path / "backups")
    game = Game(_FakeRunningProcess(), debug_log, guardian, tmp_path / "out", None)
    typed: list[str] = []

    def _simulate_game(cmd: str) -> None:
        typed.append(cmd)
        if len(typed) == 1:
            with hist.open("a", encoding="utf-8") as f:
                f.write(f"{cmd}\n")
            mtime[0] += 1_000_000_000
            os.utime(hist, ns=(mtime[0], mtime[0]))

    game._keys = _FakeConsoleInput(_simulate_game)

    with pytest.raises(PilotError, match="command not received"):
        game.run("AI.Enabled", timeout=0.1)
    assert typed == [game_mod._DATE_PROBES[0], "AI.Enabled"]
    assert typed.count("AI.Enabled") == 1


def test_run_duplicate_separator_not_confirmed_sends_nothing_else(tmp_path, monkeypatch):
    user_dir = tmp_path / "ck3"
    hist = user_dir / "console_history.txt"
    _write(hist, "AI.Enabled\n")
    debug_log = DebugLog(tmp_path / "debug.log")

    orig_sleep = time.sleep
    monkeypatch.setattr(game_mod.time, "sleep", lambda s: orig_sleep(min(s, 0.02)))

    guardian = Guardian(user_dir, tmp_path / "backups")
    game = Game(_FakeRunningProcess(), debug_log, guardian, tmp_path / "out", None)
    typed: list[str] = []
    game._keys = _FakeConsoleInput(typed.append)

    with pytest.raises(PilotError, match="was not sent"):
        game.run("AI.Enabled", timeout=0.1)
    assert typed == [game_mod._DATE_PROBES[0]]
    assert game.history == []


def test_run_not_duplicate_sends_no_separator(tmp_path, monkeypatch):
    user_dir = tmp_path / "ck3"
    hist = user_dir / "console_history.txt"
    _write(hist, "observe\n")
    mtime = [hist.stat().st_mtime_ns]
    debug_log = DebugLog(tmp_path / "debug.log")

    monkeypatch.setattr(game_mod.time, "sleep", lambda _: None)

    guardian = Guardian(user_dir, tmp_path / "backups")
    game = Game(_FakeRunningProcess(), debug_log, guardian, tmp_path / "out", None)
    typed: list[str] = []
    game._keys = _FakeConsoleInput(_ck3_like_history(hist, typed, mtime))

    game.run("AI.Enabled")
    assert typed == ["AI.Enabled"]
    assert [cmd for _, cmd in game.history] == ["AI.Enabled"]


def test_probe_date_after_repeated_probe(tmp_path, monkeypatch):
    user_dir = tmp_path / "ck3"
    hist = user_dir / "console_history.txt"
    _write(hist, f"{game_mod._DATE_PROBES[0]}\n")
    mtime = [hist.stat().st_mtime_ns]
    debug_log_path = tmp_path / "debug.log"
    _write(debug_log_path, "")

    monkeypatch.setattr(game_mod.time, "sleep", lambda _: None)
    monkeypatch.setattr(debug_log_mod.time, "sleep", lambda _: None)

    guardian = Guardian(user_dir, tmp_path / "backups")
    game = Game(_FakeRunningProcess(), DebugLog(debug_log_path), guardian, tmp_path / "out", None)
    typed: list[str] = []
    record_history = _ck3_like_history(hist, typed, mtime)

    def _simulate_game(cmd: str) -> None:
        record_history(cmd)
        if cmd in game_mod._DATE_PROBES:
            with debug_log_path.open("a", encoding="utf-8") as f:
                f.write("[00:00:00][D][effectimpl.cpp:973]: DATE: yes - 1066.9.15\n")

    game._keys = _FakeConsoleInput(_simulate_game)

    assert game._probe_date() == "1066.9.15"
    assert typed == [game_mod._DATE_PROBES[1], game_mod._DATE_PROBES[0]]


# --- Console replies ---------------------------------------------------------

_CMD_LINE = "[21:04:10][console.cpp:94]: Running console command: tick_day 1\n"


def _reply_line(reply: str) -> str:
    return f"[21:04:10][console.cpp:94]: {reply}\n"


def _game_with_log(tmp_path, monkeypatch, log_text: str, runs: int = 1) -> tuple[Game, Path]:
    """A Game whose debug.log holds ``log_text`` and whose history has ``runs`` x tick_day 1."""
    debug_log_path = tmp_path / "debug.log"
    _write(debug_log_path, log_text)
    orig_sleep = time.sleep
    monkeypatch.setattr(game_mod.time, "sleep", lambda s: orig_sleep(min(s, 0.01)))
    monkeypatch.setattr(debug_log_mod.time, "sleep", lambda s: orig_sleep(min(s, 0.01)))
    guardian = Guardian(tmp_path / "ck3", tmp_path / "backups")
    game = Game(_FakeRunningProcess(), DebugLog(debug_log_path), guardian, tmp_path / "out", None)
    game.history = [(time.time(), "tick_day 1")] * runs
    return game, debug_log_path


def test_response_removes_console_success_prefix(tmp_path, monkeypatch):
    log = _CMD_LINE + _reply_line("console_success: Game ticked 1 days.")
    game, _ = _game_with_log(tmp_path, monkeypatch, log)
    assert game.response("tick_day 1") == "Game ticked 1 days."


def test_response_keeps_other_reply_lines(tmp_path, monkeypatch):
    warning = "File 'run/x.txt' should be in utf8-bom encoding (will try to use it anyways)"
    log = _CMD_LINE.replace("tick_day 1", "run x.txt") + _reply_line(warning)
    game, _ = _game_with_log(tmp_path, monkeypatch, log, runs=0)
    game.history = [(time.time(), "run x.txt")]
    assert game.response("run x.txt") == warning


def test_response_to_repeated_command_reads_latest_run(tmp_path, monkeypatch):
    log = (
        _CMD_LINE
        + _reply_line("console_success: first")
        + "[21:04:11][console.cpp:94]: Running console command: tick_day 1\n"
        + _reply_line("console_success: second")
    )
    game, _ = _game_with_log(tmp_path, monkeypatch, log, runs=2)
    assert game.response("tick_day 1") == "second"


def test_response_waits_for_latest_run_not_yet_flushed(tmp_path, monkeypatch):
    game, log_path = _game_with_log(
        tmp_path, monkeypatch, _CMD_LINE + _reply_line("console_success: first"), runs=2
    )
    orig_read = game.debug_log.read
    reads = 0

    def _read_with_late_flush():
        nonlocal reads
        reads += 1
        if reads == 3:  # the second run reaches debug.log after response started waiting
            with log_path.open("a", encoding="utf-8") as f:
                f.write(_CMD_LINE + _reply_line("console_success: second"))
        return orig_read()

    monkeypatch.setattr(game.debug_log, "read", _read_with_late_flush)
    assert game.response("tick_day 1") == "second"
    assert reads >= 3


def test_response_times_out_instead_of_returning_previous_run(tmp_path, monkeypatch):
    game, _ = _game_with_log(
        tmp_path, monkeypatch, _CMD_LINE + _reply_line("console_success: first"), runs=2
    )
    with pytest.raises(LogTimeout):
        game.response("tick_day 1", timeout=0.1)


def test_response_tells_identical_command_lines_apart(tmp_path, monkeypatch):
    # Two runs in the same second give two identical lines in debug.log.
    log = (
        _CMD_LINE
        + _reply_line("console_success: first")
        + _CMD_LINE
        + _reply_line("console_success: second")
    )
    game, _ = _game_with_log(tmp_path, monkeypatch, log, runs=2)
    assert game.response("tick_day 1") == "second"
    game.history = game.history[:1]
    assert game.response("tick_day 1") == "first"


def test_response_without_run_reads_latest_line_present(tmp_path, monkeypatch):
    log = (
        _CMD_LINE
        + _reply_line("console_success: first")
        + _CMD_LINE
        + _reply_line("console_success: second")
    )
    game, _ = _game_with_log(tmp_path, monkeypatch, log, runs=0)
    assert game.response("tick_day 1") == "second"


def test_response_reports_command_without_log_line(tmp_path, monkeypatch):
    game, _ = _game_with_log(tmp_path, monkeypatch, "", runs=0)
    game.history = [(time.time(), "effect debug_log_date = yes")]
    with pytest.raises(LogTimeout) as exc_info:
        game.response("effect debug_log_date = yes", timeout=0.1)
    msg = str(exc_info.value)
    assert "effect debug_log_date = yes" in msg
    assert "no probe was sent" in msg
    assert "write no such line" not in msg


def test_response_reports_missing_reply_line(tmp_path, monkeypatch):
    game, _ = _game_with_log(tmp_path, monkeypatch, _CMD_LINE, runs=1)
    with pytest.raises(LogTimeout) as exc_info:
        game.response("tick_day 1", timeout=0.1)
    msg = str(exc_info.value)
    assert "no reply line" in msg
    assert "no probe was sent" in msg


def _patch_fast_clock(monkeypatch) -> None:
    """Patch monotonic clock and sleep so response() waits run without real delays."""
    now = [1000.0]

    def _monotonic() -> float:
        return now[0]

    def _sleep(seconds: float) -> None:
        now[0] += max(seconds, 0.0)

    monkeypatch.setattr(time, "monotonic", _monotonic)
    monkeypatch.setattr(time, "sleep", _sleep)


def _game_with_probe_harness(
    tmp_path: Path,
    monkeypatch,
    *,
    initial_log: str = "",
    initial_history: str = "observe\n",
    on_command=None,
) -> tuple[Game, Path, list[str]]:
    """Build a Game with simulated console_history.txt, debug.log, and fast clock."""
    _patch_fast_clock(monkeypatch)
    user_dir = tmp_path / "ck3"
    hist = user_dir / "console_history.txt"
    _write(hist, initial_history)
    mtime = [hist.stat().st_mtime_ns]
    debug_log_path = tmp_path / "debug.log"
    _write(debug_log_path, initial_log)
    guardian = Guardian(user_dir, tmp_path / "backups")
    game = Game(_FakeRunningProcess(), DebugLog(debug_log_path), guardian, tmp_path / "out", None)
    typed: list[str] = []
    record_history = _ck3_like_history(hist, typed, mtime)

    def _on_enter(cmd: str) -> None:
        record_history(cmd)
        if on_command is not None:
            on_command(cmd, debug_log_path)

    game._keys = _FakeConsoleInput(_on_enter)
    return game, debug_log_path, typed


def test_response_probes_when_command_and_reply_held_back(tmp_path, monkeypatch):
    def _on_cmd(cmd: str, log_path: Path) -> None:
        if cmd in game_mod._DATE_PROBES:
            with log_path.open("a", encoding="utf-8") as f:
                f.write("[21:04:10][console.cpp:94]: Running console command: AI.Enabled\n")
                f.write(_reply_line("console_success: Enabled"))
                f.write(f"[21:04:12][console.cpp:94]: Running console command: {cmd}\n")

    game, _, typed = _game_with_probe_harness(
        tmp_path,
        monkeypatch,
        initial_history="AI.Enabled\n",
        on_command=_on_cmd,
    )
    game.history = [HistoryEntry(time.time(), "AI.Enabled")]

    assert game.response("AI.Enabled", timeout=30) == "Enabled"
    assert typed == [game_mod._DATE_PROBES[0]]
    assert [(e.command, e.probe) for e in game.history] == [
        ("AI.Enabled", False),
        (game_mod._DATE_PROBES[0], True),
    ]


def test_response_probes_when_only_reply_held_back(tmp_path, monkeypatch):
    def _on_cmd(cmd: str, log_path: Path) -> None:
        if cmd in game_mod._DATE_PROBES:
            with log_path.open("a", encoding="utf-8") as f:
                f.write(_reply_line("console_success: Saved"))
                f.write(f"[21:04:12][console.cpp:94]: Running console command: {cmd}\n")

    game, _, typed = _game_with_probe_harness(
        tmp_path,
        monkeypatch,
        initial_log="[21:04:10][console.cpp:94]: Running console command: save ckpt\n",
        initial_history="save ckpt\n",
        on_command=_on_cmd,
    )
    game.history = [HistoryEntry(time.time(), "save ckpt")]

    assert game.response("save ckpt", timeout=30) == "Saved"
    assert typed == [game_mod._DATE_PROBES[0]]
    assert [(e.command, e.probe) for e in game.history] == [
        ("save ckpt", False),
        (game_mod._DATE_PROBES[0], True),
    ]


def test_response_does_not_probe_when_reply_already_present(tmp_path, monkeypatch):
    initial = (
        "[21:04:10][console.cpp:94]: Running console command: AI.Enabled\n"
        + _reply_line("console_success: Enabled")
    )
    game, _, typed = _game_with_probe_harness(
        tmp_path,
        monkeypatch,
        initial_log=initial,
        initial_history="AI.Enabled\n",
    )
    entry = HistoryEntry(time.time(), "AI.Enabled")
    game.history = [entry]

    assert game.response("AI.Enabled", timeout=30) == "Enabled"
    assert typed == []
    assert game.history == [entry]


def test_response_times_out_after_single_probe_when_nothing_arrives(tmp_path, monkeypatch):
    game, _, typed = _game_with_probe_harness(
        tmp_path,
        monkeypatch,
        initial_history="AI.Enabled\n",
    )
    game.history = [HistoryEntry(time.time(), "AI.Enabled")]

    with pytest.raises(LogTimeout) as exc_info:
        game.response("AI.Enabled", timeout=10)

    msg = str(exc_info.value)
    assert typed == [game_mod._DATE_PROBES[0]]
    assert "AI.Enabled" in msg
    assert "even after one 'effect debug_log_date = yes' probe" in msg
    assert "write no such line" not in msg


def test_response_times_out_after_single_probe_when_reply_never_arrives(tmp_path, monkeypatch):
    def _on_cmd(cmd: str, log_path: Path) -> None:
        if cmd in game_mod._DATE_PROBES:
            with log_path.open("a", encoding="utf-8") as f:
                f.write("[21:04:10][console.cpp:94]: Running console command: AI.Enabled\n")

    game, _, typed = _game_with_probe_harness(
        tmp_path,
        monkeypatch,
        initial_history="AI.Enabled\n",
        on_command=_on_cmd,
    )
    game.history = [HistoryEntry(time.time(), "AI.Enabled")]

    with pytest.raises(LogTimeout) as exc_info:
        game.response("AI.Enabled", timeout=10)

    msg = str(exc_info.value)
    assert typed == [game_mod._DATE_PROBES[0]]
    assert "no reply line" in msg
    assert "even after one 'effect debug_log_date = yes' probe" in msg


class _ConsoleLog:
    """What a paused CK3 writes to debug.log: the last reply is held back [T]."""

    def __init__(self) -> None:
        self.silent = False
        self.silent_after_line = False  # stop between the line of a command and its reply
        self.replies: dict[str, str] = {}
        self.held: list[str] = []
        self.errors = ""  # still written to debug.log during a silence [T]
        self.delay = 0.0  # seconds before the lines reach the file: a slow computer
        self.late: list[tuple[float, str]] = []

    def __call__(self, cmd: str, log_path: Path) -> None:
        with io.StringIO() as f:
            if not self.silent:
                f.writelines(self.held)
                f.write(f"[21:04:12][D][console.cpp:94]: Running console command: {cmd}\n")
                reply = self.replies.get(cmd, "ok")
                self.held = [f"[21:04:12][D][console.cpp:94]: console_success: {reply}\n"]
                if self.silent_after_line:
                    self.silent, self.held = True, []
            f.write(self.errors)
            self.late.append((time.monotonic() + self.delay, f.getvalue()))
        self.write(log_path)

    def write(self, log_path: Path) -> None:
        with log_path.open("a", encoding="utf-8") as file:
            while self.late and self.late[0][0] <= time.monotonic():
                file.write(self.late.pop(0)[1])


@pytest.fixture
def console(tmp_path, monkeypatch) -> tuple[Game, _ConsoleLog, list[str]]:
    log = _ConsoleLog()
    game, _, typed = _game_with_probe_harness(tmp_path, monkeypatch, on_command=log)
    game.error_log = DebugLog(tmp_path / "error.log")
    read = game.debug_log.read
    monkeypatch.setattr(game.debug_log, "read", lambda: (log.write(game.debug_log.path), read())[1])
    return game, log, typed


def _silent_response(game: Game, command: str, timeout: float = 60) -> float:
    """Expect ``LogSilent`` and return the seconds it took."""
    started = time.monotonic()
    with pytest.raises(LogSilent, match="debug.log is silent.*launch the game again"):
        game.response(command, timeout=timeout)
    return time.monotonic() - started


def test_response_names_a_log_silent_before_the_command(console):
    game, log, typed = console
    game.run("tick_day 1")
    log.silent = True
    game.run("AI.Enabled")
    assert _silent_response(game, "AI.Enabled") >= 60
    assert len(typed) == 3  # one probe


@pytest.mark.parametrize("errors", ["", "[21:04:13][E][war.cpp:9]: bad war\n  Error: x ]: y\n"])
def test_response_names_a_log_silent_before_the_reply(console, errors):
    game, log, _ = console
    log.silent_after_line = True
    log.errors = errors  # an error of the game is not the reply
    game.run("AI.Enabled")
    assert _silent_response(game, "AI.Enabled") >= 60


@pytest.mark.parametrize("mark", ["PUPPETKING|1a2b3c4d|1|is=yes", "PUPPETKING_DATE|1a2b|end=yes"])
def test_response_never_takes_a_line_of_puppet_king_for_the_reply(console, mark):
    game, log, _ = console
    log.errors = f"[21:04:12][E][jomini_effect_impl.cpp:444]: file: run/x.txt line: 9: {mark}\n"
    log.replies["AI.Enabled"] = "Enabled"
    game.run("AI.Enabled")
    assert game.response("AI.Enabled") == "Enabled"


def test_response_fails_sooner_once_the_silence_is_known(console):
    game, log, typed = console
    log.silent = True
    game.run("AI.Enabled")
    _silent_response(game, "AI.Enabled")
    game.run("tick_day 1")
    sent = len(typed)
    assert _silent_response(game, "tick_day 1") < 15
    assert len(typed) == sent + 1


def test_response_works_again_when_the_log_comes_back(console):
    game, log, _ = console
    log.replies["AI.Enabled"] = "Enabled"
    game.run("AI.Enabled")
    assert game.response("AI.Enabled") == "Enabled"
    log.silent, log.held = True, []
    game.run("AI.Enabled")
    _silent_response(game, "AI.Enabled")
    log.silent = False
    log.replies["AI.Enabled"] = "Disabled"
    game.run("AI.Enabled")  # its lines are fewer than its runs
    assert game.response("AI.Enabled") == "Disabled"
    game.run("AI.Enabled")
    assert game.response("AI.Enabled") == "Disabled"


def test_response_never_gives_the_reply_of_an_earlier_run(console):
    game, log, _ = console
    log.silent = True
    game.run("AI.Enabled")
    _silent_response(game, "AI.Enabled")
    log.silent = False
    game.run("AI.Enabled")
    assert game.response("AI.Enabled") == "ok"
    log.silent, log.held = True, []
    game.run("AI.Enabled")
    log.silent = False
    with pytest.raises(LogTimeout) as lost:  # the log is written again: not a silence
        game.response("AI.Enabled")
    assert not isinstance(lost.value, LogSilent)
    game.run("AI.Enabled")
    assert game.response("AI.Enabled") == "ok"


def test_response_to_a_command_sent_before_the_silence(console):
    game, log, _ = console
    log.replies["AI.Enabled"] = "Enabled"
    game.run("AI.Enabled")
    game.run("tick_day 1")
    log.silent = True
    game.run("observe")
    _silent_response(game, "observe")
    assert game.response("AI.Enabled") == "Enabled"


@pytest.mark.parametrize("silent", [False, True])
def test_response_does_not_call_a_short_wait_a_silence(console, silent):
    game, log, _ = console
    log.silent = True
    game.run("observe")
    if silent:
        _silent_response(game, "observe")
    with pytest.raises(LogTimeout) as short:
        game.response("observe", timeout=4)
    assert not isinstance(short.value, LogSilent)


@pytest.mark.parametrize("delay", [0, 1, 4, 6, 15, 40])
def test_response_does_not_call_a_slow_game_silent(console, delay):
    game, log, _ = console
    log.delay = delay
    log.replies = {"AI.Enabled": "Enabled", "tick_day 1": "Game ticked 1 days."}
    for command in ("AI.Enabled", "tick_day 1", "AI.Enabled"):
        game.run(command)
        assert game.response(command) == log.replies[command]
    game.run("observe")
    try:  # the wait can be too short, but this is not a silence
        assert game.response("observe", timeout=12) == "ok"
    except LogTimeout as late:
        assert not isinstance(late, LogSilent)
    assert game._silent_from is None


def test_response_waits_again_after_a_log_that_was_only_late(console):
    game, log, _ = console
    log.replies = {"AI.Enabled": "Enabled"}
    log.delay = 90  # later than any wait: taken for a silence
    game.run("AI.Enabled")
    _silent_response(game, "AI.Enabled")
    time.sleep(90)
    log.delay = 10
    log.replies = {"AI.Enabled": "Disabled"}
    game.run("AI.Enabled")
    assert game.response("AI.Enabled") == "Disabled"  # not the first reply either
    log.silent, log.held = True, []
    game.run("observe")
    assert _silent_response(game, "observe") >= 60
    assert _silent_response(game, "observe") < 15


def test_response_to_a_command_never_sent_is_not_a_silence(console):
    game, log, _ = console
    log.silent = True
    with pytest.raises(LogTimeout) as never:
        game.response("observe", timeout=20)
    assert not isinstance(never.value, LogSilent)


def test_response_of_a_closed_or_blocked_game_is_not_a_silence(console, monkeypatch):
    game, log, _ = console
    log.silent = True
    game.run("observe")
    monkeypatch.setattr(time, "time", time.monotonic)  # the clock moved by the fake sleep
    monkeypatch.setattr(game, "_type_command", lambda command: None)  # keys not received
    with pytest.raises(PilotError, match="not received"):
        game.response("observe")
    monkeypatch.setattr(game.process, "poll", lambda: 1, raising=False)
    with pytest.raises(PilotError):
        game.response("observe")


def test_response_keeps_an_error_line_as_the_reply(console):
    game, log, typed = console
    log.replies["run x.txt"] = "Executing effect"
    log.errors = "[21:04:13][E][x.cpp:9]: File 'run/x.txt' should be in utf8-bom encoding\n"
    game.run("run x.txt")
    log.errors = ""
    assert "utf8-bom" in game.response("run x.txt")


def test_response_never_takes_the_next_command_for_the_reply(console):
    game, log, _ = console
    log.silent_after_line = True
    game.run("AI.Enabled")
    log.silent = log.silent_after_line = False  # the reply was lost, then the log came back
    with pytest.raises(LogTimeout, match="no reply line") as lost:
        game.response("AI.Enabled")
    assert not isinstance(lost.value, LogSilent)


def test_a_silence_found_by_an_advance_is_known_to_response(console):
    game, log, _ = console
    log.silent = True
    game.run("observe")
    game._note_silence()
    assert _silent_response(game, "observe") < 15


def test_response_repeated_command_returns_second_reply_after_probe(tmp_path, monkeypatch):
    pending: list[str] = []
    replies = iter(["Enabled", "Disabled"])

    def _on_cmd(cmd: str, log_path: Path) -> None:
        if pending:
            with log_path.open("a", encoding="utf-8") as f:
                f.writelines(pending)
            pending.clear()
        if cmd == "AI.Enabled":
            pending.append("[21:04:10][console.cpp:94]: Running console command: AI.Enabled\n")
            pending.append(_reply_line(f"console_success: {next(replies)}"))
        elif cmd in game_mod._DATE_PROBES:
            with log_path.open("a", encoding="utf-8") as f:
                f.write(f"[21:04:12][console.cpp:94]: Running console command: {cmd}\n")

    game, _, typed = _game_with_probe_harness(tmp_path, monkeypatch, on_command=_on_cmd)

    game.run("AI.Enabled")
    game.run("AI.Enabled")
    assert game.response("AI.Enabled", timeout=30) == "Disabled"
    assert [(e.command, e.probe) for e in game.history] == [
        ("AI.Enabled", False),
        (game_mod._DATE_PROBES[0], True),
        ("AI.Enabled", False),
        (game_mod._DATE_PROBES[0], True),
    ]
    assert typed == [
        "AI.Enabled",
        game_mod._DATE_PROBES[0],
        "AI.Enabled",
        game_mod._DATE_PROBES[0],
    ]


def test_response_for_date_probe_sends_alternate_probe(tmp_path, monkeypatch):
    pending: list[str] = []

    def _on_cmd(cmd: str, log_path: Path) -> None:
        if pending:
            with log_path.open("a", encoding="utf-8") as f:
                f.writelines(pending)
            pending.clear()
        if cmd == game_mod._DATE_PROBES[0]:
            pending.append(f"[21:04:10][console.cpp:94]: Running console command: {cmd}\n")
            pending.append(_reply_line("console_success: ok"))

    game, _, typed = _game_with_probe_harness(tmp_path, monkeypatch, on_command=_on_cmd)

    game.run(game_mod._DATE_PROBES[0])
    assert game.response(game_mod._DATE_PROBES[0], timeout=30) == "ok"
    assert typed == [game_mod._DATE_PROBES[0], game_mod._DATE_PROBES[1]]
    assert [(e.command, e.probe) for e in game.history] == [
        (game_mod._DATE_PROBES[0], False),
        (game_mod._DATE_PROBES[1], True),
    ]


def test_response_probe_differs_from_last_command_so_no_separator(tmp_path, monkeypatch):
    pending: list[str] = []

    def _on_cmd(cmd: str, log_path: Path) -> None:
        if pending:
            with log_path.open("a", encoding="utf-8") as f:
                f.writelines(pending)
            pending.clear()
        if cmd == "AI.Enabled":
            pending.append(f"[21:04:10][console.cpp:94]: Running console command: {cmd}\n")
            pending.append(_reply_line("console_success: Enabled"))

    game, _, typed = _game_with_probe_harness(tmp_path, monkeypatch, on_command=_on_cmd)

    game.run("AI.Enabled")
    # The last command in history is the probe that alternation would pick next.
    game.history.append(HistoryEntry(time.time(), game_mod._DATE_PROBES[game._next_probe]))
    expected = game_mod._DATE_PROBES[1 - game._next_probe]
    assert game.response("AI.Enabled", timeout=30) == "Enabled"
    assert typed == ["AI.Enabled", expected]
    assert sum(1 for e in game.history if e.probe) == 1


def test_response_propagates_pilot_error_when_probe_fails(tmp_path, monkeypatch):
    game, _, _ = _game_with_probe_harness(
        tmp_path,
        monkeypatch,
        initial_history="AI.Enabled\n",
    )
    game.history = [HistoryEntry(time.time(), "AI.Enabled")]

    def _fail_run(cmd: str, timeout: float = 15, probe: bool = False) -> None:
        raise PilotError(f"command not received by the game: {cmd}")

    monkeypatch.setattr(game, "_run", _fail_run)

    with pytest.raises(PilotError, match="command not received"):
        game.response("AI.Enabled", timeout=10)


def test_history_probe_flag_for_run_separator_and_probe_date(tmp_path, monkeypatch):
    def _on_cmd(cmd: str, log_path: Path) -> None:
        if cmd in game_mod._DATE_PROBES:
            with log_path.open("a", encoding="utf-8") as f:
                f.write("[00:00:00][D][effectimpl.cpp:973]: DATE: yes - 1066.9.15\n")

    game, _, _ = _game_with_probe_harness(tmp_path, monkeypatch, on_command=_on_cmd)

    game.run("AI.Enabled")
    game.run("AI.Enabled")
    game.run(game_mod._DATE_PROBES[0])
    assert game._probe_date() == "1066.9.15"

    assert [(e.command, e.probe) for e in game.history] == [
        ("AI.Enabled", False),
        (game_mod._DATE_PROBES[0], True),
        ("AI.Enabled", False),
        (game_mod._DATE_PROBES[0], False),
        (game_mod._DATE_PROBES[1], True),
        (game_mod._DATE_PROBES[0], True),
    ]


# --- Discovery (Section 4.1 & 4.2) -------------------------------------------


def test_find_exe_env_wins(tmp_path, monkeypatch):
    custom = tmp_path / "custom" / "ck3.exe"
    monkeypatch.setenv("CK3_EXE", str(custom))
    monkeypatch.setattr(game_mod, "_steam_path", lambda: tmp_path / "steam", raising=False)
    assert find_exe() == custom


def test_find_exe_reads_library_folders(tmp_path, monkeypatch):
    monkeypatch.delenv("CK3_EXE", raising=False)
    steam_dir = tmp_path / "Steam"
    lib1 = tmp_path / "LibOne"
    lib2 = tmp_path / "LibTwo"
    target_exe = lib2 / "steamapps" / "common" / "Crusader Kings III" / "binaries" / "ck3.exe"
    _write(target_exe, "binary")
    vdf = (
        '"libraryfolders"\n'
        "{\n"
        '\t"0"\n'
        "\t{\n"
        f'\t\t"path"\t\t"{str(lib1).replace(chr(92), chr(92) * 2)}"\n'
        "\t}\n"
        '\t"1"\n'
        "\t{\n"
        f'\t\t"path"\t\t"{str(lib2).replace(chr(92), chr(92) * 2)}"\n'
        "\t}\n"
        "}\n"
    )
    _write(steam_dir / "steamapps" / "libraryfolders.vdf", vdf)
    monkeypatch.setattr(game_mod, "_steam_path", lambda: steam_dir, raising=False)
    assert find_exe() == target_exe


def test_find_exe_default_when_no_steam(monkeypatch):
    monkeypatch.delenv("CK3_EXE", raising=False)
    monkeypatch.setattr(game_mod, "_steam_path", lambda: None, raising=False)
    assert find_exe() == game_mod.DEFAULT_STEAM_EXE


def test_user_dir_env_wins(tmp_path, monkeypatch):
    custom = tmp_path / "custom_ck3"
    monkeypatch.setenv("CK3_USER_DIR", str(custom))
    monkeypatch.setattr(
        game_mod,
        "_known_documents_dir",
        lambda: tmp_path / "CloudDocs" / "Documents",
        raising=False,
    )
    assert find_user_dir() == custom


def test_user_dir_uses_known_folder(tmp_path, monkeypatch):
    monkeypatch.delenv("CK3_USER_DIR", raising=False)
    docs_dir = tmp_path / "CloudDocs" / "Documents"
    monkeypatch.setattr(game_mod, "_known_documents_dir", lambda: docs_dir, raising=False)
    assert find_user_dir() == docs_dir / "Paradox Interactive" / "Crusader Kings III"


# --- Console scancode override (Section 4.3) ---------------------------------


def test_console_scancode_override(tmp_path, monkeypatch):
    user_dir = tmp_path / "ck3"
    hist = user_dir / "console_history.txt"
    _write(hist, "observe\n")
    os.utime(hist, (time.time() - 10, time.time() - 10))
    debug_log = DebugLog(tmp_path / "debug.log")
    monkeypatch.setattr(game_mod.time, "sleep", lambda _: None)

    guardian = Guardian(user_dir, tmp_path / "backups")
    game = Game(
        _FakeRunningProcess(),
        debug_log,
        guardian,
        tmp_path / "out",
        None,
        console_scancode=0x2B,
    )

    def _simulate_game(cmd: str) -> None:
        with hist.open("a", encoding="utf-8") as f:
            f.write(f"{cmd}\n")

    fake_input = _FakeConsoleInput(_simulate_game)
    game._keys = fake_input
    game.run("tick_day 5")

    assert fake_input.scancodes[0] == 0x2B
    assert fake_input.scancodes[-1] == 0x2B


def test_console_scancode_rejects_out_of_range(tmp_path, monkeypatch):
    user_dir = tmp_path / "ck3"
    _write(user_dir / "save games" / "my_save.ck3", "meta_date=1066.9.15\n")
    monkeypatch.setattr(game_mod, "default_user_dir", lambda: user_dir)
    monkeypatch.setenv("CK3_EXE", str(tmp_path / "fake_ck3.exe"))
    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)

    for bad in (0, -1, 0x80, 0x100):
        with pytest.raises(ValueError):
            Game.launch("my_save", output=tmp_path / "out", console_scancode=bad)


# --- Launch safety guards (Section 4.5) --------------------------------------


@pytest.mark.parametrize(
    ("asked", "saves", "expected"),
    [
        ("MySave_1066_9", ["MySave_1066_09", "autosave"], "; did you mean: MySave_1066_09"),
        ("mysave", ["MySave_1", "MySave_2", "MySave_3", "MySave_4"], "; did you mean: "),
        ("Something", ["autosave"], ""),
        ("Something", [], ""),
        ("Something", None, ""),
        ("folder/autosave", ["autosave"], "; did you mean: autosave"),
        ("autosave.ck3", ["autosave"], "; give the name without .ck3 at the end: autosave"),
        ("AUTOSAVE.CK3", ["autosave"], "; give the name without .ck3 at the end: autosave"),
        (
            "autosav.ck3",
            ["autosave"],
            "; give the name without .ck3 at the end; did you mean: autosave",
        ),
        ("Something.ck3", [], "; give the name without .ck3 at the end"),
    ],
)
def test_launch_suggests_a_save_name(tmp_path, monkeypatch, asked, saves, expected):
    folder = tmp_path / "ck3" / "save games"
    folder.parent.mkdir()
    for name in saves or ():
        _write(folder / f"{name}.ck3", "meta_date=1066.9.15\n")
    if saves == []:
        folder.mkdir()
    monkeypatch.setattr(game_mod, "default_user_dir", lambda: folder.parent)
    monkeypatch.setenv("CK3_EXE", str(tmp_path / "fake_ck3.exe"))
    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)

    with pytest.raises(PilotError) as caught:
        Game.launch(asked, output=tmp_path / "output")
    start = f"save file not found: {folder / f'{asked}.ck3'}"
    message = str(caught.value)
    if saves and len(saves) == 4:  # three names at most
        assert message.startswith(start + expected)
        assert message.count("MySave_") == 3
    else:
        assert message == start + expected
    assert not (tmp_path / "output").exists()


def test_launch_refuses_ironman_save(tmp_path, monkeypatch):
    user_dir = tmp_path / "ck3"
    save = user_dir / "save games" / "ironman_save.ck3"
    save.parent.mkdir(parents=True, exist_ok=True)
    save.write_bytes(b"SAV01030123456700000100\n\x00\x01\xff\xfePK\x03\x04binary_ironman")
    monkeypatch.setattr(game_mod, "default_user_dir", lambda: user_dir)
    monkeypatch.setenv("CK3_EXE", str(tmp_path / "fake_ck3.exe"))
    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)

    output = tmp_path / "output"
    with pytest.raises(PilotError, match="Ironman save"):
        Game.launch("ironman_save", output=output)
    assert not (output / "_guardian_backup").exists()


def test_launch_refuses_output_inside_save_games(tmp_path, monkeypatch):
    user_dir = tmp_path / "ck3"
    _write(user_dir / "save games" / "my_save.ck3", "meta_date=1066.9.15\n")
    monkeypatch.setattr(game_mod, "default_user_dir", lambda: user_dir)
    monkeypatch.setenv("CK3_EXE", str(tmp_path / "fake_ck3.exe"))
    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)

    bad_output = user_dir / "save games" / "run_out"
    with pytest.raises(PilotError, match="save games"):
        Game.launch("my_save", output=bad_output)
    assert not bad_output.exists()


def test_launch_refuses_low_disk_space(tmp_path, monkeypatch):
    user_dir = tmp_path / "ck3"
    save = user_dir / "save games" / "my_save.ck3"
    _write(save, "meta_date=1066.9.15\n" + ("x" * 1000))
    monkeypatch.setattr(game_mod, "default_user_dir", lambda: user_dir)
    monkeypatch.setenv("CK3_EXE", str(tmp_path / "fake_ck3.exe"))
    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)

    usage = shutil._ntuple_diskusage(total=10_000, used=9_500, free=500)
    monkeypatch.setattr(game_mod.shutil, "disk_usage", lambda _p: usage)

    output = tmp_path / "output"
    with pytest.raises(PilotError, match="disk space"):
        Game.launch("my_save", output=output)
    assert not (output / "_guardian_backup").exists()


# --- Mouse policy & background focus restoration -----------------------------


class _FakeAliveProcessWithWait:
    def __init__(self, pid: int = 4242):
        self.pid = pid
        self.returncode: int | None = None

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        self.returncode = 0
        return 0


def test_launch_unknown_mouse_policy_does_not_launch(tmp_path, monkeypatch):
    user_dir = tmp_path / "ck3"
    _write(user_dir / "save games" / "my_save.ck3", "meta_date=1066.9.15\n")
    monkeypatch.setattr(game_mod, "default_user_dir", lambda: user_dir)
    monkeypatch.setenv("CK3_EXE", str(tmp_path / "fake_ck3.exe"))
    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)

    def _fake_popen(*args, **kwargs):
        raise AssertionError("subprocess.Popen must not be called")

    monkeypatch.setattr(game_mod.subprocess, "Popen", _fake_popen)
    with pytest.raises(ValueError):
        Game.launch("my_save", output=tmp_path / "output", mouse_policy="unknown")


@pytest.mark.parametrize("background", [True, False])
def test_background_restores_foreground(tmp_path, monkeypatch, background):
    from puppetking import debug_log as debug_log_mod
    from puppetking import keys as keys_mod

    user_dir = tmp_path / f"ck3_{background}"
    save = user_dir / "save games" / "my_save.ck3"
    _write(save, "meta_date=1066.9.15\n")
    output = (tmp_path / f"output_{background}").resolve()
    debug_log_path = user_dir / "logs" / "debug.log"

    monkeypatch.setattr(game_mod, "default_user_dir", lambda: user_dir)
    monkeypatch.setenv("CK3_EXE", str(tmp_path / "fake_ck3.exe"))
    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)
    monkeypatch.setattr(game_mod.time, "sleep", lambda _: None)

    prev_hwnd = 101
    game_hwnd = 202
    restored: list[int] = []
    started = {"yes": False}

    class _FakeUser32:
        def GetForegroundWindow(self) -> int:
            return game_hwnd if started["yes"] else prev_hwnd

    monkeypatch.setattr(keys_mod, "user32", _FakeUser32())
    monkeypatch.setattr(keys_mod, "process_window", lambda pid: game_hwnd)

    def _fake_restore(hwnd: int) -> bool:
        restored.append(hwnd)
        return True

    monkeypatch.setattr(keys_mod, "restore_foreground", _fake_restore)

    sleep_calls = {"n": 0}

    def _fake_log_sleep(_):
        sleep_calls["n"] += 1
        if sleep_calls["n"] == 1:
            with debug_log_path.open("a", encoding="utf-8") as f:
                f.write("[00:00:01] Setting idler 'In Game'\n")

    monkeypatch.setattr(debug_log_mod.time, "sleep", _fake_log_sleep)

    def _fake_popen(*args, **kwargs):
        started["yes"] = True
        _write(debug_log_path, "[00:00:00] startup\n")
        return _FakeAliveProcessWithWait(pid=4242)

    monkeypatch.setattr(game_mod.subprocess, "Popen", _fake_popen)
    monkeypatch.setattr(
        game_mod.subprocess,
        "run",
        lambda *a, **kw: type("R", (), {"stdout": "", "returncode": 0})(),
    )

    with Game.launch("my_save", output=output, background=background) as game:
        assert game.hwnd == game_hwnd

    pilot_log = output / "pilot_log.txt"
    if background:
        assert prev_hwnd in restored
        assert pilot_log.is_file()
        assert "foreground restored" in pilot_log.read_text(encoding="utf-8")
    else:
        assert restored == []
        if pilot_log.exists():
            assert "foreground restored" not in pilot_log.read_text(encoding="utf-8")


def test_background_failure_logged_once_per_streak(tmp_path, monkeypatch):
    from puppetking import keys as keys_mod

    user_dir = tmp_path / "ck3"
    output = tmp_path / "output"
    guardian = Guardian(user_dir, tmp_path / "backups")
    game = Game(
        _FakeAliveProcessWithWait(pid=4242),
        DebugLog(tmp_path / "debug.log"),
        guardian,
        output,
        None,
    )
    game._background = True
    game._previous_window = 101
    game_hwnd = 202

    class _FakeUser32:
        def GetForegroundWindow(self) -> int:
            return game_hwnd

    monkeypatch.setattr(keys_mod, "user32", _FakeUser32())
    monkeypatch.setattr(keys_mod, "process_window", lambda pid: game_hwnd)

    outcomes = iter([False, False, False, True, False, False])
    monkeypatch.setattr(keys_mod, "restore_foreground", lambda hwnd: next(outcomes))

    assert game._restore_foreground_if_needed() is False
    assert game._restore_foreground_if_needed() is False
    assert game._restore_foreground_if_needed() is False

    lines = (output / "pilot_log.txt").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    assert "foreground not restored (game kept focus)" in lines[0]
    assert not any("foreground restored" in line for line in lines)

    assert game._restore_foreground_if_needed() is True
    assert game._restore_foreground_if_needed() is False
    assert game._restore_foreground_if_needed() is False

    lines = (output / "pilot_log.txt").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 3
    assert "foreground not restored (game kept focus)" in lines[0]
    assert "foreground restored" in lines[1]
    assert "foreground not restored (game kept focus)" in lines[2]


# --- Test steps & HistoryEntry -----------------------------------------------


def test_history_entry_tuple_compatibility():
    entry = HistoryEntry(123.5, "tick_day 1", "step_a")
    assert len(entry) == 2
    t, cmd = entry
    assert t == 123.5
    assert cmd == "tick_day 1"
    assert entry == (123.5, "tick_day 1")
    assert entry.time == 123.5
    assert entry.command == "tick_day 1"
    assert entry.step == "step_a"
    assert entry.step_path == ("step_a",)
    assert entry.probe is False
    assert "step='step_a'" in repr(entry)
    assert "step_path=('step_a',)" in repr(entry)
    assert "probe=False" in repr(entry)

    plain = HistoryEntry(1.0, "observe")
    assert plain.step is None
    assert plain.step_path == ()
    assert plain.probe is False

    nested = HistoryEntry(2.0, "tick_day 2", "b", ("a", "b"))
    assert nested.step == "b"
    assert nested.step_path == ("a", "b")
    assert nested.probe is False
    assert "step_path=('a', 'b')" in repr(nested)

    probed = HistoryEntry(3.0, "effect debug_log_date = yes", "b", ("a", "b"), probe=True)
    assert len(probed) == 2
    assert probed == (3.0, "effect debug_log_date = yes")
    assert probed.probe is True
    assert "probe=True" in repr(probed)


def test_game_step_records_history_and_nesting(tmp_path, monkeypatch):
    user_dir = tmp_path / "ck3"
    hist = user_dir / "console_history.txt"
    _write(hist, "init\n")
    os.utime(hist, (time.time() - 10, time.time() - 10))
    debug_log_path = tmp_path / "debug.log"
    _write(debug_log_path, "")
    debug_log = DebugLog(debug_log_path)
    monkeypatch.setattr(game_mod.time, "sleep", lambda _: None)

    output = tmp_path / "out"
    guardian = Guardian(user_dir, tmp_path / "backups")
    game = Game(_FakeRunningProcess(), debug_log, guardian, output, None)

    mtime = [hist.stat().st_mtime_ns]

    def _simulate_game(cmd: str) -> None:
        lines = hist.read_text(encoding="utf-8").splitlines()
        if lines and lines[-1].strip() == cmd.strip():
            with debug_log_path.open("a", encoding="utf-8") as f:
                f.write(f"[console.cpp:1] Running console command: {cmd}\n")
        else:
            with hist.open("a", encoding="utf-8") as f:
                f.write(f"{cmd}\n")
            # Coarse file clocks (as on CI) can leave mtime unchanged: move it 1 s forward.
            mtime[0] += 1_000_000_000
            os.utime(hist, ns=(mtime[0], mtime[0]))

    game._keys = _FakeConsoleInput(_simulate_game)

    assert game.current_step is None
    assert game.current_step_path == ()
    game.run("observe")
    assert game.history[-1].step is None
    assert game.history[-1].step_path == ()

    with game.step("outer"):
        assert game.current_step == "outer"
        assert game.current_step_path == ("outer",)
        game.run("tick_day 1")
        with game.step("inner"):
            assert game.current_step == "inner"
            assert game.current_step_path == ("outer", "inner")
            game.run("tick_day 2")
        assert game.current_step == "outer"
        assert game.current_step_path == ("outer",)
        game.run("tick_day 3")

    assert game.current_step is None
    assert game.current_step_path == ()
    assert [(e.command, e.step, e.step_path) for e in game.history] == [
        ("observe", None, ()),
        ("tick_day 1", "outer", ("outer",)),
        ("tick_day 2", "inner", ("outer", "inner")),
        ("tick_day 3", "outer", ("outer",)),
    ]
    log_text = (output / "pilot_log.txt").read_text(encoding="utf-8")
    assert "step start: outer" in log_text
    assert "step start: inner" in log_text
    assert "step end: inner" in log_text
    assert "step end: outer" in log_text


def test_game_step_restores_on_exception_and_rejects_blank(tmp_path):
    guardian = Guardian(tmp_path / "ck3", tmp_path / "backups")
    game = Game(
        _FakeRunningProcess(),
        DebugLog(tmp_path / "debug.log"),
        guardian,
        tmp_path / "out",
        None,
    )

    for bad in ("", "   ", "\t\n"):
        with pytest.raises(ValueError), game.step(bad):
            pass
    assert game.current_step is None
    assert game.current_step_path == ()

    with game.step("outer"):
        assert game.current_step_path == ("outer",)
        with pytest.raises(RuntimeError, match="boom"), game.step("inner"):
            assert game.current_step == "inner"
            assert game.current_step_path == ("outer", "inner")
            raise RuntimeError("boom")
        assert game.current_step == "outer"
        assert game.current_step_path == ("outer",)
    assert game.current_step is None
    assert game.current_step_path == ()


def test_history_entry_survives_copy_and_pickle():
    import copy
    import pickle

    from puppetking.game import HistoryEntry

    for is_probe in (False, True):
        entry = HistoryEntry(1.5, "tick_day 1", "s2", ("s1", "s2"), probe=is_probe)
        for clone in (
            copy.copy(entry),
            copy.deepcopy(entry),
            pickle.loads(pickle.dumps(entry)),  # noqa: S301  round-trip of our own object
        ):
            assert isinstance(clone, HistoryEntry)
            assert tuple(clone) == (1.5, "tick_day 1")
            assert clone.step == "s2"
            assert clone.step_path == ("s1", "s2")
            assert clone.probe is is_probe


# --- Save & check_date -------------------------------------------------------


def test_save_check_date_mismatch_raises_by_default(tmp_path, monkeypatch):
    user_dir = tmp_path / "ck3"
    output = tmp_path / "out"
    guardian = Guardian(user_dir, tmp_path / "backups")
    game = Game(
        _FakeRunningProcess(), DebugLog(tmp_path / "debug.log"), guardian, output, "1066.9.15"
    )
    monkeypatch.setattr(game_mod.time, "sleep", lambda _: None)

    def _fake_run(cmd: str) -> None:
        assert cmd == "save mismatch"
        _write(guardian.saves_dir / "mismatch.ck3", "meta_date=1067.1.1\n")

    monkeypatch.setattr(game, "run", _fake_run)

    with pytest.raises(PilotError, match=r"save date 1067\.1\.1 != expected date 1066\.9\.15"):
        game.save("mismatch")
    assert game.date == "1066.9.15"
    assert not (output / "mismatch.ck3").exists()


def test_save_check_date_false_accepts_mismatch_and_updates_date(tmp_path, monkeypatch):
    user_dir = tmp_path / "ck3"
    output = tmp_path / "out"
    guardian = Guardian(user_dir, tmp_path / "backups")
    game = Game(
        _FakeRunningProcess(), DebugLog(tmp_path / "debug.log"), guardian, output, "1066.9.15"
    )
    monkeypatch.setattr(game_mod.time, "sleep", lambda _: None)

    def _fake_run(cmd: str) -> None:
        assert cmd == "save failure_001"
        _write(guardian.saves_dir / "failure_001.ck3", "meta_date=1067.1.1\n")

    monkeypatch.setattr(game, "run", _fake_run)

    dest = game.save("failure_001", check_date=False)
    assert dest == output / "failure_001.ck3"
    assert dest.is_file()
    assert not (guardian.saves_dir / "failure_001.ck3").exists()
    assert game.date == "1067.1.1"


def _game_writing_saves(tmp_path, monkeypatch, run: str) -> Game:
    """A game whose console writes ``save games/<name>.ck3`` with ``run`` as its content."""
    guardian = Guardian(tmp_path / "ck3", tmp_path / "backups")
    game = Game(
        _FakeRunningProcess(),
        DebugLog(tmp_path / "debug.log"),
        guardian,
        tmp_path / "out",
        "1066.9.15",
    )
    monkeypatch.setattr(game_mod.time, "sleep", lambda _: None)

    def _fake_run(cmd: str, timeout: float = 15, probe: bool = False) -> None:
        name = cmd.removeprefix("save ")
        _write(guardian.saves_dir / f"{name}.ck3", f"meta_date=1066.9.15\n{run}\n")

    monkeypatch.setattr(game, "_run", _fake_run)
    return game


def test_save_keeps_a_player_save_already_in_the_output(tmp_path, monkeypatch):
    output = tmp_path / "out"
    _write(output / "campaign.ck3", "player save moved here by the guardian")
    game = _game_writing_saves(tmp_path, monkeypatch, "run")

    dest = game.save("campaign")

    assert dest == output / "campaign.ck3"
    assert "run" in dest.read_text(encoding="utf-8")
    kept = output / "campaign_kept1.ck3"
    assert kept.read_text(encoding="utf-8") == "player save moved here by the guardian"
    log = (output / "pilot_log.txt").read_text(encoding="utf-8")
    assert "campaign.ck3 already existed: kept as campaign_kept1.ck3" in log


def test_running_a_script_again_replaces_its_own_saves(tmp_path, monkeypatch):
    output = tmp_path / "out"
    for run in ("first", "second", "third"):
        dest = _game_writing_saves(tmp_path, monkeypatch, run).save("checkpoint")
        assert run in dest.read_text(encoding="utf-8")
    assert [p.name for p in output.glob("*.ck3")] == ["checkpoint.ck3"]


def test_save_retries_while_the_game_holds_the_file(tmp_path, monkeypatch):
    output = tmp_path / "out"
    _write(output / "campaign.ck3", "player")
    game = _game_writing_saves(tmp_path, monkeypatch, "run")
    real_replace = os.replace
    attempts = []

    def _busy(src, dest):
        if Path(dest).name == "campaign.ck3" and len(attempts) < 3:
            attempts.append(dest)
            raise PermissionError("in use")
        real_replace(src, dest)

    monkeypatch.setattr(safe_move.os, "replace", _busy)
    game.save("campaign")
    assert len(attempts) == 3
    assert sorted(p.name for p in output.glob("*.ck3")) == ["campaign.ck3", "campaign_kept1.ck3"]
    assert (output / "campaign_kept1.ck3").read_text(encoding="utf-8") == "player"


def test_save_works_when_the_output_is_on_another_drive(tmp_path, monkeypatch):
    game = _game_writing_saves(tmp_path, monkeypatch, "run")
    real_replace = os.replace

    def _other_drive(src, dest):
        if Path(src).parent != Path(dest).parent:
            raise OSError(errno.EXDEV, "not the same drive")
        real_replace(src, dest)

    monkeypatch.setattr(safe_move.os, "replace", _other_drive)
    dest = game.save("checkpoint")
    assert "run" in dest.read_text(encoding="utf-8")
    assert list(game.guardian.saves_dir.iterdir()) == []


@pytest.mark.parametrize(
    "command", ["save", "save campaign", "pause_and_save_on 1070.1.1", "observe; save campaign"]
)
def test_run_does_not_type_a_save_that_may_hit_a_player_save(tmp_path, monkeypatch, command):
    guardian = Guardian(tmp_path / "ck3", tmp_path / "backups")
    _write(guardian.saves_dir / "campaign.ck3", "player")
    guardian.protect()
    game = Game(
        _FakeRunningProcess(), DebugLog(tmp_path / "debug.log"), guardian, tmp_path / "out", None
    )
    typed: list[str] = []
    monkeypatch.setattr(game, "_type_command", typed.append)
    with pytest.raises(PilotError, match=r"not sent: .*game\.save.*game\.advance_to"):
        game.run(command, timeout=0)
    assert typed == []


@pytest.mark.parametrize("char", ["\n", "\r", "\b", "\t", "\x1b", "\u2028", "\u200b", "\U0001000d"])
def test_run_does_not_type_unsafe_characters(tmp_path, monkeypatch, char):
    guardian = Guardian(tmp_path / "ck3", tmp_path / "backups")
    game = Game(
        _FakeRunningProcess(), DebugLog(tmp_path / "debug.log"), guardian, tmp_path / "out", None
    )
    typed: list[str] = []
    monkeypatch.setattr(game, "_type_command", typed.append)
    with pytest.raises(ValueError, match="single non-empty line"):
        game.run(f"observe{char}save campaign", timeout=0)
    assert typed == []


def test_closing_again_after_another_game_keeps_the_player_autosave(tmp_path, monkeypatch):
    guardian = Guardian(tmp_path / "ck3", tmp_path / "backups")
    autosave = guardian.saves_dir / "autosave.ck3"
    _write(autosave, "before")
    guardian.protect()
    game = Game(
        _FakeStoppedProcess(), DebugLog(tmp_path / "debug.log"), guardian, tmp_path / "out", None
    )
    monkeypatch.setattr(game_mod.time, "sleep", lambda _: None)
    monkeypatch.setattr(game_mod, "is_game_running", lambda: True)
    with pytest.raises(PilotError, match="another CK3 instance"):
        game.close()
    _write(autosave, "played in the other window")

    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)
    report = game.close()
    assert autosave.read_text(encoding="utf-8") == "before"
    assert [p.read_text(encoding="utf-8") for p in report.kept] == ["played in the other window"]


def test_closing_again_after_another_game_leaves_a_dlc_load_it_cannot_move(tmp_path, monkeypatch):
    guardian = Guardian(tmp_path / "ck3", tmp_path / "backups")
    guardian.saves_dir.mkdir(parents=True)
    guardian.protect()
    dlc_load = guardian.user_dir / "dlc_load.json"
    game = Game(
        _FakeStoppedProcess(), DebugLog(tmp_path / "debug.log"), guardian, tmp_path / "out", None
    )
    game._dlc_load_created = dlc_load
    monkeypatch.setattr(game_mod.time, "sleep", lambda _: None)
    monkeypatch.setattr(game_mod, "is_game_running", lambda: True)
    with pytest.raises(PilotError, match="another CK3 instance"):
        game.close()
    _write(dlc_load, '{"enabled_mods": ["chosen by the player"]}')

    def _locked(*_args):
        raise PermissionError("open in the launcher")

    monkeypatch.setattr("puppetking.guardian.move_file", _locked)
    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)
    report = game.close()
    assert dlc_load.exists()
    assert any("could not move created dlc_load.json" in a for a in report.anomalies)


# --- Error log ---------------------------------------------------------------


def test_errors_returns_empty_without_error_log(tmp_path):
    guardian = Guardian(tmp_path / "ck3", tmp_path / "backups")
    game = Game(
        _FakeStoppedProcess(),
        DebugLog(tmp_path / "debug.log"),
        guardian,
        tmp_path / "out",
        None,
    )
    assert game.error_log is None
    assert game.errors() == []


def test_errors_reads_appended_lines_cumulatively_and_returns_copy(tmp_path):
    error_path = tmp_path / "error.log"
    _write(error_path, "old error before launch\n")
    error_log = DebugLog(error_path)
    error_log.skip_existing()

    guardian = Guardian(tmp_path / "ck3", tmp_path / "backups")
    game = Game(
        _FakeStoppedProcess(),
        DebugLog(tmp_path / "debug.log"),
        guardian,
        tmp_path / "out",
        None,
        error_log=error_log,
    )
    assert game.errors() == []

    with error_path.open("a", encoding="utf-8") as f:
        f.write("first error\n")
    first = game.errors()
    assert first == ["first error"]

    first.append("mutated")
    assert game.errors() == ["first error"]

    with error_path.open("a", encoding="utf-8") as f:
        f.write("second error\n")
    assert game.errors() == ["first error", "second error"]
    assert game.errors() == ["first error", "second error"]


def test_launch_skips_preexisting_error_log(tmp_path, monkeypatch):
    from puppetking import keys as keys_mod

    user_dir = tmp_path / "ck3"
    _write(user_dir / "save games" / "my_save.ck3", "meta_date=1066.9.15\n")
    error_log_path = user_dir / "logs" / "error.log"
    _write(error_log_path, "old line\n")
    debug_log_path = user_dir / "logs" / "debug.log"
    output = (tmp_path / "output").resolve()

    monkeypatch.setattr(game_mod, "default_user_dir", lambda: user_dir)
    monkeypatch.setenv("CK3_EXE", str(tmp_path / "fake_ck3.exe"))
    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)
    monkeypatch.setattr(game_mod.time, "sleep", lambda _: None)
    monkeypatch.setattr(keys_mod, "process_window", lambda pid: 202)

    sleep_calls = {"n": 0}

    def _fake_log_sleep(_):
        sleep_calls["n"] += 1
        if sleep_calls["n"] == 1:
            with debug_log_path.open("a", encoding="utf-8") as f:
                f.write("[00:00:01] Setting idler 'In Game'\n")

    monkeypatch.setattr(debug_log_mod.time, "sleep", _fake_log_sleep)

    def _fake_popen(*args, **kwargs):
        _write(debug_log_path, "[00:00:00] startup\n")
        return _FakeAliveProcessWithWait(pid=4242)

    monkeypatch.setattr(game_mod.subprocess, "Popen", _fake_popen)
    monkeypatch.setattr(
        game_mod.subprocess,
        "run",
        lambda *a, **kw: type("R", (), {"stdout": "", "returncode": 0})(),
    )

    with Game.launch("my_save", output=output, background=False) as game:
        assert game.errors() == []
        with error_log_path.open("a", encoding="utf-8") as f:
            f.write("new line\n")
        assert game.errors() == ["new line"]


# --- Advance & date probing --------------------------------------------------


def _game_for_advance(
    tmp_path: Path,
    monkeypatch,
    *,
    date: str | None = "1066.9.15",
    probe_dates: list[str] | None = None,
    probe_delay: float = 0.0,
) -> tuple[Game, list[str]]:
    orig_sleep = time.sleep
    debug_log_path = tmp_path / "debug.log"
    _write(debug_log_path, "")
    monkeypatch.setattr(game_mod.time, "sleep", lambda _: None)
    monkeypatch.setattr(debug_log_mod.time, "sleep", lambda _: None)
    guardian = Guardian(tmp_path / "ck3", tmp_path / "backups")
    game = Game(_FakeRunningProcess(), DebugLog(debug_log_path), guardian, tmp_path / "out", date)
    commands: list[str] = []
    remaining = list(probe_dates or [])

    def _fake_run(cmd: str, timeout: float = 15, probe: bool = False) -> None:
        commands.append(cmd)
        if cmd in game_mod._DATE_PROBES and remaining:
            if probe_delay:
                orig_sleep(probe_delay)
            next_date = remaining.pop(0) if len(remaining) > 1 else remaining[0]
            with debug_log_path.open("a", encoding="utf-8") as f:
                f.write(f"[00:00:00][D][effectimpl.cpp:973]: DATE: yes - {next_date}\n")

    monkeypatch.setattr(game, "_run", _fake_run)
    return game, commands


def test_advance_long_probes_until_target_and_alternates(tmp_path, monkeypatch):
    game, commands = _game_for_advance(
        tmp_path,
        monkeypatch,
        probe_dates=["1067.1.21", "1067.2.27", "1067.7.12"],
    )
    game.advance(300)
    assert game.date == "1067.7.12"
    assert commands == [
        "tick_day 300",
        game_mod._DATE_PROBES[0],
        game_mod._DATE_PROBES[1],
        game_mod._DATE_PROBES[0],
    ]


def test_advance_intermediate_then_target_uses_two_probes(tmp_path, monkeypatch):
    game, commands = _game_for_advance(
        tmp_path,
        monkeypatch,
        probe_dates=["1067.1.21", "1067.7.12"],
    )
    game.advance(300)
    assert game.date == "1067.7.12"
    assert commands == [
        "tick_day 300",
        game_mod._DATE_PROBES[0],
        game_mod._DATE_PROBES[1],
    ]


def test_advance_times_out_with_last_date_seen(tmp_path, monkeypatch):
    game, _ = _game_for_advance(
        tmp_path,
        monkeypatch,
        probe_dates=["1067.1.21"],
        probe_delay=0.05,
    )
    with pytest.raises(PilotError, match=r"1067\.7\.12.*last date seen: 1067\.1\.21"):
        game.advance(300, timeout=0.5)
    assert game.date is None


def test_advance_short_does_not_probe(tmp_path, monkeypatch):
    game, commands = _game_for_advance(tmp_path, monkeypatch)
    game.advance(10)
    assert commands == ["tick_day 10"]
    assert game.date == "1066.9.25"
    game.date = None
    game.advance(10)
    assert commands == ["tick_day 10", "tick_day 10"]
    assert game.date is None


def test_advance_unknown_date_probes_before_tick_day(tmp_path, monkeypatch):
    game, commands = _game_for_advance(
        tmp_path,
        monkeypatch,
        date=None,
        probe_dates=["1066.9.15", "1066.10.20", "1066.11.4"],
    )
    game.advance(50)
    assert game.date == "1066.11.4"
    assert commands == [
        game_mod._DATE_PROBES[0],
        "tick_day 50",
        game_mod._DATE_PROBES[1],
        game_mod._DATE_PROBES[0],
    ]


def test_advance_keeps_actual_date_when_past_target(tmp_path, monkeypatch):
    game, commands = _game_for_advance(
        tmp_path,
        monkeypatch,
        probe_dates=["1067.8.1"],
    )
    game.advance(300)
    assert game.date == "1067.8.1"
    assert commands == [
        "tick_day 300",
        game_mod._DATE_PROBES[0],
    ]


def test_advance_two_long_advances_never_hit_duplicate_path(tmp_path, monkeypatch):
    user_dir = tmp_path / "ck3"
    hist = user_dir / "console_history.txt"
    _write(hist, "observe\n")
    mtime = [hist.stat().st_mtime_ns]
    debug_log_path = tmp_path / "debug.log"
    _write(debug_log_path, "")
    monkeypatch.setattr(game_mod.time, "sleep", lambda _: None)
    monkeypatch.setattr(debug_log_mod.time, "sleep", lambda _: None)

    guardian = Guardian(user_dir, tmp_path / "backups")
    game = Game(
        _FakeRunningProcess(),
        DebugLog(debug_log_path),
        guardian,
        tmp_path / "out",
        "1066.9.15",
    )
    remaining = ["1066.10.1", "1066.10.15", "1066.11.1", "1066.11.14"]

    def _simulate_game(cmd: str) -> None:
        lines = [
            line.strip()
            for line in hist.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        assert not lines or lines[-1] != cmd.strip(), f"repeated command sent: {cmd!r}"
        with hist.open("a", encoding="utf-8") as f:
            f.write(f"{cmd}\n")
        mtime[0] += 1_000_000_000
        os.utime(hist, ns=(mtime[0], mtime[0]))
        if cmd in game_mod._DATE_PROBES and remaining:
            with debug_log_path.open("a", encoding="utf-8") as f:
                f.write(f"[00:00:00][D][effectimpl.cpp:973]: DATE: yes - {remaining.pop(0)}\n")

    game._keys = _FakeConsoleInput(_simulate_game)

    game.advance(30)
    assert game.date == "1066.10.15"
    game.advance(30)
    assert game.date == "1066.11.14"
    assert [e.command for e in game.history] == [
        "tick_day 30",
        game_mod._DATE_PROBES[0],
        game_mod._DATE_PROBES[1],
        "tick_day 30",
        game_mod._DATE_PROBES[0],
        game_mod._DATE_PROBES[1],
    ]
    assert [e.probe for e in game.history] == [False, True, True, False, True, True]


def test_advance_process_dies_during_wait(tmp_path, monkeypatch):
    debug_log_path = tmp_path / "debug.log"
    _write(debug_log_path, "")
    monkeypatch.setattr(game_mod.time, "sleep", lambda _: None)
    monkeypatch.setattr(debug_log_mod.time, "sleep", lambda _: None)

    proc = _FakeAliveProcessWithWait(pid=4242)
    guardian = Guardian(tmp_path / "ck3", tmp_path / "backups")
    game = Game(proc, DebugLog(debug_log_path), guardian, tmp_path / "out", "1066.9.15")

    def _fake_run(cmd: str, timeout: float = 15, probe: bool = False) -> None:
        if cmd in game_mod._DATE_PROBES:
            proc.returncode = 1

    monkeypatch.setattr(game, "_run", _fake_run)

    with pytest.raises(PilotError, match=r"game process exited \(code 1\)"):
        game.advance(300)
    assert game.date is None


def test_advance_picks_latest_date_when_lines_out_of_order(tmp_path, monkeypatch):
    debug_log_path = tmp_path / "debug.log"
    _write(debug_log_path, "")
    monkeypatch.setattr(game_mod.time, "sleep", lambda _: None)
    monkeypatch.setattr(debug_log_mod.time, "sleep", lambda _: None)

    guardian = Guardian(tmp_path / "ck3", tmp_path / "backups")
    game = Game(
        _FakeRunningProcess(),
        DebugLog(debug_log_path),
        guardian,
        tmp_path / "out",
        "1066.9.15",
    )
    commands: list[str] = []

    def _fake_run(cmd: str, timeout: float = 15, probe: bool = False) -> None:
        commands.append(cmd)
        if cmd in game_mod._DATE_PROBES:
            with debug_log_path.open("a", encoding="utf-8") as f:
                f.write("[00:00:01][D][effectimpl.cpp:973]: DATE: yes - 1067.7.12\n")
                f.write("[00:00:01][D][effectimpl.cpp:973]: DATE: yes - 1067.1.21\n")

    monkeypatch.setattr(game, "_run", _fake_run)

    game.advance(300)
    assert game.date == "1067.7.12"
    assert commands == ["tick_day 300", game_mod._DATE_PROBES[0]]


def test_advance_ignores_stale_date_line_before_probe(tmp_path, monkeypatch):
    game, commands = _game_for_advance(
        tmp_path,
        monkeypatch,
        probe_dates=["1067.1.21", "1067.7.12"],
    )
    _write(
        game.debug_log.path,
        "[00:00:00][D][effectimpl.cpp:973]: DATE: yes - 1068.1.1\n",
    )
    game.advance(300)
    assert game.date == "1067.7.12"
    assert commands == [
        "tick_day 300",
        game_mod._DATE_PROBES[0],
        game_mod._DATE_PROBES[1],
    ]


def test_advance_recovers_after_probe_log_timeout(tmp_path, monkeypatch):
    debug_log_path = tmp_path / "debug.log"
    _write(debug_log_path, "")
    monkeypatch.setattr(game_mod.time, "sleep", lambda _: None)
    monkeypatch.setattr(debug_log_mod.time, "sleep", lambda _: None)

    guardian = Guardian(tmp_path / "ck3", tmp_path / "backups")
    debug_log = DebugLog(debug_log_path)
    game = Game(_FakeRunningProcess(), debug_log, guardian, tmp_path / "out", "1066.9.15")
    commands: list[str] = []
    probes = 0

    def _fake_run(cmd: str, timeout: float = 15, probe: bool = False) -> None:
        nonlocal probes
        commands.append(cmd)
        if cmd in game_mod._DATE_PROBES:
            probes += 1
            if probes == 2:
                with debug_log_path.open("a", encoding="utf-8") as f:
                    f.write("[00:00:02][D][effectimpl.cpp:973]: DATE: yes - 1067.7.12\n")

    orig_wait_for = debug_log.wait_for
    wait_calls = 0

    def _fake_wait_for(*args, **kwargs):
        nonlocal wait_calls
        wait_calls += 1
        if wait_calls == 1:
            raise LogTimeout("no DATE line on first probe")
        return orig_wait_for(*args, **kwargs)

    monkeypatch.setattr(game, "_run", _fake_run)
    monkeypatch.setattr(debug_log, "wait_for", _fake_wait_for)

    game.advance(300)
    assert game.date == "1067.7.12"
    assert commands == [
        "tick_day 300",
        game_mod._DATE_PROBES[0],
        game_mod._DATE_PROBES[1],
    ]


def test_advance_long_then_save_with_date_check(tmp_path, monkeypatch):
    debug_log_path = tmp_path / "debug.log"
    _write(debug_log_path, "")
    monkeypatch.setattr(game_mod.time, "sleep", lambda _: None)
    monkeypatch.setattr(debug_log_mod.time, "sleep", lambda _: None)

    output = tmp_path / "out"
    guardian = Guardian(tmp_path / "ck3", tmp_path / "backups")
    game = Game(
        _FakeRunningProcess(),
        DebugLog(debug_log_path),
        guardian,
        output,
        "1066.9.15",
    )

    def _fake_run(cmd: str, timeout: float = 15, probe: bool = False) -> None:
        if cmd in game_mod._DATE_PROBES:
            with debug_log_path.open("a", encoding="utf-8") as f:
                f.write("[00:00:06][D][effectimpl.cpp:973]: DATE: yes - 1067.7.12\n")
        elif cmd == "save after_300":
            _write(guardian.saves_dir / "after_300.ck3", "meta_date=1067.7.12\n")

    monkeypatch.setattr(game, "_run", _fake_run)

    game.advance(300)
    assert game.date == "1067.7.12"
    dest = game.save("after_300")
    assert dest == output / "after_300.ck3"
    assert dest.is_file()
    assert game.date == "1067.7.12"


def test_advance_to_passes_timeout(tmp_path, monkeypatch):
    game, _ = _game_for_advance(tmp_path, monkeypatch)
    calls: list[tuple[int, float | None]] = []

    def _fake_advance(days: int, timeout: float | None = None) -> None:
        calls.append((days, timeout))

    monkeypatch.setattr(game, "advance", _fake_advance)
    game.advance_to("1066.10.15", timeout=42.5)
    assert calls == [(30, 42.5)]


def test_advance_rejects_non_positive_days(tmp_path, monkeypatch):
    game, commands = _game_for_advance(tmp_path, monkeypatch)
    with pytest.raises(ValueError):
        game.advance(0)
    with pytest.raises(ValueError):
        game.advance(-5)
    assert commands == []


# --- Reload (issue #114) -----------------------------------------------------


class _FakePanelImage:
    """Image of the load menu once an entry was clicked; a crop keeps the same text."""

    size = (1920, 1080)
    width, height = size

    def crop(self, _zone):
        return self

    def resize(self, _size):
        return self


class _FakeReloadScreen:
    def __init__(
        self,
        *,
        load_game_results: list[tuple[int, int] | None] | None = None,
        find_load_game_result: tuple[int, int] | None = None,
        anchor_pos: tuple[int, int] | None = (707, 819),
        list_pages: list[list[tuple[str, tuple[int, int, int, int]]]] | None = None,
        panel_lines: list[str] | None = None,
        load_pos: tuple[int, int] | None = (1500, 900),
        failure_path: Path | None = None,
        close_reads: list[list[str] | BaseException] | None = None,
    ):
        self._load_game_results = (
            list(load_game_results) if load_game_results is not None else [(960, 540)]
        )
        self._find_load_game_result = find_load_game_result
        self.keys = None
        self.anchor_pos = anchor_pos
        self.list_pages = (
            list(list_pages)
            if list_pages is not None
            else [[("pk_lab", (360, 290, 80, 20))]]
        )
        self.page_index = 0
        self.panel_lines = (
            list(panel_lines) if panel_lines is not None else ["Filename: pk_lab", "Load"]
        )
        self.load_pos = load_pos
        self.failure_path = failure_path
        self._close_reads = list(close_reads) if close_reads is not None else None
        self.fresh_reads: int = 0
        self.saved_failures: list[object] = []
        self._panel_img = _FakePanelImage()
        self.mouse: _FakeReloadMouse | None = None
        self.panels: list[list[str]] | None = None  # one per click on the save entry

    def _menu_result(self) -> tuple[int, int] | None:
        # load_game_results[k] is what the screen shows after the (k+1)-th Escape.
        escapes = len(self.keys.scancodes) if self.keys is not None else 1
        idx = escapes - 1
        if 0 <= idx < len(self._load_game_results):
            return self._load_game_results[idx]
        return None

    def advance_page(self) -> None:
        if self.page_index + 1 < len(self.list_pages):
            self.page_index += 1

    def capture(self):
        if self.mouse is not None and self.mouse.loans:
            if self.mouse.loans[-1][0] in ("reload: click save entry", "reload: click Load"):
                return self._panel_img
        return f"page-{self.page_index}"

    def positions(self, zone=None, image=None) -> list[tuple[str, tuple[int, int, int, int]]]:
        if image is not self._panel_img:
            return list(self.list_pages[self.page_index])
        items = []
        if self.panels is not None:
            opened = sum(reason == "reload: click save entry" for reason, _ in self.mouse.loans)
            self.panel_lines = self.panels[opened - 1]
        for row, line in enumerate(self.panel_lines):
            if line != "Load":
                items.append((line, (1200, 300 + 40 * row, 300, 20)))
            elif self.load_pos is not None:
                x, y = self.load_pos
                items.append((line, (x - 40, y - 10, 80, 20)))
        return items

    def wait_for_position(self, expected: str, timeout: float = 10.0, **_kwargs) -> tuple[int, int]:
        if expected == game_mod._RELOAD_LOAD_GAME:
            result = self._menu_result()
            if result is None:
                raise PilotError(f"text not found on screen after {timeout:g} s: {expected!r}")
            return result
        if expected == game_mod._RELOAD_LIST_ANCHOR:
            if self.anchor_pos is None:
                raise PilotError(f"text not found on screen after {timeout:g} s: {expected!r}")
            return self.anchor_pos
        raise PilotError(f"text not found on screen after {timeout:g} s: {expected!r}")

    def read(self, zone=None, image=None) -> list[str]:
        idx = self.fresh_reads
        self.fresh_reads += 1
        if not self._close_reads:
            return []
        entry = self._close_reads[min(idx, len(self._close_reads) - 1)]
        if isinstance(entry, BaseException):
            raise entry
        return list(entry)

    def find(self, expected: str, zone=None, image=None, **_kwargs) -> tuple[int, int] | None:
        if expected == game_mod._RELOAD_LOAD_GAME:
            if self._find_load_game_result is not None:
                return self._find_load_game_result
            return self._menu_result()
        return None

    def _save_failure(self, image) -> Path | None:
        self.saved_failures.append(image)
        return self.failure_path


class _FakeReloadMouse:
    def __init__(self, policy: str = "autonomous", on_click=None, on_scroll=None):
        self.policy = policy
        self.on_click = on_click
        self.on_scroll = on_scroll
        self.loans: list[tuple[str, tuple[int, int] | None]] = []
        self.clicks: list[tuple[int, int]] = []
        self.scrolls: list[tuple[int, int, int]] = []
        self.rest: tuple[int, int] | None = None

    @contextmanager
    def borrow(self, reason: str, max_duration: float = 3.0, *, park=None, always_park=False):
        assert always_park == (self.rest is not None and park == self.rest)
        self.loans.append((reason, park))
        mouse_ref = self

        class _FakeLoan:
            def click(self, x: int, y: int) -> None:
                mouse_ref.clicks.append((x, y))
                if mouse_ref.on_click is not None:
                    mouse_ref.on_click(len(mouse_ref.clicks), x, y)

            def scroll(self, x: int, y: int, notches: int) -> None:
                mouse_ref.scrolls.append((x, y, notches))
                if mouse_ref.on_scroll is not None:
                    mouse_ref.on_scroll(len(mouse_ref.scrolls), x, y, notches)

        yield _FakeLoan()


def _game_for_reload(
    tmp_path: Path,
    monkeypatch,
    *,
    initial_log: str = "[00:00:01] Setting idler 'In Game'\n",
    load_game_results: list[tuple[int, int] | None] | None = None,
    find_load_game_result: tuple[int, int] | None = None,
    anchor_pos: tuple[int, int] | None = (707, 819),
    list_pages: list[list[tuple[str, tuple[int, int, int, int]]]] | None = None,
    panel_lines: list[str] | None = None,
    load_pos: tuple[int, int] | None = (1500, 900),
    failure_path: Path | None = None,
    close_reads: list[list[str] | BaseException] | None = None,
    policy: str = "autonomous",
    on_click=None,
    save_name: str | None = "pk_lab",
    save_date: str | None = "1066.9.15",
    current_date: str | None = "1067.3.1",
    probe_date: str = "1066.9.15",
):
    debug_log_path = tmp_path / "debug.log"
    _write(debug_log_path, initial_log)
    monkeypatch.setattr(game_mod.time, "sleep", lambda _: None)
    monkeypatch.setattr(debug_log_mod.time, "sleep", lambda _: None)
    monkeypatch.setattr(game_mod.mouse, "client_size", lambda hwnd: (1920, 1080))

    guardian = Guardian(tmp_path / "ck3", tmp_path / "backups")
    game = Game(
        _FakeRunningProcess(),
        DebugLog(debug_log_path),
        guardian,
        tmp_path / "out",
        current_date,
    )
    game.hwnd = 1234
    game.save_name = save_name
    game.save_date = save_date
    game._keys = _FakeConsoleInput(lambda _: None)
    fake_screen = _FakeReloadScreen(
        load_game_results=load_game_results,
        find_load_game_result=find_load_game_result,
        anchor_pos=anchor_pos,
        list_pages=list_pages,
        panel_lines=panel_lines,
        load_pos=load_pos,
        failure_path=failure_path,
        close_reads=close_reads,
    )
    fake_screen.keys = game._keys
    game.screen = fake_screen
    game.mouse = _FakeReloadMouse(
        policy=policy,
        on_click=on_click,
        on_scroll=lambda _n, _x, _y, _notches: fake_screen.advance_page(),
    )
    fake_screen.mouse = game.mouse
    monkeypatch.setattr(game, "_probe_date", lambda timeout=30: probe_date)
    return game, debug_log_path


def test_reload_leaves_the_pointer_at_its_place_of_rest(tmp_path, monkeypatch):
    def _on_click(click_num: int, _x: int, _y: int) -> None:
        if click_num == 3:
            with debug_log_path.open("a", encoding="utf-8") as f:
                f.write("[00:05:00] Setting idler 'Load Save'\n")
                f.write("[00:05:04] Setting idler 'In Game'\n")

    game, debug_log_path = _game_for_reload(tmp_path, monkeypatch, on_click=_on_click)
    game._pointer_rest = game.mouse.rest = (1610, 1056)
    game.reload()
    assert [park for _, park in game.mouse.loans] == [None, None, (1610, 1056)]


def test_reload_success(tmp_path, monkeypatch):
    def _on_click(click_num: int, _x: int, _y: int) -> None:
        if click_num == 3:
            with debug_log_path.open("a", encoding="utf-8") as f:
                f.write("[00:05:00] Setting idler 'Load Save'\n")
                f.write("[00:05:04] Setting idler 'In Game'\n")

    game, debug_log_path = _game_for_reload(tmp_path, monkeypatch, on_click=_on_click)
    game.reload()

    assert game._keys.scancodes == [game_mod.keys.SC_ESCAPE]
    assert game.mouse.scrolls == []
    assert game.mouse.clicks == [(960, 540), (400, 300), (1500, 900)]
    assert [park for _, park in game.mouse.loans] == [None, None, (960, -16)]
    assert game.date == "1066.9.15"


def test_reload_wrong_filename_does_not_click_load(tmp_path, monkeypatch):
    game, _ = _game_for_reload(
        tmp_path,
        monkeypatch,
        panel_lines=["Filename: other_save", "Load"],
    )
    with pytest.raises(PilotError, match="wrong save"):
        game.reload()
    assert len(game.mouse.clicks) == 2


def test_reload_missing_save_entry_stops_after_first_click(tmp_path, monkeypatch):
    game, _ = _game_for_reload(
        tmp_path,
        monkeypatch,
        list_pages=[[("other_save", (360, 290, 80, 20))]],
    )
    with pytest.raises(PilotError):
        game.reload()
    assert len(game.mouse.clicks) == 1


def test_reload_keyboard_only_refused_before_any_key(tmp_path, monkeypatch):
    game, _ = _game_for_reload(tmp_path, monkeypatch, policy="keyboard_only")
    with pytest.raises(PilotError, match="keyboard_only"):
        game.reload()
    assert game._keys.scancodes == []
    assert game.mouse.clicks == []
    assert game.screen.fresh_reads == 0


def test_reload_missing_in_game_line_times_out_and_clears_date(tmp_path, monkeypatch):
    def _on_click(click_num: int, _x: int, _y: int) -> None:
        if click_num == 3:
            with debug_log_path.open("a", encoding="utf-8") as f:
                f.write("[00:05:00] Setting idler 'Load Save'\n")

    game, debug_log_path = _game_for_reload(tmp_path, monkeypatch, on_click=_on_click)
    with pytest.raises(PilotError, match="In Game"):
        game.reload(timeout=0.05)
    assert game.date is None
    assert game._keys.scancodes == [game_mod.keys.SC_ESCAPE]
    assert game.screen.fresh_reads == 0


def test_reload_ignores_in_game_line_before_start(tmp_path, monkeypatch):
    def _on_click(click_num: int, _x: int, _y: int) -> None:
        if click_num == 3:
            with debug_log_path.open("a", encoding="utf-8") as f:
                f.write("[00:05:00] Setting idler 'Load Save'\n")

    game, debug_log_path = _game_for_reload(
        tmp_path,
        monkeypatch,
        initial_log=(
            "[00:00:00] Setting idler 'Load Save'\n"
            "[00:00:01] Setting idler 'In Game'\n"
        ),
        on_click=_on_click,
    )
    with pytest.raises(PilotError, match="In Game"):
        game.reload(timeout=0.05)
    assert game.date is None


def test_reload_unknown_starting_save_sends_no_key(tmp_path, monkeypatch):
    game, _ = _game_for_reload(tmp_path, monkeypatch, save_name=None)
    with pytest.raises(PilotError, match="starting save unknown"):
        game.reload()
    assert game._keys.scancodes == []
    assert game.screen.fresh_reads == 0


def test_reload_mismatched_probed_date_raises_and_clears_date(tmp_path, monkeypatch):
    def _on_click(click_num: int, _x: int, _y: int) -> None:
        if click_num == 3:
            with debug_log_path.open("a", encoding="utf-8") as f:
                f.write("[00:05:00] Setting idler 'Load Save'\n")
                f.write("[00:05:04] Setting idler 'In Game'\n")

    game, debug_log_path = _game_for_reload(
        tmp_path,
        monkeypatch,
        on_click=_on_click,
        probe_date="1067.5.1",
    )
    with pytest.raises(PilotError, match="in-game date"):
        game.reload()
    assert game.date is None
    assert game._keys.scancodes == [game_mod.keys.SC_ESCAPE]
    assert game.screen.fresh_reads == 0


def test_reload_retries_escape_once_when_first_ignored(tmp_path, monkeypatch):
    def _on_click(click_num: int, _x: int, _y: int) -> None:
        if click_num == 3:
            with debug_log_path.open("a", encoding="utf-8") as f:
                f.write("[00:05:00] Setting idler 'Load Save'\n")
                f.write("[00:05:04] Setting idler 'In Game'\n")

    game, debug_log_path = _game_for_reload(
        tmp_path,
        monkeypatch,
        load_game_results=[None, (960, 540)],
        find_load_game_result=None,
        on_click=_on_click,
    )
    game.reload()

    assert game._keys.scancodes == [game_mod.keys.SC_ESCAPE, game_mod.keys.SC_ESCAPE]
    log_text = (game.output / "pilot_log.txt").read_text(encoding="utf-8")
    assert "reload: pause menu not open, sending Escape again" in log_text
    assert game.date == "1066.9.15"


def test_reload_late_pause_menu_sends_only_one_escape(tmp_path, monkeypatch):
    def _on_click(click_num: int, _x: int, _y: int) -> None:
        if click_num == 3:
            with debug_log_path.open("a", encoding="utf-8") as f:
                f.write("[00:05:00] Setting idler 'Load Save'\n")
                f.write("[00:05:04] Setting idler 'In Game'\n")

    game, debug_log_path = _game_for_reload(
        tmp_path,
        monkeypatch,
        load_game_results=[None],
        find_load_game_result=(960, 540),
        on_click=_on_click,
    )
    game.reload()

    assert game._keys.scancodes == [game_mod.keys.SC_ESCAPE]
    log_text = (game.output / "pilot_log.txt").read_text(encoding="utf-8")
    assert "sending Escape again" not in log_text
    assert game.mouse.clicks == [(960, 540), (400, 300), (1500, 900)]
    assert game.date == "1066.9.15"


def test_reload_stops_after_four_escapes_without_menu(tmp_path, monkeypatch):
    game, _ = _game_for_reload(
        tmp_path,
        monkeypatch,
        load_game_results=[None],
        find_load_game_result=None,
    )
    with pytest.raises(PilotError, match=r"text not found.*'Load Game'"):
        game.reload()
    assert game._keys.scancodes == [game_mod.keys.SC_ESCAPE] * 4
    assert game.mouse.clicks == []


class _WindowOnTop:
    """Pause menu that opens only once ``layers`` Escape presses closed what was on top.

    One more Escape closes the menu again, as in the game.
    """

    def __init__(self, layers: int):
        self.layers = layers
        self.presses = 0

    def is_menu_open(self) -> bool:
        return self.presses > self.layers and (self.presses - self.layers) % 2 == 1


@pytest.mark.parametrize("layers", [0, 1, 2, 3])
def test_reload_with_windows_open_presses_escape_until_the_menu(tmp_path, monkeypatch, layers):
    def _on_click(click_num: int, _x: int, _y: int) -> None:
        assert window.is_menu_open()
        if click_num == 3:
            with debug_log_path.open("a", encoding="utf-8") as f:
                f.write("[00:05:00] Setting idler 'Load Save'\n")
                f.write("[00:05:04] Setting idler 'In Game'\n")

    window = _WindowOnTop(layers)
    game, debug_log_path = _game_for_reload(
        tmp_path,
        monkeypatch,
        load_game_results=[None] * layers + [(960, 540)],
        close_reads=[["Character Finder"]],
        on_click=_on_click,
    )
    send_key = game._keys.key

    def _key(scancode: int) -> None:
        send_key(scancode)
        window.presses += scancode == game_mod.keys.SC_ESCAPE

    monkeypatch.setattr(game._keys, "key", _key)
    game.reload()

    assert window.presses == layers + 1
    assert game.date == "1066.9.15"
    log_text = (game.output / "pilot_log.txt").read_text(encoding="utf-8")
    assert log_text.count("read on screen: ['Character Finder']") == layers


def test_reload_reads_the_image_it_searched_before_each_further_escape(tmp_path, monkeypatch):
    game, _ = _game_for_reload(
        tmp_path, monkeypatch, load_game_results=[None], find_load_game_result=None
    )
    images: list[object] = []
    looked: list[tuple[str, object]] = []
    find, read = game.screen.find, game.screen.read

    def _capture():
        images.append(object())
        return images[-1]

    def _find(expected, zone=None, image=None, **kwargs):
        looked.append(("find", image))
        return find(expected, zone=zone, image=image, **kwargs)

    def _read(zone=None, image=None):
        looked.append(("read", image))
        return read(zone=zone, image=image)

    monkeypatch.setattr(game.screen, "capture", _capture)
    monkeypatch.setattr(game.screen, "find", _find)
    monkeypatch.setattr(game.screen, "read", _read)
    with pytest.raises(PilotError, match="text not found"):
        game.reload()

    reads = [i for i, (kind, image) in enumerate(looked) if kind == "read" and image is not None]
    assert len(reads) == 3
    assert all(looked[i - 1] == ("find", looked[i][1]) for i in reads)


def test_reload_scrolls_save_list_until_found(tmp_path, monkeypatch):
    def _on_click(click_num: int, _x: int, _y: int) -> None:
        if click_num == 3:
            with debug_log_path.open("a", encoding="utf-8") as f:
                f.write("[00:05:00] Setting idler 'Load Save'\n")
                f.write("[00:05:04] Setting idler 'In Game'\n")

    pages = [
        [("cloud_save_1", (560, 300, 200, 24))],
        [("cloud_save_2", (560, 300, 200, 24))],
        [("pk_lab", (560, 400, 120, 20))],
    ]
    game, debug_log_path = _game_for_reload(
        tmp_path,
        monkeypatch,
        anchor_pos=(707, 819),
        list_pages=pages,
        on_click=_on_click,
    )
    game.reload()

    assert game.mouse.scrolls == [(707, 519, 3), (707, 519, 3)]
    assert game.mouse.clicks == [(960, 540), (620, 410), (1500, 900)]
    assert game.date == "1066.9.15"


def test_reload_stops_when_save_list_does_not_move(tmp_path, monkeypatch):
    failure_img = tmp_path / "out" / "captures" / "failure_still.png"
    game, _ = _game_for_reload(
        tmp_path,
        monkeypatch,
        list_pages=[[("cloud_save_1", (560, 300, 200, 24))]],
        failure_path=failure_img,
    )
    with pytest.raises(PilotError, match="list did not move") as exc_info:
        game.reload()
    assert str(failure_img) in str(exc_info.value)
    assert len(game.mouse.scrolls) == 1
    assert len(game.mouse.clicks) == 1
    assert len(game.screen.saved_failures) == 1


def test_reload_stops_after_max_scrolls(tmp_path, monkeypatch):
    failure_img = tmp_path / "out" / "captures" / "failure_15.png"
    pages = [[(f"cloud_save_{i}", (560, 300, 200, 24))] for i in range(20)]
    game, _ = _game_for_reload(
        tmp_path,
        monkeypatch,
        list_pages=pages,
        failure_path=failure_img,
    )
    with pytest.raises(PilotError, match="after 15 scrolls") as exc_info:
        game.reload()
    assert str(failure_img) in str(exc_info.value)
    assert len(game.mouse.scrolls) == 15
    assert len(game.mouse.clicks) == 1
    assert len(game.screen.saved_failures) == 1


def test_reload_ignores_matching_line_below_anchor(tmp_path, monkeypatch):
    def _on_click(click_num: int, _x: int, _y: int) -> None:
        if click_num == 3:
            with debug_log_path.open("a", encoding="utf-8") as f:
                f.write("[00:05:00] Setting idler 'Load Save'\n")
                f.write("[00:05:04] Setting idler 'In Game'\n")

    pages = [
        [
            ("cloud_save_1", (560, 300, 200, 24)),
            ("pk_lab", (560, 840, 120, 20)),  # centre y=850 >= anchor_y=819
        ],
        [
            ("pk_lab", (560, 400, 120, 20)),  # centre y=410 < anchor_y=819
        ],
    ]
    game, debug_log_path = _game_for_reload(
        tmp_path,
        monkeypatch,
        anchor_pos=(707, 819),
        list_pages=pages,
        on_click=_on_click,
    )
    game.reload()

    assert game.mouse.scrolls == [(707, 519, 3)]
    assert game.mouse.clicks == [(960, 540), (620, 410), (1500, 900)]
    assert game.date == "1066.9.15"


# --- Reload menu cleanup (issue #117) ----------------------------------------


def test_reload_menu_visible():
    assert game_mod._reload_menu_visible(["Load Game"]) is True
    assert game_mod._reload_menu_visible(["Resume", "Load Game", "Exit"]) is True
    assert game_mod._reload_menu_visible(["Show lnvalid Savegames"]) is True
    assert game_mod._reload_menu_visible(["Load"]) is False
    assert game_mod._reload_menu_visible(["Load Game Info"]) is False
    assert game_mod._reload_menu_visible([]) is False


def test_reload_pause_menu_missing_runs_cleanup_without_extra_escape(tmp_path, monkeypatch):
    game, _ = _game_for_reload(
        tmp_path,
        monkeypatch,
        load_game_results=[None, None],
        find_load_game_result=None,
        close_reads=[[]],
    )
    with pytest.raises(PilotError, match=r"text not found.*'Load Game'") as exc_info:
        game.reload()
    assert "menu may still be open" not in str(exc_info.value)
    assert exc_info.value.__cause__ is None
    # One read in the log before each further Escape, then the cleanup finds no menu.
    assert game.screen.fresh_reads == 4
    assert game._keys.scancodes == [game_mod.keys.SC_ESCAPE] * 4
    assert game.date == "1067.3.1"


def test_reload_missing_save_closes_menus_until_clear(tmp_path, monkeypatch):
    failure_img = tmp_path / "out" / "captures" / "failure_still.png"
    game, _ = _game_for_reload(
        tmp_path,
        monkeypatch,
        list_pages=[[("cloud_save_1", (560, 300, 200, 24))]],
        failure_path=failure_img,
        close_reads=[["Show Invalid Savegames"], ["Load Game"], ["1066.9.15"]],
    )
    with pytest.raises(PilotError, match="list did not move") as exc_info:
        game.reload()
    assert str(exc_info.value) == (
        "save 'pk_lab' not found in the load list "
        f"(list did not move after scrolling); screenshot: {failure_img}"
    )
    assert exc_info.value.__cause__ is None
    assert game._keys.scancodes == [game_mod.keys.SC_ESCAPE] * 3
    assert game.screen.fresh_reads == 3
    log_text = (game.output / "pilot_log.txt").read_text(encoding="utf-8")
    assert "reload: read on the load menu: ['cloud_save_1']" in log_text
    assert log_text.count("reload: closing menus (Escape)") == 2
    assert game.date == "1067.3.1"


def _load_on_third_click(debug_log_path):
    def _on_click(click_num: int, _x: int, _y: int) -> None:
        if click_num == 3:
            with debug_log_path.open("a", encoding="utf-8") as f:
                f.write("[00:05:00] Setting idler 'Load Save'\n")
                f.write("[00:05:04] Setting idler 'In Game'\n")

    return _on_click


def test_reload_waits_for_the_panel_to_name_the_save(tmp_path, monkeypatch):
    game, _ = _game_for_reload(
        tmp_path, monkeypatch, on_click=_load_on_third_click(tmp_path / "debug.log")
    )
    panel = game.screen.panel_lines
    images = 0

    def _capture():
        nonlocal images
        if len(game.mouse.clicks) >= 2:
            images += 1
            game.screen.panel_lines = panel if images == 3 else ["Filename: other_save", "Load"]
        return capture()

    capture = game.screen.capture
    monkeypatch.setattr(game.screen, "capture", _capture)
    game.reload()
    assert images == 3
    assert game.mouse.clicks[2] == (1500, 900)
    assert game.screen.saved_failures == []


def test_reload_tolerates_look_alikes(tmp_path, monkeypatch):
    game, _ = _game_for_reload(
        tmp_path,
        monkeypatch,
        panel_lines=["Filename: pk lab", "Load"],
        on_click=_load_on_third_click(tmp_path / "debug.log"),
    )
    _write(game.guardian.saves_dir / "pk_lab.ck3", "x")
    game.reload()
    log_text = (game.output / "pilot_log.txt").read_text(encoding="utf-8")
    assert "reload: save name read as ['pk lab'" in log_text
    assert len(game.mouse.clicks) == 3


def test_reload_reads_an_italic_name(tmp_path, monkeypatch):
    game, _ = _game_for_reload(
        tmp_path,
        monkeypatch,
        panel_lines=["Fi/ename: pk_/ab", "Load"],
        on_click=_load_on_third_click(tmp_path / "debug.log"),
    )
    for name in ("pk_lab", "demo"):
        _write(game.guardian.saves_dir / f"{name}.ck3", "x")
    game.reload()
    assert len(game.mouse.clicks) == 3


def test_reload_says_when_an_italic_name_may_be_another_save(tmp_path, monkeypatch):
    game, _ = _game_for_reload(tmp_path, monkeypatch, panel_lines=["Fi/ename: pk_/ab", "Load"])
    for name in ("pk_lab", "pk_tab"):
        _write(game.guardian.saves_dir / f"{name}.ck3", "x")
    with pytest.raises(PilotError, match="not read clearly.*'pk_/ab'.*a name of its own"):
        game.reload()
    assert len(game.mouse.clicks) == 2


def test_reload_refuses_a_look_alike_save_before_any_key(tmp_path, monkeypatch):
    game, _ = _game_for_reload(tmp_path, monkeypatch)
    for name in ("pk_lab", "pk_1ab"):
        _write(game.guardian.saves_dir / f"{name}.ck3", "x")
    with pytest.raises(PilotError, match="'pk_lab' may be confused with 'pk_1ab'; rename"):
        game.reload()
    assert game._keys.scancodes == []
    assert game.mouse.clicks == []
    assert game.date == "1067.3.1"


def test_reload_says_when_the_save_name_is_not_clear(tmp_path, monkeypatch):
    game, _ = _game_for_reload(
        tmp_path, monkeypatch, panel_lines=["Filename: pk_lab", "Filename: pk_tab", "Load"]
    )
    with pytest.raises(PilotError, match="save name not read clearly.*'pk_lab' / 'pk_tab'"):
        game.reload()
    assert len(game.mouse.clicks) == 2


def test_reload_keeps_the_image_and_the_text_of_an_unreadable_menu(tmp_path, monkeypatch):
    failure_img = tmp_path / "out" / "captures" / "failure_menu.png"
    game, _ = _game_for_reload(
        tmp_path,
        monkeypatch,
        panel_lines=["F1l3n4m3 pk_lab", "Load"],
        failure_path=failure_img,
    )
    game.screen._find_load_game_result = (960, 540)
    with pytest.raises(PilotError, match="no 'Filename:' line") as exc_info:
        game.reload()
    assert str(exc_info.value).endswith(f"Load not clicked; screenshot: {failure_img}")
    assert game.screen.saved_failures == [game.screen._panel_img] * 2
    log_text = (game.output / "pilot_log.txt").read_text(encoding="utf-8")
    for zone in ("whole window", "(960, 0, 1920, 1080) x3", "(960, 0, 1920, 1080) x4"):
        assert f"reload: read on the load menu ({zone}): ['F1l3n4m3 pk_lab', 'Load']" in log_text


# What was read on 23 December 2026 when the panel stayed dark (CK3 1.21.2, 1366x768).
_DARK = ["King Boleslaw II", "Kingdom of Poland", "Oate: 15 September, 1066", "Delete Game", "Load"]
_CLOSED = [["Show Invalid Savegames"], ["Load Game"], []]  # read by the cleanup of one try
_SECOND_TRY = "reload: second try, no 'Filename:' line was read on the load menu"


def _game_with_panels(tmp_path, monkeypatch, *panels, close_reads=None):
    """A reload where the panel shows ``panels[n]`` in the try number ``n + 1``."""
    game, _ = _game_for_reload(
        tmp_path,
        monkeypatch,
        find_load_game_result=(960, 540),
        close_reads=_CLOSED * 2 if close_reads is None else close_reads,
    )
    game.screen.panels = [list(panel) for panel in panels]
    shots = []

    def _save_failure(image):
        game.screen.saved_failures.append(image)
        shots.append(tmp_path / f"failure_{len(shots) + 1}.png")
        return shots[-1]

    monkeypatch.setattr(game.screen, "_save_failure", _save_failure)
    marks = []
    monkeypatch.setattr(game, "_set_load_mark", lambda needed: marks.append("set") or "mark_1")
    monkeypatch.setattr(game, "_clear_load_mark", lambda mark: marks.append(f"clear {mark}"))
    monkeypatch.setattr(
        game, "_wait_logged_load", lambda _timeout, _start, mark: marks.append(f"wait {mark}")
    )
    return game, marks


def _log_text(game):
    return (game.output / "pilot_log.txt").read_text(encoding="utf-8")


def test_reload_tries_again_when_the_panel_was_too_dark(tmp_path, monkeypatch):
    game, marks = _game_with_panels(tmp_path, monkeypatch, _DARK, ["Filename: pk_lab", "Load"])
    game.reload()
    first = ["reload: click Load Game", "reload: click save entry"]
    assert [reason for reason, _ in game.mouse.loans] == [*first, *first, "reload: click Load"]
    assert game._keys.scancodes == [game_mod.keys.SC_ESCAPE] * 4  # open, close twice, open
    assert marks == ["set", "wait mark_1"]
    assert len(game.screen.saved_failures) == 1
    assert _log_text(game).count(_SECOND_TRY) == 1
    assert game.date == "1066.9.15"


def test_reload_second_try_ignores_lines_logged_before_it(tmp_path, monkeypatch):
    game, debug_log_path = _game_for_reload(
        tmp_path, monkeypatch, find_load_game_result=(960, 540)
    )
    game.screen.panels = [_DARK, ["Filename: pk_lab", "Load"]]

    def _close():  # lines held back since an earlier reload come out between the two tries
        with debug_log_path.open("a", encoding="utf-8") as f:
            f.write("Setting idler 'Load Save'\nSetting idler 'In Game'\n")
        return True

    monkeypatch.setattr(game, "_close_reload_menus", _close)
    with pytest.raises(PilotError, match="Load Save"):
        game.reload(timeout=0.05)
    assert len(game.mouse.clicks) == 5


def _slow_reading(game, monkeypatch, first_panel=None):
    """Reading an image of the panel takes 14 s; return the number of images of each try.

    ``first_panel`` is what the panel shows on the very first image only.
    """
    now, images, usual = [1000.0], [], game.screen.panels[0]
    check, read_selection = game._check_selected_save, game_mod.load_menu.read_selection

    def _check(menu_timeout):
        images.append(0)
        return check(menu_timeout)

    def _read_selection(*args):
        images[-1] += 1
        if first_panel is not None:
            game.screen.panels[0] = first_panel if images == [1] else usual
        now[0] += 14
        return read_selection(*args)

    monkeypatch.setattr(game_mod.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(game, "_check_selected_save", _check)
    monkeypatch.setattr(game_mod.load_menu, "read_selection", _read_selection)
    return images


@pytest.mark.parametrize("menu_timeout", [10, 0])
def test_reload_reads_a_second_image_when_the_first_took_too_long(
    tmp_path, monkeypatch, menu_timeout
):
    game, marks = _game_with_panels(tmp_path, monkeypatch, ["Filename: pk_lab", "Load"])
    images = _slow_reading(game, monkeypatch, _DARK)
    game.reload(menu_timeout=menu_timeout)
    assert images == [2]
    assert len(game.mouse.clicks) == 3
    assert marks == ["set", "wait mark_1"]
    assert game.screen.saved_failures == []
    assert _SECOND_TRY not in _log_text(game)


def test_reload_slow_and_dark_stops_after_two_images_in_each_try(tmp_path, monkeypatch):
    game, marks = _game_with_panels(tmp_path, monkeypatch, _DARK, _DARK)
    images = _slow_reading(game, monkeypatch)
    with pytest.raises(PilotError, match="both tries failed"):
        game.reload()
    assert images == [2, 2]
    assert len(game.mouse.clicks) == 4, "Load must not be clicked"
    assert marks == ["set", "clear mark_1"]


def test_reload_second_image_with_another_name_is_refused(tmp_path, monkeypatch):
    game, _ = _game_with_panels(tmp_path, monkeypatch, ["Filename: other_save", "Load"])
    images = _slow_reading(game, monkeypatch, _DARK)
    with pytest.raises(PilotError, match="^wrong save selected"):
        game.reload()
    assert images == [2]
    assert len(game.mouse.clicks) == 2, "Load must not be clicked"


def test_reload_dark_twice_says_that_both_tries_failed(tmp_path, monkeypatch):
    game, marks = _game_with_panels(tmp_path, monkeypatch, _DARK, _DARK)
    with pytest.raises(PilotError) as exc_info:
        game.reload()
    problem = "no 'Filename:' line on the load menu; Load not clicked; screenshot: "
    assert str(exc_info.value) == (
        f"both tries failed; first: {problem}{tmp_path / 'failure_1.png'}; "
        f"second: {problem}{tmp_path / 'failure_2.png'}"
    )
    assert type(exc_info.value) is PilotError
    assert len(game.mouse.clicks) == 4, "Load never clicked, and no third try"
    assert game._keys.scancodes == [game_mod.keys.SC_ESCAPE] * 6
    assert marks == ["set", "clear mark_1"]
    assert _log_text(game).count(_SECOND_TRY) == 1
    assert game.date == "1067.3.1"


@pytest.mark.parametrize(
    ("panel", "problem"),
    [
        (["Filename: other_save", "Load"], "wrong save selected"),
        (["Filename: pk_lab", "Filename: pk_tab", "Load"], "save name not read clearly"),
        (["Filename:", "Load"], "no 'Filename:' line"),
        (["Filename: pk_lab"], "'Load' button not found"),
    ],
)
def test_reload_does_not_try_again_when_a_label_was_read(tmp_path, monkeypatch, panel, problem):
    game, marks = _game_with_panels(
        tmp_path, monkeypatch, panel, ["Filename: pk_lab", "Load"]
    )
    with pytest.raises(PilotError, match=problem) as exc_info:
        game.reload()
    assert "both tries" not in str(exc_info.value)
    assert len(game.mouse.clicks) == 2
    assert marks == ["set", "clear mark_1"]
    assert _SECOND_TRY not in _log_text(game)


def test_reload_does_not_try_again_when_a_name_was_read_then_lost(tmp_path, monkeypatch):
    game, _ = _game_with_panels(tmp_path, monkeypatch, _DARK, ["Filename: pk_lab", "Load"])
    capture, images = game.screen.capture, 0

    def _capture():
        nonlocal images
        image = capture()
        if image is game.screen._panel_img:
            images += 1
            game.screen.panels[0] = ["Filename: other_save", "Load"] if images == 1 else _DARK
        return image

    monkeypatch.setattr(game.screen, "capture", _capture)
    with pytest.raises(PilotError, match="no 'Filename:' line"):
        game.reload()
    assert len(game.mouse.clicks) == 2
    assert _SECOND_TRY not in _log_text(game)


def test_reload_second_try_checks_the_name_again(tmp_path, monkeypatch):
    game, marks = _game_with_panels(
        tmp_path, monkeypatch, _DARK, ["Filename: other_save", "Load"]
    )
    with pytest.raises(PilotError, match="both tries failed; first: no .*; second: wrong save"):
        game.reload()
    assert len(game.mouse.clicks) == 4, "Load must not be clicked"
    assert marks == ["set", "clear mark_1"]


def test_reload_does_not_try_again_when_the_menus_stay_open(tmp_path, monkeypatch):
    game, marks = _game_with_panels(
        tmp_path,
        monkeypatch,
        _DARK,
        ["Filename: pk_lab", "Load"],
        close_reads=[["Show Invalid Savegames"]],
    )
    with pytest.raises(PilotError, match="no 'Filename:' line.*menu may still be open") as exc_info:
        game.reload()
    assert "both tries" not in str(exc_info.value)
    assert game._keys.scancodes == [game_mod.keys.SC_ESCAPE] * 4
    assert len(game.mouse.clicks) == 2
    assert marks == ["set", "clear mark_1"]
    assert _SECOND_TRY not in _log_text(game)


@pytest.mark.parametrize("refused_at", [1, 2, 3, 4, 5])
def test_reload_stops_when_the_mouse_is_refused(tmp_path, monkeypatch, refused_at):
    game, marks = _game_with_panels(tmp_path, monkeypatch, _DARK, ["Filename: pk_lab", "Load"])
    borrow, asked = game.mouse.borrow, []

    def _borrow(reason, *args, **kwargs):
        asked.append(reason)
        if len(asked) == refused_at:
            raise PilotError(f"mouse loan refused (Pause key): {reason}")
        return borrow(reason, *args, **kwargs)

    monkeypatch.setattr(game.mouse, "borrow", _borrow)
    with pytest.raises(PilotError, match="mouse loan refused") as exc_info:
        game.reload()
    assert len(asked) == refused_at, "not asked again after a refusal"
    assert ("both tries failed" in str(exc_info.value)) is (refused_at > 2)
    assert marks == ["set", "clear mark_1"]
    assert game.date == "1067.3.1"


@pytest.mark.parametrize("refusal", ["in use", "pause"])
@pytest.mark.parametrize("menus_closed", [True, False])
def test_reload_second_try_keeps_the_type_of_a_refused_loan(
    tmp_path, monkeypatch, refusal, menus_closed
):
    game, _ = _game_with_panels(
        tmp_path,
        monkeypatch,
        _DARK,
        ["Filename: pk_lab", "Load"],
        close_reads=_CLOSED * 2 if menus_closed else [*_CLOSED, ["Load Game"]],
    )
    borrow, asked = game.mouse.borrow, []

    def _borrow(reason, *args, **kwargs):
        asked.append(reason)
        if len(asked) == 3:
            raise MouseRefused(f"mouse loan refused: {reason}", refusal)
        return borrow(reason, *args, **kwargs)

    monkeypatch.setattr(game.mouse, "borrow", _borrow)
    with pytest.raises(PilotError, match="both tries failed") as exc_info:
        game.reload()
    assert isinstance(exc_info.value, MouseRefused) is menus_closed
    assert (exc_info.value if menus_closed else exc_info.value.__cause__).refusal == refusal


def test_reload_second_try_keeps_the_type_of_an_unexpected_error(tmp_path, monkeypatch):
    game, marks = _game_with_panels(tmp_path, monkeypatch, _DARK, _DARK)
    find, calls = game._find_save_entry, []

    def _find(timeout):
        calls.append(timeout)
        if len(calls) == 2:
            raise RuntimeError("unexpected failure")
        return find(timeout)

    monkeypatch.setattr(game, "_find_save_entry", _find)
    with pytest.raises(RuntimeError, match="unexpected failure") as exc_info:
        game.reload()
    assert len(exc_info.value.__notes__) == 1
    assert "the first one failed: no 'Filename:' line" in exc_info.value.__notes__[0]
    assert marks == ["set", "clear mark_1"]


def test_reload_second_try_does_not_press_escape_after_the_click_on_load(tmp_path, monkeypatch):
    game, _ = _game_with_panels(tmp_path, monkeypatch, _DARK, ["Filename: pk_lab", "Load"])

    def _not_loaded(*_args):
        raise PilotError("not loaded")

    monkeypatch.setattr(game, "_wait_logged_load", _not_loaded)
    with pytest.raises(PilotError, match="^not loaded$"):
        game.reload()
    assert game._keys.scancodes == [game_mod.keys.SC_ESCAPE] * 4
    assert game.date is None


def test_reload_wrong_filename_closes_menus_without_clicking_load(tmp_path, monkeypatch):
    game, _ = _game_for_reload(
        tmp_path,
        monkeypatch,
        panel_lines=["Filename: other_save", "Load"],
        close_reads=[["Show Invalid Savegames"], ["Load Game"], []],
    )
    with pytest.raises(PilotError, match="wrong save") as exc_info:
        game.reload()
    assert "menu may still be open" not in str(exc_info.value)
    assert exc_info.value.__cause__ is None
    assert game._keys.scancodes == [game_mod.keys.SC_ESCAPE] * 3
    assert len(game.mouse.clicks) == 2
    assert game.date == "1067.3.1"


def test_reload_missing_load_button_closes_menus(tmp_path, monkeypatch):
    game, _ = _game_for_reload(
        tmp_path,
        monkeypatch,
        load_pos=None,
        close_reads=[["Show Invalid Savegames"], []],
    )
    with pytest.raises(PilotError, match="'Load' button not found") as exc_info:
        game.reload()
    assert "menu may still be open" not in str(exc_info.value)
    assert exc_info.value.__cause__ is None
    assert game._keys.scancodes == [game_mod.keys.SC_ESCAPE] * 2
    assert len(game.mouse.clicks) == 2
    assert game.date == "1067.3.1"


def test_reload_menus_still_open_after_max_escapes(tmp_path, monkeypatch):
    failure_img = tmp_path / "out" / "captures" / "failure_open.png"
    game, _ = _game_for_reload(
        tmp_path,
        monkeypatch,
        list_pages=[[("cloud_save_1", (560, 300, 200, 24))]],
        failure_path=failure_img,
        close_reads=[["Show Invalid Savegames"]],
    )
    with pytest.raises(PilotError) as exc_info:
        game.reload()
    msg = str(exc_info.value)
    cause = exc_info.value.__cause__
    assert isinstance(cause, PilotError)
    assert msg.startswith(str(cause))
    assert "list did not move" in msg
    assert str(failure_img) in msg
    assert "the pause or load menu may still be open" in msg
    assert game._keys.scancodes == [game_mod.keys.SC_ESCAPE] * 4
    assert game.screen.fresh_reads == 4
    assert game.date == "1067.3.1"


def test_reload_cleanup_ocr_error_preserves_original_error(tmp_path, monkeypatch):
    game, _ = _game_for_reload(
        tmp_path,
        monkeypatch,
        panel_lines=["Filename: other_save", "Load"],
        close_reads=[PilotError("OCR worker dead")],
    )
    with pytest.raises(PilotError) as exc_info:
        game.reload()
    msg = str(exc_info.value)
    assert msg.startswith("wrong save selected in the load menu:")
    assert "the pause or load menu may still be open" in msg
    assert "OCR worker dead" not in msg
    assert isinstance(exc_info.value.__cause__, PilotError)
    assert "wrong save selected" in str(exc_info.value.__cause__)
    log_text = (game.output / "pilot_log.txt").read_text(encoding="utf-8")
    assert "reload: could not close menus: OCR worker dead" in log_text
    assert game._keys.scancodes == [game_mod.keys.SC_ESCAPE]
    assert game.date == "1067.3.1"


def test_reload_cleanup_key_error_preserves_original_error(tmp_path, monkeypatch):
    game, _ = _game_for_reload(
        tmp_path,
        monkeypatch,
        panel_lines=["Filename: other_save", "Load"],
        close_reads=[["Show Invalid Savegames"]],
    )
    orig_key = game._keys.key

    def _fail_on_cleanup(sc: int) -> None:
        if len(game._keys.scancodes) >= 1:
            raise OSError("PostMessage failed")
        orig_key(sc)

    monkeypatch.setattr(game._keys, "key", _fail_on_cleanup)
    with pytest.raises(PilotError) as exc_info:
        game.reload()
    msg = str(exc_info.value)
    assert msg.startswith("wrong save selected in the load menu:")
    assert "the pause or load menu may still be open" in msg
    assert "PostMessage failed" not in msg
    assert isinstance(exc_info.value.__cause__, PilotError)
    log_text = (game.output / "pilot_log.txt").read_text(encoding="utf-8")
    assert "reload: could not close menus: PostMessage failed" in log_text
    assert game._keys.scancodes == [game_mod.keys.SC_ESCAPE]
    assert game.date == "1067.3.1"


def test_reload_non_pilot_error_adds_note_when_menus_stay_open(tmp_path, monkeypatch):
    game, _ = _game_for_reload(
        tmp_path,
        monkeypatch,
        close_reads=[["Load Game"]],
    )

    def _boom(_timeout: float) -> tuple[int, int]:
        raise RuntimeError("unexpected failure")

    monkeypatch.setattr(game, "_find_save_entry", _boom)
    with pytest.raises(RuntimeError, match="unexpected failure") as exc_info:
        game.reload()
    assert exc_info.value.__notes__ == ["the pause or load menu may still be open"]
    assert game._keys.scancodes == [game_mod.keys.SC_ESCAPE] * 4
    assert game.date == "1067.3.1"


@pytest.mark.parametrize(
    ("close_reads", "escapes", "still_open"),
    [
        ([["Show Invalid Savegames"], ["Load Game"], []], 3, False),
        ([["Show Invalid Savegames"]], 4, True),
    ],
)
def test_reload_refused_loan_for_load_closes_menus(
    tmp_path, monkeypatch, close_reads, escapes, still_open
):
    game, _ = _game_for_reload(tmp_path, monkeypatch, close_reads=close_reads)
    borrow = game.mouse.borrow

    def _refuse_load(reason, *args, **kwargs):
        if reason == "reload: click Load":
            raise PilotError(f"mouse loan refused (mouse active after 30 s): {reason}")
        return borrow(reason, *args, **kwargs)

    monkeypatch.setattr(game.mouse, "borrow", _refuse_load)
    with pytest.raises(PilotError, match="mouse loan refused") as exc_info:
        game.reload()
    assert ("menu may still be open" in str(exc_info.value)) is still_open
    assert game._keys.scancodes == [game_mod.keys.SC_ESCAPE] * escapes
    assert len(game.mouse.clicks) == 2
    assert game.date == "1067.3.1", "nothing was loaded"


@pytest.mark.parametrize("refusal", ["in use", "pause"])
@pytest.mark.parametrize("refused_at", [1, 2, 3])
def test_reload_keeps_the_type_of_a_refused_loan(tmp_path, monkeypatch, refused_at, refusal):
    game, _ = _game_for_reload(tmp_path, monkeypatch, close_reads=[["Load Game"], []])
    borrow, asked = game.mouse.borrow, []

    def _borrow(reason, *args, **kwargs):
        asked.append(reason)
        if len(asked) == refused_at:
            raise MouseRefused(f"mouse loan refused: {reason}", refusal)
        return borrow(reason, *args, **kwargs)

    monkeypatch.setattr(game.mouse, "borrow", _borrow)
    with pytest.raises(MouseRefused) as exc_info:
        game.reload()
    assert exc_info.value.refusal == refusal
    assert len(asked) == refused_at
    assert game.date == "1067.3.1", "nothing was loaded"


def test_reload_refused_with_menus_left_open_is_not_a_mere_refusal(tmp_path, monkeypatch):
    game, _ = _game_for_reload(tmp_path, monkeypatch, close_reads=[["Load Game"]])

    def _refuse(reason, *_args, **_kwargs):
        raise MouseRefused(f"mouse loan refused: {reason}", "pause")

    monkeypatch.setattr(game.mouse, "borrow", _refuse)
    with pytest.raises(PilotError, match="menu may still be open") as exc_info:
        game.reload()
    assert not isinstance(exc_info.value, MouseRefused)
    assert exc_info.value.__cause__.refusal == "pause", "an experiment reads it"


def test_reload_stops_when_pause_is_pressed_after_the_click_on_load(tmp_path, monkeypatch):
    game, _ = _game_for_reload(tmp_path, monkeypatch)
    borrow = game.mouse.borrow

    @contextmanager
    def _borrow(reason, *args, **kwargs):
        with borrow(reason, *args, **kwargs) as loan:
            yield loan
        if reason == "reload: click Load":
            raise MouseRefused("mouse loan cut by Pause key", "pause")

    monkeypatch.setattr(game.mouse, "borrow", _borrow)
    with pytest.raises(MouseRefused) as exc_info:
        game.reload()
    assert exc_info.value.refusal == "pause"
    assert len(game.mouse.clicks) == 3
    assert game._keys.scancodes == [game_mod.keys.SC_ESCAPE], "the save may be loading"
    assert game.date is None


def test_reload_failure_after_load_click_skips_cleanup(tmp_path, monkeypatch):
    def _on_click_no_in_game(click_num: int, _x: int, _y: int) -> None:
        if click_num == 3:
            with log_a.open("a", encoding="utf-8") as f:
                f.write("[00:05:00] Setting idler 'Load Save'\n")

    game_a, log_a = _game_for_reload(
        tmp_path / "a",
        monkeypatch,
        on_click=_on_click_no_in_game,
        close_reads=[["Load Game"]],
    )
    with pytest.raises(PilotError, match="In Game") as exc_a:
        game_a.reload(timeout=0.05)
    assert "menu may still be open" not in str(exc_a.value)
    assert game_a._keys.scancodes == [game_mod.keys.SC_ESCAPE]
    assert game_a.screen.fresh_reads == 0
    assert game_a.date is None

    def _on_click_full(click_num: int, _x: int, _y: int) -> None:
        if click_num == 3:
            with log_b.open("a", encoding="utf-8") as f:
                f.write("[00:05:00] Setting idler 'Load Save'\n")
                f.write("[00:05:04] Setting idler 'In Game'\n")

    game_b, log_b = _game_for_reload(
        tmp_path / "b",
        monkeypatch,
        on_click=_on_click_full,
        probe_date="1067.5.1",
        close_reads=[["Load Game"]],
    )
    with pytest.raises(PilotError, match="in-game date") as exc_b:
        game_b.reload()
    assert "menu may still be open" not in str(exc_b.value)
    assert game_b._keys.scancodes == [game_mod.keys.SC_ESCAPE]
    assert game_b.screen.fresh_reads == 0
    assert game_b.date is None


# --- Step timings (issue #124) -----------------------------------------------


def _patch_timing_clocks(monkeypatch, values):
    from datetime import datetime, timedelta, timezone

    from puppetking import timing as timing_mod

    ticks = iter(values)
    fixed_now = datetime(2026, 12, 17, 10, 0, tzinfo=timezone(timedelta(hours=1)))
    monkeypatch.setattr(timing_mod, "_clock", lambda: next(ticks))
    monkeypatch.setattr(timing_mod, "_now", lambda: fixed_now)
    return fixed_now.isoformat(timespec="seconds")


def _game_for_timing_run(
    tmp_path: Path,
    monkeypatch,
    *,
    initial_history: str = "init\n",
    confirm: bool = True,
) -> tuple[Game, list[str]]:
    user_dir = tmp_path / "ck3"
    hist = user_dir / "console_history.txt"
    _write(hist, initial_history)
    mtime = [hist.stat().st_mtime_ns]
    debug_log_path = tmp_path / "debug.log"
    _write(debug_log_path, "")
    if confirm:
        monkeypatch.setattr(game_mod.time, "sleep", lambda _: None)
    else:
        orig_sleep = time.sleep
        monkeypatch.setattr(game_mod.time, "sleep", lambda s: orig_sleep(min(s, 0.01)))
    guardian = Guardian(user_dir, tmp_path / "backups")
    game = Game(
        _FakeRunningProcess(),
        DebugLog(debug_log_path),
        guardian,
        tmp_path / "out",
        "1066.9.15",
    )
    typed: list[str] = []
    if confirm:
        game._keys = _FakeConsoleInput(_ck3_like_history(hist, typed, mtime))
    else:
        game._keys = _FakeConsoleInput(typed.append)
    return game, typed


def test_timing_run_records_single_step(tmp_path, monkeypatch):
    from puppetking import timing as timing_mod

    expected_at = _patch_timing_clocks(monkeypatch, [10.0, 12.5])
    game, _ = _game_for_timing_run(tmp_path, monkeypatch)

    game.run("observe")

    assert len(game.timings) == 1
    rec = game.timings[0]
    assert rec.id == 1
    assert rec.parent is None
    assert rec.at == expected_at
    assert rec.kind == "run"
    assert rec.label == "observe"
    assert rec.ok is True
    assert rec.seconds == 2.5
    assert rec.pk == timing_mod.pk_version()


def test_timing_run_repeated_command_records_once(tmp_path, monkeypatch):
    _patch_timing_clocks(monkeypatch, [1.0, 4.0])
    game, typed = _game_for_timing_run(tmp_path, monkeypatch, initial_history="AI.Enabled\n")

    game.run("AI.Enabled")

    assert typed == [game_mod._DATE_PROBES[0], "AI.Enabled"]
    assert len(game.timings) == 1
    rec = game.timings[0]
    assert rec.kind == "run"
    assert rec.label == "AI.Enabled"
    assert rec.ok is True
    assert rec.seconds == 3.0


def test_timing_run_failure_records_ok_false(tmp_path, monkeypatch):
    _patch_timing_clocks(monkeypatch, [5.0, 6.25])
    game, _ = _game_for_timing_run(tmp_path, monkeypatch, confirm=False)

    with pytest.raises(PilotError, match="command not received"):
        game.run("observe", timeout=0.05)

    assert len(game.timings) == 1
    rec = game.timings[0]
    assert rec.kind == "run"
    assert rec.label == "observe"
    assert rec.ok is False
    assert rec.seconds == 1.25


def test_timing_response_with_probe_records_once(tmp_path, monkeypatch):
    def _on_cmd(cmd: str, log_path: Path) -> None:
        if cmd in game_mod._DATE_PROBES:
            with log_path.open("a", encoding="utf-8") as f:
                f.write("[21:04:10][console.cpp:94]: Running console command: AI.Enabled\n")
                f.write(_reply_line("console_success: Enabled"))
                f.write(f"[21:04:12][console.cpp:94]: Running console command: {cmd}\n")

    game, _, typed = _game_with_probe_harness(
        tmp_path,
        monkeypatch,
        initial_history="AI.Enabled\n",
        on_command=_on_cmd,
    )
    game.history = [HistoryEntry(time.time(), "AI.Enabled")]
    _patch_timing_clocks(monkeypatch, [2.0, 5.5])

    assert game.response("AI.Enabled", timeout=30) == "Enabled"
    assert typed == [game_mod._DATE_PROBES[0]]
    assert len(game.timings) == 1
    rec = game.timings[0]
    assert rec.kind == "response"
    assert rec.label == "AI.Enabled"
    assert rec.ok is True
    assert rec.seconds == 3.5


def test_timing_advance_short_and_long(tmp_path, monkeypatch):
    game, _ = _game_for_advance(
        tmp_path,
        monkeypatch,
        date="1066.9.15",
        probe_dates=["1066.10.20"],
    )
    _patch_timing_clocks(monkeypatch, [0.0, 2.0, 10.0, 25.0])

    game.advance(5)
    game.advance(30)

    assert len(game.timings) == 2
    short_rec, long_rec = game.timings
    assert short_rec.kind == "advance"
    assert short_rec.label == "advance 5"
    assert short_rec.days == 5
    assert short_rec.seconds == 2.0
    assert short_rec.seconds_per_day == pytest.approx(0.4)
    assert short_rec.ok is True

    assert long_rec.kind == "advance"
    assert long_rec.label == "advance 30"
    assert long_rec.days == 30
    assert long_rec.seconds == 15.0
    assert long_rec.seconds_per_day == pytest.approx(0.5)
    assert long_rec.ok is True

    with pytest.raises(ValueError):
        game.advance(0)
    assert len(game.timings) == 2


def test_timing_advance_to(tmp_path, monkeypatch):
    game, _ = _game_for_advance(
        tmp_path,
        monkeypatch,
        date="1066.9.15",
        probe_dates=["1066.10.15"],
    )
    _patch_timing_clocks(monkeypatch, [1.0, 16.0, 20.0, 20.5])

    game.advance_to("1066.10.15")
    game.advance_to("1066.10.15")

    assert len(game.timings) == 2
    moved, zero = game.timings
    assert moved.kind == "advance"
    assert moved.label == "advance_to 1066.10.15"
    assert moved.days == 30
    assert moved.seconds == 15.0
    assert moved.seconds_per_day == pytest.approx(0.5)
    assert moved.ok is True

    assert zero.kind == "advance"
    assert zero.label == "advance_to 1066.10.15"
    assert zero.days == 0
    assert zero.seconds == 0.5
    assert zero.seconds_per_day is None
    assert zero.ok is True


def test_timing_save(tmp_path, monkeypatch):
    user_dir = tmp_path / "ck3"
    output = tmp_path / "out"
    guardian = Guardian(user_dir, tmp_path / "backups")
    game = Game(
        _FakeRunningProcess(),
        DebugLog(tmp_path / "debug.log"),
        guardian,
        output,
        "1066.9.15",
    )
    monkeypatch.setattr(game_mod.time, "sleep", lambda _: None)
    _patch_timing_clocks(monkeypatch, [2.0, 5.5])

    def _fake_run(cmd: str, timeout: float = 15, probe: bool = False) -> None:
        assert cmd == "save ckpt"
        _write(guardian.saves_dir / "ckpt.ck3", "meta_date=1066.9.15\npayload_data\n")

    monkeypatch.setattr(game, "_run", _fake_run)

    dest = game.save("ckpt")

    assert len(game.timings) == 1
    rec = game.timings[0]
    assert rec.kind == "save"
    assert rec.label == "save ckpt"
    assert rec.save == "ckpt"
    assert rec.size_bytes == dest.stat().st_size
    assert rec.seconds == 3.5
    assert rec.ok is True


def test_timing_reload(tmp_path, monkeypatch):
    def _on_click(click_num: int, _x: int, _y: int) -> None:
        if click_num == 3:
            with debug_log_path.open("a", encoding="utf-8") as f:
                f.write("[00:05:00] Setting idler 'Load Save'\n")
                f.write("[00:05:04] Setting idler 'In Game'\n")

    game, debug_log_path = _game_for_reload(tmp_path, monkeypatch, on_click=_on_click)
    hist = tmp_path / "ck3" / "console_history.txt"
    _write(hist, "observe\n")
    mtime = [hist.stat().st_mtime_ns]
    typed: list[str] = []
    record_history = _ck3_like_history(hist, typed, mtime)

    def _on_enter(cmd: str) -> None:
        record_history(cmd)
        if cmd in game_mod._DATE_PROBES:
            with debug_log_path.open("a", encoding="utf-8") as f:
                f.write("[00:05:05][D][effectimpl.cpp:973]: DATE: yes - 1066.9.15\n")

    game._keys.on_enter = _on_enter
    monkeypatch.setattr(game, "_probe_date", Game._probe_date.__get__(game, Game))
    _patch_timing_clocks(monkeypatch, [10.0, 22.0])

    game.reload()

    assert typed == [game_mod._DATE_PROBES[0]]
    assert len(game.timings) == 1
    rec = game.timings[0]
    assert rec.kind == "reload"
    assert rec.label == "reload pk_lab"
    assert rec.save == "pk_lab"
    assert rec.seconds == 12.0
    assert rec.ok is True


def test_timing_close_and_second_close_noop(tmp_path, monkeypatch):
    user_dir = tmp_path / "ck3"
    backups = tmp_path / "backups"
    _write(user_dir / "save games" / "autosave.ck3", "player")
    guardian = Guardian(user_dir, backups)
    guardian.protect()
    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)
    monkeypatch.setattr(game_mod.time, "sleep", lambda _: None)
    _patch_timing_clocks(monkeypatch, [1.0, 3.0])

    game = Game(
        _FakeStoppedProcess(),
        DebugLog(tmp_path / "debug.log"),
        guardian,
        tmp_path / "out",
        None,
    )
    game.close()
    game.close()

    assert len(game.timings) == 1
    rec = game.timings[0]
    assert rec.kind == "close"
    assert rec.label == "close"
    assert rec.seconds == 2.0
    assert rec.ok is True


def test_timing_launch_success_and_missing_mod(tmp_path, monkeypatch):
    from puppetking import keys as keys_mod
    from puppetking import timing as timing_mod

    # Success with mods
    user_dir = tmp_path / "ck3_ok"
    _write(user_dir / "save games" / "my_save.ck3", "meta_date=1066.9.15\n")
    debug_log_path = user_dir / "logs" / "debug.log"
    output = (tmp_path / "out_ok").resolve()

    monkeypatch.setattr(game_mod, "default_user_dir", lambda: user_dir)
    monkeypatch.setenv("CK3_EXE", str(tmp_path / "fake_ck3.exe"))
    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)
    monkeypatch.setattr(game_mod.time, "sleep", lambda _: None)
    monkeypatch.setattr(keys_mod, "process_window", lambda pid: 202)

    sleep_calls = {"n": 0}

    def _fake_log_sleep(_):
        sleep_calls["n"] += 1
        if sleep_calls["n"] == 1:
            with debug_log_path.open("a", encoding="utf-8") as f:
                f.write("[00:00:01] Setting idler 'In Game'\n")

    monkeypatch.setattr(debug_log_mod.time, "sleep", _fake_log_sleep)

    def _fake_popen_ok(*args, **kwargs):
        _write(debug_log_path, "[00:00:00] startup\nMod:\nX Mod|mod/x.mod|Enabled\n")
        return _FakeAliveProcessWithWait(pid=4242)

    monkeypatch.setattr(game_mod.subprocess, "Popen", _fake_popen_ok)
    monkeypatch.setattr(
        game_mod.subprocess,
        "run",
        lambda *a, **kw: type("R", (), {"stdout": "", "returncode": 0})(),
    )
    _patch_timing_clocks(monkeypatch, [0.0, 0.5, 4.0, 4.0, 15.5, 20.0, 22.0])

    game = Game.launch("my_save", output=output, mods=("mod/x.mod",), background=False)
    expected_mods = timing_mod.mods_hash(("mod/x.mod",))
    assert len(game.timings) == 2
    launch_rec, load_rec = game.timings
    assert launch_rec.id == 1
    assert launch_rec.kind == "launch"
    assert launch_rec.label == "launch my_save"
    assert launch_rec.save == "my_save"
    assert launch_rec.mods == expected_mods
    assert launch_rec.seconds == 4.0
    assert launch_rec.ok is True

    assert load_rec.id == 2
    assert load_rec.kind == "load"
    assert load_rec.label == "load my_save"
    assert load_rec.save == "my_save"
    assert load_rec.mods == expected_mods
    assert load_rec.seconds == 11.5
    assert load_rec.ok is True
    game.close()

    # Missing mod: load fails with ok=False, followed by close record
    user_dir_fail = tmp_path / "ck3_fail"
    _write(user_dir_fail / "save games" / "my_save.ck3", "meta_date=1066.9.15\n")
    debug_log_fail = user_dir_fail / "logs" / "debug.log"
    output_fail = (tmp_path / "out_fail").resolve()
    monkeypatch.setattr(game_mod, "default_user_dir", lambda: user_dir_fail)

    sleep_calls_fail = {"n": 0}

    def _fake_log_sleep_fail(_):
        sleep_calls_fail["n"] += 1
        if sleep_calls_fail["n"] == 1:
            with debug_log_fail.open("a", encoding="utf-8") as f:
                f.write("[00:00:01] Setting idler 'In Game'\n")

    monkeypatch.setattr(debug_log_mod.time, "sleep", _fake_log_sleep_fail)

    def _fake_popen_fail(*args, **kwargs):
        _write(debug_log_fail, "[00:00:00] startup\nMod:\n")
        return _FakeAliveProcessWithWait(pid=4243)

    monkeypatch.setattr(game_mod.subprocess, "Popen", _fake_popen_fail)
    captured: list[Game] = []
    orig_close = Game.close

    def _spy_close(self):
        captured.append(self)
        return orig_close(self)

    monkeypatch.setattr(Game, "close", _spy_close)
    _patch_timing_clocks(monkeypatch, [0.0, 0.2, 3.0, 3.0, 9.0, 9.0, 11.0])

    with pytest.raises(PilotError, match="mod/x.mod"):
        Game.launch("my_save", output=output_fail, mods=("mod/x.mod",), background=False)

    assert len(captured) == 1
    assert [(r.id, r.kind, r.ok, r.save) for r in captured[0].timings] == [
        (1, "launch", True, "my_save"),
        (2, "load", False, "my_save"),
        (3, "close", True, None),
    ]
    assert captured[0].timings[1].seconds == 6.0
    assert captured[0].timings[2].seconds == 2.0


def test_timing_step_parenting_nesting_and_exception(tmp_path, monkeypatch):
    _patch_timing_clocks(monkeypatch, [0.0, 1.0, 3.0, 4.0, 6.0, 10.0])
    game, _ = _game_for_timing_run(tmp_path, monkeypatch)

    with game.step("A"):
        game.run("x")
        with pytest.raises(RuntimeError, match="boom"), game.step("B"):
            raise RuntimeError("boom")

    assert len(game.timings) == 3
    run_rec, inner_rec, outer_rec = game.timings

    assert outer_rec.id == 1
    assert outer_rec.parent is None
    assert outer_rec.kind == "step"
    assert outer_rec.label == "A"
    assert outer_rec.ok is True
    assert outer_rec.seconds == 10.0

    assert run_rec.id == 2
    assert run_rec.parent == outer_rec.id
    assert run_rec.kind == "run"
    assert run_rec.label == "x"
    assert run_rec.ok is True
    assert run_rec.seconds == 2.0

    assert inner_rec.id == 3
    assert inner_rec.parent == outer_rec.id
    assert inner_rec.kind == "step"
    assert inner_rec.label == "B"
    assert inner_rec.ok is False
    assert inner_rec.seconds == 2.0


def test_timing_listeners_and_error_isolation(tmp_path, monkeypatch):
    _patch_timing_clocks(monkeypatch, [0.0, 1.5])
    game, _ = _game_for_timing_run(tmp_path, monkeypatch)

    events: list[tuple] = []
    ended_only: list[object] = []

    class _Recorder:
        def on_step_start(self, kind: str, label: str) -> None:
            events.append(("start", kind, label))

        def on_step_end(self, record) -> None:
            events.append(("end", record))

    class _Broken:
        def on_step_start(self, kind: str, label: str) -> None:
            raise RuntimeError("secret start crash")

        def on_step_end(self, record) -> None:
            raise ValueError("secret end crash")

    class _EndOnly:
        def on_step_end(self, record) -> None:
            ended_only.append(record)

    game._listeners.extend([_Recorder(), _Broken(), _EndOnly()])

    game.run("x")

    assert len(game.timings) == 1
    rec = game.timings[0]
    assert events == [("start", "run", "x"), ("end", rec)]
    assert ended_only == [rec]

    log_text = (game.output / "pilot_log.txt").read_text(encoding="utf-8")
    assert "timing listener error in on_step_start: RuntimeError" in log_text
    assert "timing listener error in on_step_end: ValueError" in log_text
    assert "secret start crash" not in log_text
    assert "secret end crash" not in log_text


def test_timing_privacy_sanitizes_output_and_home_paths(tmp_path, monkeypatch):
    fake_home = tmp_path / "private_home"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))
    _patch_timing_clocks(monkeypatch, [0.0, 1.0])
    game, _ = _game_for_timing_run(tmp_path, monkeypatch)
    game.output = tmp_path / "session_output_dir"

    cmd = f"run {game.output / 'a.txt'} {fake_home / 'docs' / 'secret.txt'}"
    game.run(cmd)

    rec = game.timings[0]
    assert str(game.output) not in rec.label
    assert str(fake_home) not in rec.label
    serialized = json.dumps(rec.to_dict())
    assert "session_output_dir" not in serialized
    assert "private_home" not in serialized
    assert "a.txt" in serialized


def test_timing_property_returns_immutable_tuple(tmp_path, monkeypatch):
    _patch_timing_clocks(monkeypatch, [0.0, 1.0])
    game, _ = _game_for_timing_run(tmp_path, monkeypatch)

    assert isinstance(game.timings, tuple)
    assert not hasattr(game.timings, "append")

    before = game.timings
    game.run("observe")
    assert before == ()
    assert isinstance(game.timings, tuple)
    assert len(game.timings) == 1


def test_timing_save_field_strips_subfolders_for_launch_and_reload(tmp_path, monkeypatch):
    from puppetking import keys as keys_mod

    fake_home = tmp_path / "user_home"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))
    user_dir = fake_home / "ck3_dir"
    _write(user_dir / "save games" / "old" / "MySave.ck3", "meta_date=1066.9.15\n")
    debug_log_path = user_dir / "logs" / "debug.log"
    output = (tmp_path / "out_sub").resolve()

    monkeypatch.setattr(game_mod, "default_user_dir", lambda: user_dir)
    monkeypatch.setenv("CK3_EXE", str(tmp_path / "fake_ck3.exe"))
    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)
    monkeypatch.setattr(game_mod.time, "sleep", lambda _: None)
    monkeypatch.setattr(keys_mod, "process_window", lambda pid: 202)

    sleep_calls = {"n": 0}

    def _fake_log_sleep(_):
        sleep_calls["n"] += 1
        if sleep_calls["n"] == 1:
            with debug_log_path.open("a", encoding="utf-8") as f:
                f.write("[00:00:01] Setting idler 'In Game'\n")

    monkeypatch.setattr(debug_log_mod.time, "sleep", _fake_log_sleep)

    def _fake_popen(*args, **kwargs):
        _write(debug_log_path, "[00:00:00] startup\n")
        return _FakeAliveProcessWithWait(pid=4244)

    monkeypatch.setattr(game_mod.subprocess, "Popen", _fake_popen)
    monkeypatch.setattr(
        game_mod.subprocess,
        "run",
        lambda *a, **kw: type("R", (), {"stdout": "", "returncode": 0})(),
    )
    _patch_timing_clocks(monkeypatch, [0.0, 0.5, 3.0, 3.0, 10.0, 11.0, 12.0])

    game = Game.launch("old/MySave", output=output, background=False)
    assert game.save_name == "old/MySave"
    assert len(game.timings) == 2
    launch_rec, load_rec = game.timings
    assert launch_rec.kind == "launch"
    assert launch_rec.save == "MySave"
    assert launch_rec.label == "launch MySave"
    assert load_rec.kind == "load"
    assert load_rec.save == "MySave"
    assert load_rec.label == "load MySave"
    for rec in (launch_rec, load_rec):
        serialized = json.dumps(rec.to_dict())
        assert "old" not in serialized
        assert "user_home" not in serialized
        assert "ck3_dir" not in serialized
    game.close()

    def _on_click(click_num: int, _x: int, _y: int) -> None:
        if click_num == 3:
            with reload_log_path.open("a", encoding="utf-8") as f:
                f.write("[00:05:00] Setting idler 'Load Save'\n")
                f.write("[00:05:04] Setting idler 'In Game'\n")

    reload_game, reload_log_path = _game_for_reload(
        tmp_path / "reload_sub",
        monkeypatch,
        save_name="old/MySave",
        list_pages=[[("old/MySave", (360, 290, 80, 20))]],
        panel_lines=["Filename: old/MySave", "Load"],
        on_click=_on_click,
    )
    _patch_timing_clocks(monkeypatch, [1.0, 5.0])

    reload_game.reload()

    assert len(reload_game.timings) == 1
    reload_rec = reload_game.timings[0]
    assert reload_rec.kind == "reload"
    assert reload_rec.save == "MySave"
    assert reload_rec.label == "reload MySave"
    serialized_reload = json.dumps(reload_rec.to_dict())
    assert "old" not in serialized_reload
    assert "user_home" not in serialized_reload
    assert "reload_sub" not in serialized_reload


def test_timing_launch_closes_game_if_timing_setup_raises(tmp_path, monkeypatch):
    from puppetking import timing as timing_mod

    user_dir = tmp_path / "ck3_setup_err"
    _write(user_dir / "save games" / "my_save.ck3", "meta_date=1066.9.15\n")
    output = (tmp_path / "out_setup_err").resolve()

    monkeypatch.setattr(game_mod, "default_user_dir", lambda: user_dir)
    monkeypatch.setenv("CK3_EXE", str(tmp_path / "fake_ck3.exe"))
    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)
    monkeypatch.setattr(game_mod.time, "sleep", lambda _: None)
    monkeypatch.setattr(
        game_mod.subprocess,
        "Popen",
        lambda *a, **kw: _FakeAliveProcessWithWait(pid=4245),
    )
    monkeypatch.setattr(
        game_mod.subprocess,
        "run",
        lambda *a, **kw: type("R", (), {"stdout": "", "returncode": 0})(),
    )

    def _boom(_mods):
        raise RuntimeError("mods_hash failure")

    monkeypatch.setattr(timing_mod, "mods_hash", _boom)
    _patch_timing_clocks(monkeypatch, [0.0, 1.0, 2.0])

    closed: list[Game] = []
    orig_close = Game.close

    def _spy_close(self):
        closed.append(self)
        return orig_close(self)

    monkeypatch.setattr(Game, "close", _spy_close)

    with pytest.raises(RuntimeError, match="mods_hash failure"):
        Game.launch("my_save", output=output, background=False)

    assert len(closed) == 1
    assert [(r.kind, r.ok) for r in closed[0].timings] == [("close", True)]



# --- Waiting in game days (issue #136) ----------------------------------------


def _game_for_wait(
    tmp_path: Path, monkeypatch, *, date: str | None = "1066.9.15"
) -> tuple[Game, list[str], list[str]]:
    """A Game on a fake CK3 that advances its date on ``tick_day`` and answers date probes.

    Returns the game, the commands typed, and a one-item list holding the fake game date.
    """
    from puppetking import dates

    user_dir = tmp_path / "ck3"
    hist = user_dir / "console_history.txt"
    _write(hist, "observe\n")
    mtime = [hist.stat().st_mtime_ns]
    debug_log_path = tmp_path / "debug.log"
    _write(debug_log_path, "")
    monkeypatch.setattr(game_mod.time, "sleep", lambda _: None)
    monkeypatch.setattr(debug_log_mod.time, "sleep", lambda _: None)
    guardian = Guardian(user_dir, tmp_path / "backups")
    game = Game(_FakeRunningProcess(), DebugLog(debug_log_path), guardian, tmp_path / "out", date)
    typed: list[str] = []
    game_date = ["1066.9.15"]
    record_history = _ck3_like_history(hist, typed, mtime)

    def _on_enter(cmd: str) -> None:
        record_history(cmd)
        if cmd.startswith("tick_day "):
            game_date[0] = dates.add_days(game_date[0], int(cmd.split()[1]))
        elif cmd in game_mod._DATE_PROBES:
            with debug_log_path.open("a", encoding="utf-8") as f:
                f.write(f"[00:00:00][D][effectimpl.cpp:973]: DATE: yes - {game_date[0]}\n")

    game._keys = _FakeConsoleInput(_on_enter)
    return game, typed, game_date


def test_wait_until_already_true_sends_nothing(tmp_path, monkeypatch):
    game, typed, _ = _game_for_wait(tmp_path, monkeypatch)
    assert game.wait_until(lambda: True, max_days=30) == 0
    assert typed == []
    assert game.history == []
    assert game.date == "1066.9.15"


def test_wait_until_true_after_three_steps_alternates_tick_and_probe(tmp_path, monkeypatch):
    game, typed, game_date = _game_for_wait(tmp_path, monkeypatch)
    calls: list[str] = []

    def _fired() -> bool:
        calls.append(game_date[0])
        return game_date[0] == "1066.9.18"

    assert game.wait_until(_fired, max_days=30) == 3
    assert calls == ["1066.9.15", "1066.9.16", "1066.9.17", "1066.9.18"]
    assert game.date == "1066.9.18"
    probes = game_mod._DATE_PROBES
    expected = ["tick_day 1", probes[0], "tick_day 1", probes[1], "tick_day 1", probes[0]]
    assert typed == expected
    assert [e.command for e in game.history] == expected
    assert [e.probe for e in game.history] == [False, True] * 3


def test_wait_until_unknown_start_date_reads_date_from_probe(tmp_path, monkeypatch):
    game, _, game_date = _game_for_wait(tmp_path, monkeypatch, date=None)
    assert game.wait_until(lambda: game_date[0] == "1066.9.17", max_days=5) == 2
    assert game.date == "1066.9.17"


def test_wait_until_timeout_shortens_last_step(tmp_path, monkeypatch):
    game, typed, game_date = _game_for_wait(tmp_path, monkeypatch)

    def never() -> str:
        return ""

    with pytest.raises(WaitTimeout) as info:
        game.wait_until(never, max_days=7, step_days=3)
    assert [c for c in typed if c.startswith("tick_day")] == [
        "tick_day 3",
        "tick_day 3",
        "tick_day 1",
    ]
    assert game_date[0] == "1066.9.22"
    assert game.date == "1066.9.22"
    text = str(info.value)
    assert "'never'" in text
    assert "after 7 days" in text
    assert "start date: 1066.9.15" in text
    assert "last date read: 1066.9.22" in text
    assert "last value: ''" in text


def test_wait_until_timeout_message_and_long_value(tmp_path, monkeypatch):
    game, _, _ = _game_for_wait(tmp_path, monkeypatch)
    with pytest.raises(WaitTimeout) as info:
        game.wait_until(lambda: None, max_days=1, message="my event")
    assert "'my event'" in str(info.value)

    game, _, _ = _game_for_wait(tmp_path / "b", monkeypatch)
    with pytest.raises(WaitTimeout) as info:
        game.wait_until(lambda: "", max_days=1)
    assert "'<lambda>'" in str(info.value)

    class _Falsy:
        def __bool__(self) -> bool:
            return False

        def __repr__(self) -> str:
            return "y" * 500

    game, _, _ = _game_for_wait(tmp_path / "c", monkeypatch)
    with pytest.raises(WaitTimeout) as info:
        game.wait_until(_Falsy, max_days=1)
    value = str(info.value).split("last value: ", 1)[1][:-1]
    assert len(value) == game_mod._WAIT_REPR_LIMIT
    assert value.endswith("...")


def test_wait_until_long_steps_use_advance_probes(tmp_path, monkeypatch):
    game, typed, game_date = _game_for_wait(tmp_path, monkeypatch)
    assert game.wait_until(lambda: game_date[0] == "1066.10.15", max_days=60, step_days=15) == 30
    probes = game_mod._DATE_PROBES
    assert typed == ["tick_day 15", probes[0], "tick_day 15", probes[1]]
    assert game.date == "1066.10.15"


@pytest.mark.parametrize(
    ("max_days", "step_days"),
    [(0, 1), (-3, 1), (5, 0), (5, -1), (2.5, 1), (5, 1.5), (True, 1)],
)
def test_wait_until_rejects_invalid_arguments(tmp_path, monkeypatch, max_days, step_days):
    game, typed, _ = _game_for_wait(tmp_path, monkeypatch)
    with pytest.raises(ValueError):
        game.wait_until(lambda: False, max_days=max_days, step_days=step_days)
    assert typed == []
    assert game.timings == ()


def test_wait_until_condition_exception_propagates(tmp_path, monkeypatch):
    game, typed, _ = _game_for_wait(tmp_path, monkeypatch)
    calls = [0]

    def _broken() -> bool:
        calls[0] += 1
        if calls[0] == 2:
            raise KeyError("boom")
        return False

    with pytest.raises(KeyError, match="boom"):
        game.wait_until(_broken, max_days=10)
    assert [c for c in typed if c.startswith("tick_day")] == ["tick_day 1"]
    assert [(r.kind, r.ok) for r in game.timings] == [("wait", False)]


def test_wait_timeout_is_assertion_and_pilot_error(tmp_path, monkeypatch):
    import puppetking

    assert puppetking.WaitTimeout is WaitTimeout
    game, _, _ = _game_for_wait(tmp_path, monkeypatch)
    with pytest.raises(AssertionError):
        game.wait_until(lambda: False, max_days=1)
    with pytest.raises(PilotError):
        game.wait_until(lambda: False, max_days=1)


def test_wait_until_records_one_wait_timing(tmp_path, monkeypatch):
    game, _, game_date = _game_for_wait(tmp_path, monkeypatch)
    _patch_timing_clocks(monkeypatch, [0.0, 26.0])
    assert game.wait_until(lambda: game_date[0] == "1066.9.17", max_days=5, message="My Event") == 2
    assert len(game.timings) == 1
    rec = game.timings[0]
    assert rec.kind == "wait"
    assert rec.label == "wait_until My Event"
    assert rec.days == 2
    assert rec.seconds == 26.0
    assert rec.seconds_per_day == pytest.approx(13.0)
    assert rec.ok is True


# --- Waiting for a text in game days (issue #137) -----------------------------


class _FakeScreen:
    """Screen double: ``read`` returns the lines given for the current fake game date."""

    def __init__(self, game_date: list[str], lines_by_date: dict[str, list[str]], tmp_path: Path):
        self.game_date = game_date
        self.lines_by_date = lines_by_date
        self.output_dir = tmp_path / "out"
        self.captures: list[tuple[float, Path]] = []
        self.reads: list[str] = []

    def capture(self) -> str:
        return f"image@{self.game_date[0]}"

    def read(self, zone=None, image=None) -> list[str]:
        self.reads.append(image)
        return self.lines_by_date.get(self.game_date[0], ["Paused"])

    def _save_failure(self, image) -> Path:
        path = self.output_dir / f"failure_{image}.png"
        self.captures.append((time.time(), path))
        return path


def _game_for_expect(tmp_path, monkeypatch, lines_by_date):
    from puppetking import extras

    monkeypatch.setattr(extras, "missing_screen_modules", list)
    game, typed, game_date = _game_for_wait(tmp_path, monkeypatch)
    game.screen = _FakeScreen(game_date, lines_by_date, tmp_path)
    return game, typed, game.screen


def test_expect_text_read_on_first_check(tmp_path, monkeypatch):
    game, typed, scr = _game_for_expect(tmp_path, monkeypatch, {"1066.9.15": ["My Event"]})
    assert game.expect_text("My Event", within_days=10) == 0
    assert typed == []
    assert scr.captures == []


def test_expect_text_read_after_some_steps(tmp_path, monkeypatch):
    game, typed, scr = _game_for_expect(
        tmp_path, monkeypatch, {"1066.9.18": ["Some title", "My Evemt"]}
    )
    assert game.expect_text("My Event", within_days=10) == 3
    assert scr.reads == ["image@1066.9.15", "image@1066.9.16", "image@1066.9.17", "image@1066.9.18"]
    assert [c for c in typed if c.startswith("tick_day")] == ["tick_day 1"] * 3
    assert game.timings[-1].label == "wait_until text 'My Event' on screen"
    assert scr.captures == []


def test_expect_text_never_read_saves_capture(tmp_path, monkeypatch):
    game, _, scr = _game_for_expect(tmp_path, monkeypatch, {"1066.9.20": ["Too late"]})
    with pytest.raises(WaitTimeout) as info:
        game.expect_text("My Event", within_days=4, step_days=2)
    text = str(info.value)
    assert "after 4 days" in text
    assert "read lines: ['Paused']" in text
    assert "failure_image@1066.9.19.png" in text
    assert [p.name for _, p in scr.captures] == ["failure_image@1066.9.19.png"]
    assert isinstance(info.value, AssertionError)


def test_expect_text_without_screen_extra_sends_nothing(tmp_path, monkeypatch):
    from puppetking import extras

    game, typed, _ = _game_for_expect(tmp_path, monkeypatch, {})
    monkeypatch.setattr(extras, "missing_screen_modules", lambda: ["windows-capture"])
    with pytest.raises(PilotError, match=r"windows-capture.*puppetking\[screen\]") as info:
        game.expect_text("My Event", within_days=5)
    assert not isinstance(info.value, WaitTimeout)
    assert typed == []
    assert game.timings == ()


def test_expect_text_without_screen_sends_nothing(tmp_path, monkeypatch):
    game, typed, _ = _game_for_wait(tmp_path, monkeypatch)
    assert game.screen is None
    with pytest.raises(PilotError, match="game.screen is None"):
        game.expect_text("My Event", within_days=5)
    assert typed == []


# --- Advance stall fail-fast (issue #176) ------------------------------------


def test_advance_fails_fast_when_probes_produce_no_date_line(tmp_path, monkeypatch):
    game, _, typed = _game_with_probe_harness(tmp_path, monkeypatch)
    game.date = "1066.9.15"
    probe_timeouts: list[float] = []
    orig_probe = game._probe_date

    def _spy_probe(timeout: float = 30) -> str:
        probe_timeouts.append(timeout)
        return orig_probe(timeout)

    monkeypatch.setattr(game, "_probe_date", _spy_probe)
    t0 = time.monotonic()

    with pytest.raises(PilotError) as exc_info:
        game.advance(365, timeout=900)

    elapsed = time.monotonic() - t0
    msg = str(exc_info.value)
    assert game_mod._STALL_AFTER <= elapsed < 100
    assert game.date is None
    assert typed[0] == "tick_day 365"
    assert len(probe_timeouts) == 3
    assert all(game_mod._MIN_PROBE_WAIT <= t <= 30.0 for t in probe_timeouts)
    assert probe_timeouts[-1] < 30.0
    assert "debug.log stopped receiving console lines" in msg
    assert "event windows" in msg
    assert "no date read yet" in msg
    assert "observe" not in msg
    assert "foreground" in msg


def test_advance_fails_fast_on_silence_after_intermediate_date(tmp_path, monkeypatch):
    probes_seen = [0]

    def _on_cmd(cmd: str, log_path: Path) -> None:
        if cmd in game_mod._DATE_PROBES:
            probes_seen[0] += 1
            if probes_seen[0] == 1:
                with log_path.open("a", encoding="utf-8") as f:
                    f.write("[00:00:01][D][effectimpl.cpp:973]: DATE: yes - 1068.8.18\n")

    game, _, _ = _game_with_probe_harness(tmp_path, monkeypatch, on_command=_on_cmd)
    game.date = "1067.9.15"
    t0 = time.monotonic()

    with pytest.raises(PilotError) as exc_info:
        game.advance_to("1068.9.15", timeout=900)

    elapsed = time.monotonic() - t0
    msg = str(exc_info.value)
    assert game_mod._STALL_AFTER <= elapsed < 100
    assert game.date is None
    assert "debug.log stopped receiving console lines" in msg
    assert "event windows" in msg
    assert "1068.8.18" in msg
    assert "ago" in msg
    assert "no date read yet" not in msg
    assert "observe" not in msg


def test_advance_skips_probe_when_less_than_min_wait_before_silence(tmp_path, monkeypatch):
    game, _, _ = _game_with_probe_harness(tmp_path, monkeypatch)
    game.date = "1066.9.15"

    def _fake_wait_for(*_args, **_kwargs):
        time.sleep(29.0)
        raise LogTimeout("no DATE line")

    monkeypatch.setattr(game.debug_log, "wait_for", _fake_wait_for)
    probe_timeouts: list[float] = []
    orig_probe = game._probe_date

    def _spy_probe(timeout: float = 30) -> str:
        probe_timeouts.append(timeout)
        return orig_probe(timeout)

    monkeypatch.setattr(game, "_probe_date", _spy_probe)

    with pytest.raises(PilotError) as exc_info:
        game.advance(365, timeout=900)

    msg = str(exc_info.value)
    assert probe_timeouts == [30.0, 30.0, 30.0]
    assert all(t >= game_mod._MIN_PROBE_WAIT for t in probe_timeouts)
    assert game.date is None
    assert "debug.log stopped receiving console lines" in msg
    assert "observe" not in msg


def test_advance_fails_fast_when_date_stays_at_start(tmp_path, monkeypatch):
    def _on_cmd(cmd: str, log_path: Path) -> None:
        if cmd in game_mod._DATE_PROBES:
            with log_path.open("a", encoding="utf-8") as f:
                f.write("[00:00:01][D][effectimpl.cpp:973]: DATE: yes - 1066.9.15\n")

    game, _, _ = _game_with_probe_harness(tmp_path, monkeypatch, on_command=_on_cmd)
    game.date = "1066.9.15"
    probe_timeouts: list[float] = []
    orig_probe = game._probe_date

    def _spy_probe(timeout: float = 30) -> str:
        probe_timeouts.append(timeout)
        return orig_probe(timeout)

    monkeypatch.setattr(game, "_probe_date", _spy_probe)
    t0 = time.monotonic()

    with pytest.raises(PilotError) as exc_info:
        game.advance(1826)

    elapsed = time.monotonic() - t0
    msg = str(exc_info.value)
    assert game_mod._STALL_AFTER - game_mod._MIN_PROBE_WAIT <= elapsed < 100
    assert game.date is None
    assert all(game_mod._MIN_PROBE_WAIT <= t <= 30.0 for t in probe_timeouts)
    assert probe_timeouts[-1] < 30.0
    assert "the date stayed at 1066.9.15 for 90 s after tick_day was confirmed" in msg
    assert "console is closed" in msg


def test_advance_fails_fast_when_date_moves_then_stalls(tmp_path, monkeypatch):
    probes_seen = [0]

    def _on_cmd(cmd: str, log_path: Path) -> None:
        if cmd in game_mod._DATE_PROBES:
            probes_seen[0] += 1
            if probes_seen[0] <= 5:
                time.sleep(10.0)
                date_str = "1066.9.15"
            elif probes_seen[0] == 6:
                time.sleep(10.0)
                date_str = "1066.11.1"
            else:
                date_str = "1066.11.1"
            with log_path.open("a", encoding="utf-8") as f:
                f.write(f"[00:00:01][D][effectimpl.cpp:973]: DATE: yes - {date_str}\n")

    game, _, _ = _game_with_probe_harness(tmp_path, monkeypatch, on_command=_on_cmd)
    game.date = "1066.9.15"
    probe_timeouts: list[float] = []
    orig_probe = game._probe_date

    def _spy_probe(timeout: float = 30) -> str:
        probe_timeouts.append(timeout)
        return orig_probe(timeout)

    monkeypatch.setattr(game, "_probe_date", _spy_probe)
    t0 = time.monotonic()

    with pytest.raises(PilotError) as exc_info:
        game.advance(365, timeout=900)

    elapsed = time.monotonic() - t0
    msg = str(exc_info.value)
    assert 150 < elapsed < 165
    assert game.date is None
    assert all(game_mod._MIN_PROBE_WAIT <= t <= 30.0 for t in probe_timeouts)
    assert probe_timeouts[-1] < 30.0
    assert "the date stayed at 1066.11.1 for 90 s after tick_day was confirmed" in msg
    assert "1066.9.15" not in msg
    assert "console is closed" in msg


def test_advance_silence_after_start_date_reports_silence(tmp_path, monkeypatch):
    probes_seen = [0]

    def _on_cmd(cmd: str, log_path: Path) -> None:
        if cmd in game_mod._DATE_PROBES:
            probes_seen[0] += 1
            if probes_seen[0] == 1:
                with log_path.open("a", encoding="utf-8") as f:
                    f.write("[00:00:01][D][effectimpl.cpp:973]: DATE: yes - 1066.9.15\n")

    game, _, _ = _game_with_probe_harness(tmp_path, monkeypatch, on_command=_on_cmd)
    game.date = "1066.9.15"
    t0 = time.monotonic()

    with pytest.raises(PilotError) as exc_info:
        game.advance(365, timeout=900)

    elapsed = time.monotonic() - t0
    msg = str(exc_info.value)
    assert game_mod._STALL_AFTER <= elapsed < 100
    assert game.date is None
    assert "debug.log stopped receiving console lines" in msg
    assert "1066.9.15" in msg
    assert "stayed at" not in msg
    assert "observe" not in msg


def test_advance_slow_moving_date_never_triggers_stall(tmp_path, monkeypatch):
    from puppetking import dates

    current = ["1066.9.15"]
    probes_seen = [0]

    def _on_cmd(cmd: str, log_path: Path) -> None:
        if cmd in game_mod._DATE_PROBES:
            time.sleep(10.0)
            probes_seen[0] += 1
            if probes_seen[0] > 1:
                current[0] = dates.add_days(current[0], 1)
            with log_path.open("a", encoding="utf-8") as f:
                f.write(f"[00:00:01][D][effectimpl.cpp:973]: DATE: yes - {current[0]}\n")

    game, _, _ = _game_with_probe_harness(tmp_path, monkeypatch, on_command=_on_cmd)
    game.date = "1066.9.15"
    t0 = time.monotonic()

    game.advance(15, timeout=500)

    assert game.date == "1066.9.30"
    assert time.monotonic() - t0 > game_mod._STALL_AFTER


def test_advance_unconfirmed_probe_propagates_command_not_received(tmp_path, monkeypatch):
    game, _, _ = _game_with_probe_harness(tmp_path, monkeypatch)
    game.date = "1066.9.15"
    orig_run = game._run

    def _fail_probe(cmd: str, timeout: float = 15, probe: bool = False) -> None:
        if probe:
            raise PilotError(f"command not received by the game: {cmd}")
        orig_run(cmd, timeout=timeout, probe=probe)

    monkeypatch.setattr(game, "_run", _fail_probe)
    t0 = time.monotonic()

    with pytest.raises(PilotError, match="command not received"):
        game.advance(30)

    assert game.date is None
    assert time.monotonic() - t0 < 5.0


def test_advance_short_still_does_not_probe(tmp_path, monkeypatch):
    game, _, typed = _game_with_probe_harness(tmp_path, monkeypatch)
    game.date = "1066.9.15"

    game.advance(10)

    assert typed == ["tick_day 10"]
    assert game.date == "1066.9.25"


# --- Launch save kinds (issue #179) ------------------------------------------


def _setup_simulated_launch(
    tmp_path: Path,
    monkeypatch,
    *,
    save_name: str,
    save_bytes: bytes,
    probe_date: str | None = None,
    fast_clock: bool = False,
) -> tuple[Path, Path, list[str], list[list[str]]]:
    """Prepare fake CK3 files, Popen, window, and console input for Game.launch."""
    from puppetking import keys as keys_mod

    user_dir = tmp_path / "ck3"
    save_path = user_dir / "save games" / f"{save_name}.ck3"
    save_path.parent.mkdir(parents=True, exist_ok=True)
    save_path.write_bytes(save_bytes)
    hist = user_dir / "console_history.txt"
    _write(hist, "observe\n")
    mtime = [hist.stat().st_mtime_ns]
    debug_log_path = user_dir / "logs" / "debug.log"
    output = (tmp_path / "output").resolve()

    monkeypatch.setattr(game_mod, "default_user_dir", lambda: user_dir)
    monkeypatch.setenv("CK3_EXE", str(tmp_path / "fake_ck3.exe"))
    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)
    monkeypatch.setattr(keys_mod, "process_window", lambda pid: 202)
    if fast_clock:
        _patch_fast_clock(monkeypatch)
    else:
        monkeypatch.setattr(game_mod.time, "sleep", lambda _: None)
        monkeypatch.setattr(debug_log_mod.time, "sleep", lambda _: None)

    typed: list[str] = []
    record_history = _ck3_like_history(hist, typed, mtime)

    def _on_enter(cmd: str) -> None:
        record_history(cmd)
        if probe_date is not None and cmd in game_mod._DATE_PROBES:
            with debug_log_path.open("a", encoding="utf-8") as f:
                f.write(f"[00:00:02][D][effectimpl.cpp:973]: DATE: yes - {probe_date}\n")

    monkeypatch.setattr(keys_mod, "WindowMessages", lambda hwnd: _FakeConsoleInput(_on_enter))

    def _fake_popen(*args, **kwargs):
        _write(debug_log_path, "[00:00:00] startup\n[00:00:01] Setting idler 'In Game'\n")
        return _FakeAliveProcessWithWait(pid=4242)

    run_calls: list[list[str]] = []

    def _fake_run(cmd, *args, **kwargs):
        run_calls.append(list(cmd))
        return type("R", (), {"stdout": "", "returncode": 0})()

    monkeypatch.setattr(game_mod.subprocess, "Popen", _fake_popen)
    monkeypatch.setattr(game_mod.subprocess, "run", _fake_run)
    return user_dir, output, typed, run_calls


def test_save_kind_parses_header_lines(tmp_path):
    cases = [
        (b"SAV01000123456700001234\nmeta_date=1066.9.15\n", "00"),
        (b"SAV01010123456700001234\n\x00\xff", "01"),
        (b"SAV0102abcdef0100000020\r\nmeta_date=1066.9.15\n", "02"),
        (b"SAV0103ABCDEF0100000100\n\x00\xff", "03"),
        (b"SAV010A0123456700000000\n", "0a"),
        (b"SAV01010123456700001234\rX", None),
        (b"SAV01010123456700001234X\n", None),
        (b"SAV010101234567", None),
        (b"meta_date=1066.9.15\n", None),
        (b"", None),
    ]
    for i, (data, expected) in enumerate(cases):
        path = tmp_path / f"case_{i}.ck3"
        path.write_bytes(data)
        assert save_kind(read_header(path)) == expected


def test_launch_kind_01_binary_save_probes_starting_date(tmp_path, monkeypatch):
    save_bytes = b"SAV01010123456700001234\n\x00\x01\xff\xfe\x00binary_autosave_payload"
    _, output, typed, _ = _setup_simulated_launch(
        tmp_path,
        monkeypatch,
        save_name="autosave_bin",
        save_bytes=save_bytes,
        probe_date="1067.1.2",
    )

    game = Game.launch("autosave_bin", output=output, background=False)
    try:
        assert typed == [game_mod._DATE_PROBES[0]]
        assert game.date == "1067.1.2"
        assert game.save_date == "1067.1.2"
        assert game.save_name == "autosave_bin"
        assert [(e.command, e.probe) for e in game.history] == [
            (game_mod._DATE_PROBES[0], True),
        ]
    finally:
        game.close()

    assert not (output / "_guardian_backup").exists()


def test_launch_kind_01_probe_failure_closes_game_and_restores_guardian(tmp_path, monkeypatch):
    save_bytes = b"SAV01010123456700001234\n\x00\x01\xff\xfe\x00binary_autosave_payload"
    user_dir, output, typed, run_calls = _setup_simulated_launch(
        tmp_path,
        monkeypatch,
        save_name="autosave_bin",
        save_bytes=save_bytes,
        probe_date=None,
        fast_clock=True,
    )

    with pytest.raises(PilotError, match=r"starting date.*binary save") as exc_info:
        Game.launch("autosave_bin", output=output, background=False)

    assert isinstance(exc_info.value.__cause__, PilotError)
    assert typed == [game_mod._DATE_PROBES[0]]
    assert any(cmd[0] == system_tool("taskkill") and "4242" in cmd for cmd in run_calls)
    assert (user_dir / "console_history.txt").read_text(encoding="utf-8") == "observe\n"
    assert not (output / "_guardian_backup").exists()


def test_ctrl_c_again_while_a_launch_is_cancelled_still_closes_the_game(tmp_path, monkeypatch):
    user_dir, output, _, run_calls = _setup_simulated_launch(
        tmp_path,
        monkeypatch,
        save_name="save_00",
        save_bytes=b"SAV01000123456700000020\nmeta_data={\n\tmeta_date=1066.9.15\n}\n",
        probe_date=None,
    )
    close, presses = Game._close, [KeyboardInterrupt("third"), KeyboardInterrupt("second")]

    def interrupted_close(game):
        if presses:
            raise presses.pop()
        return close(game)

    def cancel(game, started):
        raise KeyboardInterrupt("first")

    monkeypatch.setattr(Game, "_close", interrupted_close)
    monkeypatch.setattr(Game, "_wait_for_new_log", cancel)
    with pytest.raises(KeyboardInterrupt, match="first"):
        Game.launch("save_00", output=output, background=False)
    assert not presses
    assert any(cmd[0] == system_tool("taskkill") for cmd in run_calls)
    assert (user_dir / "console_history.txt").read_text(encoding="utf-8") == "observe\n"
    assert not (output / "_guardian_backup").exists()


@pytest.mark.parametrize(
    ("kind", "payload"),
    [
        ("00", b"SAV01000123456700000020\nmeta_data={\n\tmeta_date=1066.9.15\n}\n"),
        ("02", b"SAV01020123456700000020\nmeta_data={\n\tmeta_date=1066.9.15\n}\nPK\x03\x04\xff"),
    ],
)
def test_launch_kinds_00_and_02_read_date_without_probe(tmp_path, monkeypatch, kind, payload):
    _, output, typed, _ = _setup_simulated_launch(
        tmp_path,
        monkeypatch,
        save_name=f"save_{kind}",
        save_bytes=payload,
        probe_date="1099.1.1",
    )

    game = Game.launch(f"save_{kind}", output=output, background=False)
    try:
        assert typed == []
        assert game.history == []
        assert game.date == "1066.9.15"
        assert game.save_date == "1066.9.15"
    finally:
        game.close()

    assert not (output / "_guardian_backup").exists()


@pytest.mark.parametrize("kind", ["00", "02"])
def test_launch_kinds_00_and_02_without_meta_date_refused(tmp_path, monkeypatch, kind):
    user_dir = tmp_path / "ck3"
    save = user_dir / "save games" / f"bad_{kind}.ck3"
    save.parent.mkdir(parents=True, exist_ok=True)
    save.write_bytes(f"SAV01{kind}0123456700000010\nmeta_data={{}}\n".encode("ascii"))
    monkeypatch.setattr(game_mod, "default_user_dir", lambda: user_dir)
    monkeypatch.setenv("CK3_EXE", str(tmp_path / "fake_ck3.exe"))
    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)

    output = tmp_path / "output"
    with pytest.raises(PilotError, match=f"no meta_date found.*kind {kind} save"):
        Game.launch(f"bad_{kind}", output=output)
    assert not (output / "_guardian_backup").exists()


def test_launch_refuses_unsupported_save_kind_05(tmp_path, monkeypatch):
    user_dir = tmp_path / "ck3"
    save = user_dir / "save games" / "kind05.ck3"
    save.parent.mkdir(parents=True, exist_ok=True)
    save.write_bytes(b"SAV01050123456700000000\nPK\x03\x04\x00\xff")
    monkeypatch.setattr(game_mod, "default_user_dir", lambda: user_dir)
    monkeypatch.setenv("CK3_EXE", str(tmp_path / "fake_ck3.exe"))
    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)

    output = tmp_path / "output"
    with pytest.raises(PilotError, match="unsupported save kind 05"):
        Game.launch("kind05", output=output)
    assert not (output / "_guardian_backup").exists()


def test_launch_refuses_non_ck3_file_without_header_or_meta_date(tmp_path, monkeypatch):
    user_dir = tmp_path / "ck3"
    save = user_dir / "save games" / "not_a_save.ck3"
    save.parent.mkdir(parents=True, exist_ok=True)
    save.write_bytes(b"\x00\x01\xff\xfenot_a_ck3_save_payload")
    monkeypatch.setattr(game_mod, "default_user_dir", lambda: user_dir)
    monkeypatch.setenv("CK3_EXE", str(tmp_path / "fake_ck3.exe"))
    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)

    output = tmp_path / "output"
    with pytest.raises(PilotError, match="not a CK3 save"):
        Game.launch("not_a_save", output=output)
    assert not (output / "_guardian_backup").exists()


# --- Installed game version ---------------------------------------------------


def _install(tmp_path: Path, settings: str | None) -> Path:
    exe = tmp_path / "install" / "binaries" / "ck3.exe"
    _write(exe, "")
    if settings is not None:
        _write(tmp_path / "install" / "launcher" / "launcher-settings.json", settings)
    return exe


@pytest.mark.parametrize(
    ("settings", "expected"),
    [
        ('{"gameId": "ck3", "version": "1.21.1.1 (Name)", "rawVersion": "1.21.1.1"}', "1.21.1.1"),
        ('\ufeff{"rawVersion": "v1.21.2"}', "1.21.2"),
        ('{"rawVersion": null}', None),
        ('{"version": "1.21.1.1"}', None),
        ("[]", None),
        ("not json", None),
        (None, None),
    ],
)
def test_installed_version(tmp_path, monkeypatch, settings, expected):
    exe = _install(tmp_path, settings)
    assert game_mod.installed_version(exe) == expected
    monkeypatch.setenv("CK3_EXE", str(exe))
    assert game_mod.installed_version() == expected


@pytest.mark.parametrize("settings", ['{"rawVersion": "1.21.1.1"}', None])
def test_launch_writes_the_game_version_in_every_timing_record(tmp_path, monkeypatch, settings):
    from puppetking.series import Series

    _, output, _, _ = _setup_simulated_launch(
        tmp_path,
        monkeypatch,
        save_name="s",
        save_bytes=b"SAV01000123456700000020\nmeta_data={\n\tmeta_date=1066.9.15\n}\n",
    )
    monkeypatch.setenv("CK3_EXE", str(_install(tmp_path, settings)))
    expected = "1.21.1.1" if settings else None

    series = Series("v", output=output, journal=tmp_path / "j.jsonl", printer=lambda line: None)
    with series, series.scenario("one"):
        game = Game.launch("s", output=output, background=False, series=series)
        game.close()

    assert game.game_version == expected
    records = series.journal.read()
    assert [r.kind for r in records] == ["launch", "load", "close", "scenario", "series"]
    assert {r.game for r in records} == {expected}


@pytest.mark.parametrize(
    ("settings", "expected"),
    [
        ('{"rawVersion": "1.21.2"}', "1.21.2"),
        ('{"rawVersion": "99.1"}', describe_version("99.1")),
        (None, "unknown"),
    ],
)
def test_launch_logs_the_game_version_once(tmp_path, monkeypatch, settings, expected):
    _, output, _, _ = _setup_simulated_launch(
        tmp_path,
        monkeypatch,
        save_name="s",
        save_bytes=b"SAV01000123456700000020\nmeta_data={\n\tmeta_date=1066.9.15\n}\n",
    )
    monkeypatch.setenv("CK3_EXE", str(_install(tmp_path, settings)))
    Game.launch("s", output=output, background=False).close()
    log = (output / "pilot_log.txt").read_text(encoding="utf-8")
    lines = [line for line in log.splitlines() if "CK3 version" in line]
    assert [line.split("] ", 1)[1] for line in lines] == [f"CK3 version: {expected}"]


# --- Listening to actions (report steps) --------------------------------------


class _ActionSpy:
    def __init__(self) -> None:
        self.events: list[tuple] = []

    def on_action_start(self, kind, label):
        self.events.append(("start", kind, label))

    def on_action_end(self, record, error, extra):
        self.events.append(("end", record.kind, type(error).__name__, dict(extra)))


def test_listeners_see_outer_actions_with_their_error_and_reply(tmp_path, monkeypatch):
    game, _ = _game_with_log(
        tmp_path,
        monkeypatch,
        "[00:00:01][C][console.cpp:1]: Running console command: AI.Enabled\n"
        "[00:00:01][C][console.cpp:2]: console_success: Disabled\n",
    )
    spy = _ActionSpy()
    game._listeners.append(spy)
    assert game.response("AI.Enabled") == "Disabled"
    with pytest.raises(ValueError, match="single non-empty line"):
        game.run(" ")

    def _nested(*args, **kwargs):
        with game._timed("run", "inner"):
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt), game._timed("advance", "advance 1"):
        _nested()
    assert spy.events == [
        ("start", "response", "AI.Enabled"),
        ("end", "response", "NoneType", {"reply": "Disabled"}),
        ("start", "run", " "),
        ("end", "run", "ValueError", {}),
        ("start", "advance", "advance 1"),
        ("end", "advance", "KeyboardInterrupt", {}),
    ]


def test_a_broken_listener_never_breaks_an_action(tmp_path, monkeypatch):
    game, _ = _game_with_log(tmp_path, monkeypatch, "")

    class _Broken:
        def on_action_start(self, kind, label):
            raise RuntimeError

        def on_action_end(self, record, error, extra):
            raise RuntimeError

    game._listeners.append(_Broken())
    with game._timed("run", "x"):
        pass
    assert [r.ok for r in game.timings] == [True]
    log = (game.output / "pilot_log.txt").read_text(encoding="utf-8")
    assert "timing listener error in on_action_start: RuntimeError" in log


def test_named_step_leaves_out_the_time_of_captures(tmp_path, monkeypatch):
    _patch_timing_clocks(monkeypatch, [0.0, 1.0, 2.0, 10.0, 20.0])
    game, _ = _game_for_timing_run(tmp_path, monkeypatch)

    class _Camera:
        def on_action_end(self, record, error, extra):
            game._untimed_seconds += 3.0

    game._listeners.append(_Camera())
    with game.step("outer"):
        with game.step("inner"), game._timed("run", "x"):
            pass
        # clock: outer 0, inner 1, run 2 to 10, then both steps end
        monkeypatch.setattr("puppetking.timing._clock", lambda: 20.0)
    assert [(r.label, r.seconds) for r in game.timings] == [
        ("x", 8.0),
        ("inner", 16.0),
        ("outer", 17.0),
    ]


def test_steps_and_captures_of_a_real_game_object(tmp_path, monkeypatch):
    from puppetking import trace
    from puppetking.capture_files import CaptureFiles

    class _Image:
        width, height = 1280, 720

        def save(self, path, *, format, quality):
            Path(path).write_bytes(b"image")

    game, _, _ = _game_for_wait(tmp_path, monkeypatch)
    game.screen = type("S", (), {"capture": lambda self: _Image()})()
    log_path = game.debug_log.path
    record_history = game._keys.on_enter

    def _on_enter(command: str) -> None:
        with log_path.open("a", encoding="utf-8") as f:
            f.write(f"[00:00:00][C][console.cpp:1]: Running console command: {command}\n")
            f.write(f"[00:00:00][C][console.cpp:2]: console_success: did {command}\n")
        record_history(command)

    game._keys.on_enter = _on_enter
    collector = trace.StepCollector(game.output)
    collector.camera = trace.StepCamera(CaptureFiles(game.output))
    collector.enter("t.py::a", "body")
    collector.attach(game)

    game.run("observe")
    assert game.response("observe") == "did observe"
    game.advance(3)
    assert game.wait_until(lambda: game.date == "1066.9.20", max_days=5) == 2
    with pytest.raises(WaitTimeout) as caught:
        game.wait_until(lambda: False, max_days=1, message="never")
    collector.leave()
    collector.failed("t.py::a", "body", caught.value)
    collector.attach_log()

    steps = collector.tests["t.py::a"]
    assert [(s.kind, s.ok, s.days, s.date_before, s.date_after) for s in steps] == [
        ("run", True, None, "1066.9.15", "1066.9.15"),
        ("response", True, None, "1066.9.15", "1066.9.15"),
        ("advance", True, 3, "1066.9.15", "1066.9.18"),
        ("wait", True, 2, "1066.9.18", "1066.9.20"),
        ("wait", False, 1, "1066.9.20", "1066.9.21"),
    ]
    assert steps[1].result == "did observe"
    assert all(c.reply == f"did {c.text}" for s in steps for c in s.commands)
    assert any(c.probe for c in steps[3].commands)
    assert [(s.image_before.name, s.image_after.name) for s in steps] == [
        ("000_start.webp", "001_after.webp"),
        ("001_after.webp", "001_after.webp"),
        ("001_after.webp", "003_after.webp"),
        ("004_before.webp", "004_after.webp"),
        ("004_after.webp", "005_after.webp"),
    ]
    failure = collector.failures["t.py::a"]
    assert (failure.step, failure.in_step) == (5, True)


# --- Record of output files & cleanup before a launch --------------------------


def _game_with_output(tmp_path) -> Game:
    guardian = Guardian(tmp_path / "ck3", tmp_path / "backups")
    return Game(
        _FakeRunningProcess(),
        DebugLog(tmp_path / "debug.log"),
        guardian,
        tmp_path / "out",
        "1066.9.15",
    )


def test_save_is_recorded(tmp_path, monkeypatch):
    from puppetking.output_files import check_file, read_record

    game = _game_with_output(tmp_path)
    monkeypatch.setattr(game_mod.time, "sleep", lambda _: None)
    monkeypatch.setattr(
        game,
        "run",
        lambda cmd: _write(game.guardian.saves_dir / "a.ck3", "meta_date=1066.9.15\n"),
    )
    game.save("a")
    (entry,) = read_record(game.output)
    assert (entry.path, entry.kind) == ("a.ck3", "save")
    assert check_file(game.output, entry) is None


def test_the_two_records_of_the_output_folder_agree(tmp_path, monkeypatch):
    """A cleanup deletes the saves of old runs, never the player's save kept by Game.save."""
    from puppetking import output_files
    from puppetking.cleanup import CleanupPolicy, run_cleanup
    from puppetking.save_archive import unpack_save

    monkeypatch.setattr(game_mod.time, "sleep", lambda _: None)
    out = tmp_path / "out"
    _write(out / "a.ck3", "player")

    def _run(day: int, *names: str) -> None:
        run = (os.getpid(), f"2026120{day}-100000-7", float(day))
        monkeypatch.setattr(output_files, "_current", run)
        game = _game_with_output(tmp_path)
        monkeypatch.setattr(
            game,
            "run",
            lambda cmd: _write(
                game.guardian.saves_dir / f"{cmd[5:]}.ck3",
                f"SAV01000123456700000020\n{0:>400}{cmd} {day}",
            ),
        )
        for name in names:
            game.save(name, check_date=False)

    _run(1, "a", "b")
    _run(2, "a")
    _run(3, "c")
    assert sorted(p.name for p in out.glob("*.ck3")) == ["a.ck3", "a_kept1.ck3", "b.ck3", "c.ck3"]
    monkeypatch.setattr(output_files, "why_in_use", lambda entry: None)
    monkeypatch.setattr("puppetking.cleanup.why_in_use", lambda entry: None)
    run_cleanup(out, CleanupPolicy(max_runs=2, compress=True))
    assert sorted(p.name for p in out.glob("*.ck3")) == ["a_kept1.ck3", "c.ck3"]
    assert (out / "a_kept1.ck3").read_text(encoding="utf-8") == "player"

    # An unpacked save is the player's: the next run keeps it, whichever record is read.
    (archive,) = out.glob("a_*.ck3.gz")
    unpack_save(archive, out / "a.ck3")
    _run(4, "a")
    assert (out / "a_kept2.ck3").read_text(encoding="utf-8").endswith("save a 2")
    assert (out / "a.ck3").read_text(encoding="utf-8").endswith("save a 4")


def test_save_survives_a_record_that_cannot_be_written(tmp_path, monkeypatch):
    game = _game_with_output(tmp_path)
    monkeypatch.setattr(game_mod.time, "sleep", lambda _: None)
    monkeypatch.setattr(
        game,
        "run",
        lambda cmd: _write(game.guardian.saves_dir / "a.ck3", "meta_date=1066.9.15\n"),
    )

    def _fail(*args):
        raise OSError("disk full")

    monkeypatch.setattr(game_mod.output_files, "record_file", _fail)
    assert game.save("a").is_file()
    log = (game.output / "pilot_log.txt").read_text(encoding="utf-8")
    assert "a.ck3 not recorded: OSError: disk full" in log


def test_close_records_captures_but_not_the_saves_it_moves(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from puppetking.output_files import read_record

    game = _game_with_output(tmp_path)
    game.process = _FakeStoppedProcess()
    monkeypatch.setattr(game_mod.time, "sleep", lambda _: None)
    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)
    game.guardian.saves_dir.mkdir(parents=True)
    game.guardian.protect()
    _write(game.guardian.saves_dir / "synced_from_cloud.ck3", "player")
    _write(game.output / "captures" / "failure_1.png", "png")
    game.screen = SimpleNamespace(
        captures=[SimpleNamespace(path=game.output / "captures" / "failure_1.png")],
        close=lambda: None,
    )
    game.close()
    assert (game.output / "synced_from_cloud.ck3").is_file()
    assert [entry.path for entry in read_record(game.output)] == ["captures/failure_1.png"]


def _old_run(output: Path, monkeypatch, *names: str) -> None:
    """Record one ended run per name in ``output``."""
    from puppetking import output_files

    for i, name in enumerate(names):
        _write(output / name, name)
        run = (os.getpid(), f"2026120{i + 1}-100000-7", 1.0)
        monkeypatch.setattr(output_files, "_current", run)
        output_files.record_file(output, output / name, "save")


def _prepare_launch(tmp_path, monkeypatch) -> Path:
    user_dir = tmp_path / "ck3"
    _write(user_dir / "save games" / "my_save.ck3", "meta_date=1066.9.15\n")
    monkeypatch.setattr(game_mod, "default_user_dir", lambda: user_dir)
    monkeypatch.setenv("CK3_EXE", str(tmp_path / "missing_ck3.exe"))
    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)
    return (tmp_path / "out").resolve()


def test_launch_cleans_the_output_only_when_asked(tmp_path, monkeypatch):
    from puppetking.cleanup import CleanupPolicy

    output = _prepare_launch(tmp_path, monkeypatch)
    _old_run(output, monkeypatch, "a.ck3", "b.ck3")
    for cleanup in (None, CleanupPolicy()):
        with pytest.raises(PilotError, match="failed to launch"):
            Game.launch("my_save", output=output, cleanup=cleanup)
        assert (output / "a.ck3").is_file()
    with pytest.raises(PilotError, match="failed to launch"):
        Game.launch("my_save", output=output, cleanup=CleanupPolicy(max_runs=1))
    assert not (output / "a.ck3").exists()
    assert (output / "b.ck3").is_file()


def test_launch_never_cleans_a_folder_that_was_not_restored(tmp_path, monkeypatch):
    from puppetking.cleanup import CleanupPolicy

    output = _prepare_launch(tmp_path, monkeypatch)
    _old_run(output, monkeypatch, "a.ck3", "b.ck3")
    _write(output / "_guardian_backup" / "snapshot.json", "{}")
    _write(output / "_guardian_backup" / "save games" / "autosave.ck3", "the only copy")
    with pytest.raises(FileExistsError):
        Game.launch("my_save", output=output, cleanup=CleanupPolicy(max_runs=1))
    assert (output / "a.ck3").is_file()
    assert (output / "_guardian_backup" / "save games" / "autosave.ck3").is_file()
    assert "cleanup skipped" in (output / "pilot_log.txt").read_text(encoding="utf-8")


def test_a_failed_cleanup_does_not_stop_the_launch(tmp_path, monkeypatch):
    from puppetking import cleanup as cleanup_mod

    output = _prepare_launch(tmp_path, monkeypatch)
    _old_run(output, monkeypatch, "a.ck3")

    def _fail(*args):
        raise RuntimeError("boom")

    monkeypatch.setattr(cleanup_mod, "run_cleanup", _fail)
    with pytest.raises(PilotError, match="failed to launch"):
        Game.launch("my_save", output=output, cleanup=cleanup_mod.CleanupPolicy(max_runs=1))
    log = (output / "pilot_log.txt").read_text(encoding="utf-8")
    assert "cleanup skipped: RuntimeError: boom" in log


def test_launch_with_cleanup_and_no_output_yet(tmp_path, monkeypatch):
    from puppetking.cleanup import CleanupPolicy

    output = _prepare_launch(tmp_path, monkeypatch)
    with pytest.raises(PilotError, match="failed to launch"):
        Game.launch("my_save", output=output, cleanup=CleanupPolicy(max_runs=1))


# --- One user folder for the game and for Puppet King ------------------------


@pytest.fixture
def two_folders(tmp_path, monkeypatch):
    """The usual folder and another one, with the same names of files; the game never starts."""
    folders = tmp_path / "usual", tmp_path / "other user"
    for folder in folders:
        _write(folder / "save games" / "my_save.ck3", "meta_date=1066.9.15\n")
        _write(folder / "save games" / "autosave.ck3", folder.name)
        _write(folder / "dlc_load.json", "{}")
    monkeypatch.setattr(game_mod, "default_user_dir", lambda: folders[0])
    monkeypatch.setenv("CK3_EXE", str(tmp_path / "fake_ck3.exe"))
    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)
    calls: list[list[str]] = []
    monkeypatch.setattr(game_mod.subprocess, "Popen", lambda args, **kw: calls.append(args))
    return SimpleNamespace(usual=folders[0], other=folders[1], calls=calls)


@pytest.mark.parametrize("way", ["user_dir", "option and variable"])
def test_game_guardian_and_restore_use_the_same_folder(two_folders, tmp_path, monkeypatch, way):
    other, output = two_folders.other, tmp_path / "out"
    option = f"-userdir={other.as_posix()}/"
    kwargs = {"user_dir": other} if way == "user_dir" else {"options": (option,)}
    if way != "user_dir":
        monkeypatch.setenv("CK3_USER_DIR", str(other))

    class Killed(BaseException):
        """Python stops while the game runs: nothing is restored."""

    def popen(args, **_):
        two_folders.calls.append(args)
        assert json.loads((other / "dlc_load.json").read_text())["enabled_mods"] == ["mod/a.mod"]
        _write(other / "save games" / "autosave.ck3", "run")
        raise Killed

    monkeypatch.setattr(game_mod.subprocess, "Popen", popen)
    monkeypatch.setattr(game_mod, "is_game_running", lambda: bool(two_folders.calls))
    with pytest.raises(Killed):
        Game.launch("my_save", output=output, mods=("mod/a.mod",), **kwargs)
    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)
    assert [arg for arg in two_folders.calls[0] if "userdir" in arg] == [option]
    monkeypatch.delenv("CK3_USER_DIR", raising=False)
    snapshot = output / "_guardian_backup" / "snapshot.json"
    data = json.loads(snapshot.read_text(encoding="utf-8"))
    assert data["user_dir"] == str(other)
    data["session"] = None  # that Python is this one, still alive
    snapshot.write_text(json.dumps(data), encoding="utf-8")

    command = ["restore", str(output), "--apply"]
    assert main(command) == 1  # not the usual folder: it has to be named
    assert main([*command, "--user-dir", str(two_folders.usual)]) == 1
    assert (other / "save games" / "autosave.ck3").read_text() == "run"
    assert main([*command, "--user-dir", str(other)]) == 0
    assert (other / "save games" / "autosave.ck3").read_text() == other.name
    assert (other / "dlc_load.json").read_text() == "{}"
    assert (two_folders.usual / "save games" / "autosave.ck3").read_text() == "usual"
    assert (two_folders.usual / "dlc_load.json").read_text() == "{}"


@pytest.mark.parametrize("variable", [False, True])
def test_launch_refuses_a_folder_the_game_would_not_use(
    two_folders, tmp_path, monkeypatch, variable
):
    options = () if variable else (f"-userdir={two_folders.other}/",)
    if variable:
        monkeypatch.setenv("CK3_USER_DIR", str(two_folders.other))
    with pytest.raises(PilotError) as caught:
        Game.launch("my_save", output=tmp_path / "out", options=options)
    message = str(caught.value)
    assert str(two_folders.other) in message and str(two_folders.usual) in message
    assert "user_dir" in message
    assert two_folders.calls == [] and not (tmp_path / "out").exists()


def test_launch_refuses_two_choices_and_a_missing_folder(two_folders, tmp_path):
    other = two_folders.other
    with pytest.raises(ValueError, match="cannot be used together"):
        Game.launch("my_save", output=tmp_path, user_dir=other, options=(f"-userdir={other}/",))
    with pytest.raises(PilotError, match="not found"):
        Game.launch("my_save", output=tmp_path, user_dir=other / "missing")
    assert two_folders.calls == [] and not (other / "missing").exists()


# --- Files left by an earlier run ----------------------------------------------


def _earlier_run(tmp_path, output: Path) -> Guardian:
    """A run into another folder that ended without restoring the files."""
    guardian = Guardian(tmp_path / "ck3", tmp_path / "earlier" / "_guardian_backup")
    guardian.protect()
    _write(tmp_path / "ck3" / "dlc_load.json", "mods of the earlier run")
    assert guardian.backup_dir.parent != output
    return guardian


def test_launch_refuses_while_another_folder_has_files_to_put_back(tmp_path, monkeypatch):
    from puppetking.cleanup import CleanupPolicy

    output = _prepare_launch(tmp_path, monkeypatch)
    _old_run(output, monkeypatch, "a.ck3", "b.ck3")
    earlier = _earlier_run(tmp_path, output)
    for save in ("my_save", "lost_with_the_earlier_run"):
        with pytest.raises(PilotError, match="were not put back") as exc_info:
            Game.launch(save, output=output, cleanup=CleanupPolicy(max_runs=1))
        assert str(earlier.backup_dir) in str(exc_info.value)
    assert (output / "a.ck3").is_file() and not (output / "_guardian_backup").exists()

    assert earlier.restore(earlier.backup_dir.parent).unrestored == []
    with pytest.raises(PilotError, match="failed to launch"):
        Game.launch("my_save", output=output)


def test_launch_refuses_a_run_stopped_since_the_first_look(tmp_path, monkeypatch):
    output = _prepare_launch(tmp_path, monkeypatch)
    monkeypatch.setattr(game_mod, "refuse_leftovers", lambda user_dir: None)
    _earlier_run(tmp_path, output)
    with pytest.raises(PilotError, match="were not put back"):
        Game.launch("my_save", output=output)
    assert not (output / "_guardian_backup").exists()


def test_launch_goes_on_after_another_save_was_modified(tmp_path, monkeypatch):
    output = _prepare_launch(tmp_path, monkeypatch)
    campaign = tmp_path / "ck3" / "save games" / "campaign.ck3"
    _write(campaign, "campaign")
    game = Game(
        _FakeStoppedProcess(), DebugLog(tmp_path / "debug.log"), _earlier_run(tmp_path, output),
        tmp_path / "earlier", "1066.9.15",
    )
    monkeypatch.setattr(game_mod.time, "sleep", lambda s: None)
    _write(campaign, "modified")
    report = game.close()
    assert report.anomalies == ["save modified without backup: campaign.ck3"]
    log = (tmp_path / "earlier" / "pilot_log.txt").read_text(encoding="utf-8")
    assert f"the backup is kept in {game.guardian.backup_dir}" in log
    with pytest.raises(PilotError, match="failed to launch"):
        Game.launch("my_save", output=output)
    with pytest.raises(FileExistsError, match="move or delete that folder"):
        Game.launch("my_save", output=tmp_path / "earlier")
