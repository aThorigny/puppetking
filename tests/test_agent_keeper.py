"""Tests for the process that restores the player's files when the server is killed."""

from __future__ import annotations

import io
import os
import subprocess
import time

import pytest
from agent_fakes import START, FakeBackend, make_user_dir, player_files

from puppetking.agent import keeper
from puppetking.guardian import Guardian, lock_path, read_snapshot, recorded_process
from puppetking.restore_lock import file_lock
from puppetking.system_tool import system_tool


@pytest.fixture
def broken(tmp_path):
    """A session interrupted in the middle of a game."""
    user_dir = make_user_dir(tmp_path)
    last_week = time.time() - 7 * 86400
    for path in user_dir.rglob("*"):
        os.utime(path, (last_week, last_week))
    before = player_files(user_dir)
    folder = tmp_path / "out" / "session-20261222-120000"
    folder.mkdir(parents=True)
    Guardian(user_dir, folder / keeper.BACKUP_NAME).protect(
        user_dir / "save games" / f"{START}.ck3"
    )
    (user_dir / "save games" / "autosave.ck3").write_text("run", encoding="utf-8")
    (user_dir / "save games" / "new_from_run.ck3").write_text("run", encoding="utf-8")
    keeper.write_record(folder, user_dir)
    return user_dir, folder, before


def _age(folder, user_dir, seconds):
    """Pretend the interruption, and the files written by the run, are ``seconds`` old."""
    then = time.time() - seconds
    keeper.write_record(folder, user_dir, now=then)
    for name in ("autosave.ck3", "new_from_run.ck3"):
        os.utime(user_dir / "save games" / name, (then, then))


def test_watch_does_nothing_after_a_clean_end(broken):
    user_dir, folder, _ = broken
    ended = []
    pipe = io.StringIO("pid 12\ndone\n")
    assert keeper.watch(pipe, folder, is_running=lambda: False, end_game=ended.append) is None
    assert ended == [] and (folder / keeper.BACKUP_NAME).is_dir()


def test_watch_ends_the_game_and_restores_when_the_server_dies(broken):
    user_dir, folder, before = broken
    running = [True]
    ended = []

    def end_game(pid):
        ended.append(pid)
        running.clear()

    result = keeper.watch(
        io.StringIO("pid 12\n"), folder, is_running=lambda: bool(running), end_game=end_game, wait=1
    )
    assert ended == [12] and result.status == "restored"
    assert player_files(user_dir) == before
    assert (folder / "new_from_run.ck3").is_file()  # moved, never deleted
    assert not (folder / keeper.BACKUP_NAME).exists()
    assert "keeper: server stopped, restored" in (folder / "pilot_log.txt").read_text()


def test_watch_says_when_another_process_restored_the_files(broken, monkeypatch):
    user_dir, folder, _ = broken
    changed = player_files(user_dir)
    resume = Guardian.resume

    def restored_just_after(*args):
        guardian = resume(*args)
        guardian.discard()
        return guardian

    monkeypatch.setattr(keeper.Guardian, "resume", restored_just_after)
    result = keeper.watch(
        io.StringIO(""), folder, is_running=lambda: False, end_game=lambda pid: None, wait=0
    )
    assert (result.status, result.detail) == ("restored", "the files were already restored")
    assert player_files(user_dir) == changed


def test_the_keeper_names_itself_in_the_snapshot(broken):
    _, folder, _ = broken
    keeper.watch(io.StringIO("pid 12\ndone\n"), folder, is_running=lambda: False)
    watcher = recorded_process(read_snapshot(folder / keeper.BACKUP_NAME), "watcher")
    assert watcher.pid == os.getpid() and watcher.is_alive()


def test_watch_touches_nothing_while_a_game_runs(broken):
    user_dir, folder, _ = broken
    changed = player_files(user_dir)
    result = keeper.watch(
        io.StringIO("pid 12\n"),
        folder,
        is_running=lambda: True,
        end_game=lambda pid: None,
        wait=0.1,
    )
    assert result.status == "game_running" and player_files(user_dir) == changed


def test_recover_waits_for_a_session_that_may_be_alive(broken):
    user_dir, folder, before = broken
    assert keeper.recover(folder, is_running=lambda: False).status == "active"
    _age(folder, user_dir, 60)
    assert keeper.recover(folder, is_running=lambda: True).status == "game_running"
    assert keeper.recover(folder, is_running=lambda: False).status == "restored"
    assert player_files(user_dir) == before
    assert keeper.recover(folder, is_running=lambda: False) is None


def test_recover_never_undoes_a_game_played_since(broken):
    user_dir, folder, _ = broken
    _age(folder, user_dir, 3600)
    (user_dir / "save games" / "autosave.ck3").write_text("played since", encoding="utf-8")
    files = player_files(user_dir)
    assert keeper.recover(folder, is_running=lambda: False).status == "changed"
    assert player_files(user_dir) == files and (folder / keeper.BACKUP_NAME).is_dir()


def test_recover_reports_what_it_cannot_do(broken):
    user_dir, folder, _ = broken
    _age(folder, user_dir, 60)
    lock = lock_path(folder / keeper.BACKUP_NAME)
    with file_lock(lock, {"pid": 1}, 0):
        assert keeper.recover(folder, is_running=lambda: False).status == "active"
    lock.touch()  # left by a process that was killed
    (folder / keeper.BACKUP_NAME / "snapshot.json").write_text("{", encoding="utf-8")
    assert keeper.recover(folder, is_running=lambda: False).status == "failed"
    (folder / keeper.RECORD_NAME).unlink()
    assert keeper.recover(folder, is_running=lambda: False).status == "failed"


@pytest.mark.parametrize("alive", ["NaN", "1e999"])
def test_recover_refuses_a_record_without_a_real_date(broken, alive):
    user_dir, folder, _ = broken
    before = player_files(user_dir)
    text = f'{{"alive": {alive}, "user_dir": {keeper.json.dumps(str(user_dir))}}}'
    (folder / keeper.RECORD_NAME).write_text(text, encoding="utf-8")
    assert keeper.recover(folder, is_running=lambda: False).status == "failed"
    assert player_files(user_dir) == before


def test_recover_keeps_the_backup_when_something_is_odd(broken):
    user_dir, folder, _ = broken
    (user_dir / "save games" / "MyRealCampaign.ck3").write_text("odd", encoding="utf-8")
    _age(folder, user_dir, 60)
    result = keeper.recover_all(folder.parent, is_running=lambda: False)[0]
    assert result.status == "failed" and "MyRealCampaign" in result.detail
    assert keeper.has_leftovers(folder.parent)


def test_recover_all_without_a_folder(tmp_path):
    assert keeper.recover_all(tmp_path / "none", is_running=lambda: False) == []


def _wait_until(check, seconds=20):
    deadline = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.05)


def test_real_keeper_process_survives_and_restores(broken):
    user_dir, folder, before = broken
    backend = FakeBackend(user_dir)
    backend.marker.touch()
    process = keeper.Keeper(folder, backend.keeper_command)
    process.game_started(4242)
    process.abandon()  # what the system does when the server is killed
    _wait_until(lambda: not (folder / keeper.BACKUP_NAME).exists())
    assert player_files(user_dir) == before and not backend.marker.exists()


def test_keeper_that_cannot_start(tmp_path, monkeypatch):
    with pytest.raises(OSError, match="could not be started"):
        keeper.Keeper(tmp_path, [str(tmp_path / "missing.exe")])


def test_end_game_checks_the_name_of_the_process(monkeypatch):
    calls = []
    monkeypatch.setattr(subprocess, "run", lambda args, **kwargs: calls.append(args))
    keeper._end_game(12)
    assert calls == [[system_tool("taskkill"), "/PID", "12", "/FI", "IMAGENAME eq ck3.exe", "/F"]]


def test_main_refuses_other_arguments():
    assert keeper.main([]) == 2
