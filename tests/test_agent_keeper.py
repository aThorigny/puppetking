"""Tests for the process that restores the player's files when the server is killed."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import agent_fakes
import pytest
from agent_fakes import START, FakeBackend, make_user_dir, player_files
from windows_jobs import KillJob

from puppetking.agent import keeper
from puppetking.guardian import (
    Guardian,
    ProcessId,
    lock_path,
    read_snapshot,
)
from puppetking.restore_lock import file_lock
from puppetking.system_tool import system_tool

ME = ProcessId.current()
GONE = ProcessId(os.getpid(), 1.0)  # the number of a living process, used again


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
    for name in ("autosave.ck3", "new_from_run.ck3", "."):
        os.utime(user_dir / "save games" / name, (then, then))


def _watch(folder, *, server=GONE, game=None, attempt="t", tied=False, state="watch", **kwargs):
    """Run the keeper here, with the orders of a server that is dead unless told otherwise."""
    keeper.Orders(attempt, server, game, state, tied).write(folder)
    options = {
        "is_running": lambda: False,
        "is_another_running": lambda pid: False,
        "end_game": lambda pid: None,
        "wait": 0,
        **kwargs,
    }
    return keeper.watch(folder, "t", **options)


def _log(folder):
    path = folder / "pilot_log.txt"
    return path.read_text(encoding="utf-8").splitlines() if path.exists() else []


def test_watch_does_nothing_after_a_clean_end(broken):
    _, folder, _ = broken
    ended = []
    result = _watch(folder, server=ME, game=ME, state="done", end_game=ended.append)
    assert result is None and ended == [] and (folder / keeper.BACKUP_NAME).is_dir()
    first, last = _log(folder)
    assert f"watching the server (process {ME.pid})" in first
    assert "the server restored the files" in last
    assert not (folder / keeper.ORDERS_NAME).exists()


def test_watch_ends_the_game_and_restores_when_the_server_dies(broken):
    user_dir, folder, before = broken
    running = [True]
    ended = []

    def end_game(pid):
        ended.append(pid)
        running.clear()

    result = _watch(
        folder, game=ME, is_running=lambda: bool(running), end_game=end_game, wait=1
    )
    assert ended == [ME.pid] and result.status == "restored"
    assert player_files(user_dir) == before
    assert (folder / "new_from_run.ck3").is_file()  # moved, never deleted
    assert not (folder / keeper.BACKUP_NAME).exists()
    assert "keeper: server stopped, restored" in _log(folder)[-1]


@pytest.mark.parametrize("game", [None, GONE, ProcessId(os.getpid(), None)])
def test_only_the_game_of_the_session_is_ended(broken, game):
    """Not named yet, or its number is now the one of another program."""
    user_dir, folder, before = broken
    ended = []
    assert _watch(folder, game=game, end_game=ended.append).status == "restored"
    assert ended == [] and player_files(user_dir) == before


def test_watch_waits_for_a_game_that_ends_with_the_server(broken):
    _, folder, _ = broken
    answers = [True, False, False, False]
    assert _watch(folder, is_running=lambda: answers.pop(0), wait=1).status == "restored"


def test_watch_follows_the_orders_of_a_living_server(broken, monkeypatch):
    user_dir, folder, before = broken
    seen = []

    def sleep(_seconds):
        if not seen:
            seen.append(read_snapshot(folder / keeper.BACKUP_NAME)["watcher"]["pid"])
            (folder / keeper.ORDERS_NAME).write_text("{", encoding="utf-8")  # half read
        elif len(seen) == 1:
            seen.append(None)
            keeper.Orders("t", ME, None, "take over").write(folder)

    monkeypatch.setattr(keeper.time, "sleep", sleep)
    assert _watch(folder, server=ME).status == "restored"
    assert seen == [ME.pid, None] and player_files(user_dir) == before


def test_watch_leaves_when_another_keeper_has_the_job(broken, monkeypatch):
    user_dir, folder, _ = broken
    changed = player_files(user_dir)
    assert _watch(folder, attempt="other") is None
    assert not (folder / keeper.READY_NAME).exists()

    def replaced(_seconds):
        keeper.Orders("other", GONE).write(folder)

    monkeypatch.setattr(keeper.time, "sleep", replaced)
    assert _watch(folder, server=ME) is None
    assert player_files(user_dir) == changed and (folder / keeper.ORDERS_NAME).exists()


def test_watch_ends_with_the_folder_of_a_refused_launch(tmp_path, monkeypatch):
    folder = tmp_path / "session"
    folder.mkdir()
    monkeypatch.setattr(keeper.time, "sleep", lambda _seconds: shutil.rmtree(folder))
    assert _watch(folder, server=ME) is None
    assert not folder.exists()


def test_watch_says_when_another_process_restored_the_files(broken, monkeypatch):
    user_dir, folder, _ = broken
    changed = player_files(user_dir)
    resume = Guardian.resume

    def restored_just_after(*args):
        guardian = resume(*args)
        guardian.discard()
        return guardian

    monkeypatch.setattr(keeper.Guardian, "resume", restored_just_after)
    result = _watch(folder)
    assert (result.status, result.detail) == ("restored", "the files were already restored")
    assert player_files(user_dir) == changed


def test_the_log_says_when_the_keeper_can_be_stopped_with_the_client(broken):
    _, folder, _ = broken
    _watch(folder, tied=True)
    assert "come back at the next start of the server" in _log(folder)[0]


def test_watch_touches_nothing_while_a_game_runs(broken):
    user_dir, folder, _ = broken
    changed = player_files(user_dir)
    result = _watch(folder, game=ME, is_running=lambda: True, wait=0.1)
    assert result.status == "game_running" and player_files(user_dir) == changed


class Clock:
    """Time that passes only in ``sleep``."""

    def __init__(self, monkeypatch):
        self.now = 0.0
        monkeypatch.setattr(keeper.time, "monotonic", lambda: self.now)
        monkeypatch.setattr(keeper.time, "sleep", self.sleep)

    def sleep(self, seconds):
        self.now += seconds


def test_a_game_that_windows_is_slow_to_free_is_waited_for(broken, monkeypatch):
    user_dir, folder, before = broken
    clock = Clock(monkeypatch)
    result = _watch(folder, game=GONE, is_running=lambda: clock.now < 20, wait=60)
    assert result.status == "restored" and player_files(user_dir) == before


def test_a_game_that_windows_never_frees_is_left_to_the_person(broken, monkeypatch):
    user_dir, folder, _ = broken
    files = player_files(user_dir)
    clock = Clock(monkeypatch)
    result = _watch(folder, game=GONE, is_running=lambda: True, wait=60)
    assert result.status == "game_running" and clock.now == keeper.CLOSING_SECONDS + 2
    assert keeper.recover(folder, is_running=lambda: False).status == "left"
    assert player_files(user_dir) == files


def test_the_player_s_game_is_not_waited_for_and_its_saves_stay(broken, monkeypatch):
    """They start it 5 seconds after the end of the other one, and quit it soon after."""
    user_dir, folder, _ = broken
    clock = Clock(monkeypatch)
    result = _watch(
        folder,
        game=GONE,
        is_running=lambda: clock.now < 10,
        is_another_running=lambda pid: pid == GONE.pid and 5 <= clock.now < 10,
        wait=60,
    )
    assert result.status == "game_running" and clock.now == 5
    assert "python -m puppetking restore" in "\n".join(_log(folder))
    # The player quits: what they saved is theirs, whatever the dates say.
    files = player_files(user_dir)
    assert keeper.recover(folder, is_running=lambda: False).status == "left"
    assert _watch(folder).status == "left"
    assert player_files(user_dir) == files


def test_a_server_that_dies_long_after_its_game_undoes_nothing(broken):
    user_dir, folder, before = broken
    keeper.write_record(folder, user_dir, game_ended=time.time() - 600)
    files = player_files(user_dir)
    assert _watch(folder, game=GONE).status == "changed"
    assert player_files(user_dir) == files
    keeper.write_record(folder, user_dir, game_ended=time.time())  # the game had just ended
    assert _watch(folder, game=GONE).status == "restored"
    assert player_files(user_dir) == before


def test_watch_leaves_the_files_when_the_server_says_so(broken):
    user_dir, folder, _ = broken
    files = player_files(user_dir)
    assert _watch(folder, server=ME, state="leave") is None
    assert player_files(user_dir) == files and "to the person" in _log(folder)[-1]


def test_nothing_is_restored_when_a_game_starts_during_the_wait_for_the_lock(broken):
    user_dir, folder, _ = broken
    changed = player_files(user_dir)
    answers = [False, False, True]
    assert _watch(folder, is_running=lambda: answers.pop(0)).status == "game_running"
    assert player_files(user_dir) == changed and (folder / keeper.BACKUP_NAME).is_dir()


def test_recover_waits_for_a_keeper_at_work(broken):
    user_dir, folder, _ = broken
    _age(folder, user_dir, 60)
    helper = subprocess.Popen(  # noqa: S603  fixed argument list, no shell
        [sys.executable, "-c", "input()"], stdin=subprocess.PIPE
    )
    try:
        path = folder / keeper.BACKUP_NAME / "snapshot.json"
        snapshot = json.loads(path.read_text(encoding="utf-8"))
        start = keeper._process_start(helper.pid)
        snapshot["watcher"] = {"pid": helper.pid, "start": start}
        snapshot["session"] = {"pid": GONE.pid + 1, "start": 1.0}
        path.write_text(json.dumps(snapshot), encoding="utf-8")
        assert keeper.recover(folder, is_running=lambda: False).status == "restoring"
    finally:
        helper.kill()
        helper.communicate()
    assert keeper.recover(folder, is_running=lambda: False).status == "restored"


def test_watch_touches_nothing_when_windows_cannot_tell_if_the_game_runs(broken):
    user_dir, folder, _ = broken
    before = player_files(user_dir)

    def unknown():
        raise RuntimeError("cannot tell whether Crusader Kings III is running")

    left = _watch(folder, game=ME, is_running=unknown)
    assert left is not None and left.status == "game_running"
    assert player_files(user_dir) == before
    assert (folder / keeper.BACKUP_NAME / "snapshot.json").is_file()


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


@pytest.mark.parametrize("action", ["copied", "renamed"])
def test_recover_notices_a_save_copied_or_renamed_since(broken, action):
    user_dir, folder, _ = broken
    saves = user_dir / "save games"
    (saves / "campaign.ck3").write_text("player", encoding="utf-8")
    os.utime(saves / "campaign.ck3", (1_000_000_000, 1_000_000_000))
    _age(folder, user_dir, 3600)
    if action == "copied":
        shutil.copy2(saves / "campaign.ck3", saves / "my copy.ck3")
    else:
        (saves / "campaign.ck3").rename(saves / "my copy.ck3")
    assert keeper.recover(folder, is_running=lambda: False).status == "changed"
    assert (saves / "my copy.ck3").is_file()


def test_recover_tries_again_after_a_file_was_locked(broken, monkeypatch):
    user_dir, folder, before = broken
    _age(folder, user_dir, 3600)
    real = shutil.copy2

    def _locked(src, dest, **kwargs):
        if os.path.basename(dest) == "autosave.ck3":
            raise PermissionError(13, "locked")
        return real(src, dest, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(shutil, "copy2", _locked)
        assert keeper.recover(folder, is_running=lambda: False).status == "failed"
    assert keeper.recover(folder, is_running=lambda: False).status == "restored"
    assert player_files(user_dir) == before


def test_recover_reports_what_it_cannot_do(broken):
    user_dir, folder, _ = broken
    _age(folder, user_dir, 60)
    lock = lock_path(folder / keeper.BACKUP_NAME)
    with file_lock(lock, {"pid": 1}, 0):
        assert keeper.recover(folder, is_running=lambda: False).status == "restoring"
    lock.touch()  # left by a process that was killed
    (folder / keeper.BACKUP_NAME / "snapshot.json").write_text("{", encoding="utf-8")
    assert keeper.recover(folder, is_running=lambda: False).status == "failed"
    (folder / keeper.RECORD_NAME).unlink()
    assert keeper.recover(folder, is_running=lambda: False).status == "failed"


@pytest.mark.parametrize("alive", ["NaN", "1e999", '1, "game_ended": NaN'])
def test_recover_refuses_a_record_without_a_real_date(broken, alive):
    user_dir, folder, _ = broken
    before = player_files(user_dir)
    text = f'{{"alive": {alive}, "user_dir": {keeper.json.dumps(str(user_dir))}}}'
    (folder / keeper.RECORD_NAME).write_text(text, encoding="utf-8")
    assert keeper.recover(folder, is_running=lambda: False).status == "failed"
    assert player_files(user_dir) == before


def test_a_kept_backup_whose_files_are_back_no_longer_counts(broken):
    user_dir, folder, _ = broken
    (user_dir / "save games" / "MyRealCampaign.ck3").write_text("odd", encoding="utf-8")
    _age(folder, user_dir, 60)
    result = keeper.recover_all(folder.parent, is_running=lambda: False)[0]
    assert result.status == "restored" and "MyRealCampaign" in result.detail
    assert (folder / keeper.BACKUP_NAME / "snapshot.json").is_file()
    assert (user_dir / "save games" / "autosave.ck3").read_text(encoding="utf-8") != "run"

    # Neither the next launch nor a keeper touches the files again.
    (user_dir / "save games" / "autosave.ck3").write_text("played since", encoding="utf-8")
    assert not keeper.has_leftovers(folder.parent)
    assert keeper.recover_all(folder.parent, is_running=lambda: False) == []
    assert _watch(folder) is None
    assert (user_dir / "save games" / "autosave.ck3").read_text(encoding="utf-8") == "played since"


def test_recover_all_without_a_folder(tmp_path):
    assert keeper.recover_all(tmp_path / "none", is_running=lambda: False) == []


def _has_watcher(folder):
    try:
        return "watcher" in read_snapshot(folder / keeper.BACKUP_NAME)
    except PermissionError:  # the other process is replacing the file
        return False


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
    helper = process._process
    assert helper.is_alive() and helper.pid != os.getpid()
    _wait_until(lambda: _has_watcher(folder))
    process.abandon()
    time.sleep(0.5)
    assert player_files(user_dir) != before  # a game is running
    backend.marker.unlink()
    _wait_until(lambda: not (folder / keeper.BACKUP_NAME).exists())
    assert player_files(user_dir) == before
    _wait_until(lambda: not helper.is_alive())


def test_real_keeper_process_ends_after_a_normal_end(tmp_path):
    user_dir = make_user_dir(tmp_path)
    process = keeper.Keeper(tmp_path, FakeBackend(user_dir).keeper_command)
    process.done()
    assert not process._process.is_alive()
    assert not list(tmp_path.glob("agent_keeper*"))


def test_the_usual_command_starts_the_keeper(tmp_path):
    done = subprocess.run(  # noqa: S603  fixed argument list, no shell
        [*keeper.COMMAND, "one", "two", "three"], check=False
    )
    assert done.returncode == 2


def _pretend_windows(monkeypatch, *ways):
    """Each way gives its answer; the keeper is ready when it started."""
    tried = []

    def way(name, answer):
        def start(command, args):
            tried.append(name)
            return answer

        return start

    monkeypatch.setattr(keeper, "_ways_to_start", lambda: [way(*pair) for pair in ways])
    monkeypatch.setattr(keeper.Keeper, "_is_ready", lambda self: True)
    return tried


def test_the_keeper_takes_the_first_way_out_of_the_job(tmp_path, monkeypatch):
    tried = _pretend_windows(monkeypatch, ("flag", None), ("windows", False), ("inside", True))
    assert keeper.Keeper(tmp_path).tied is False
    assert tried == ["flag", "windows"] and not keeper.Orders.read(tmp_path).tied


def test_a_keeper_that_cannot_leave_the_job_says_so(tmp_path, monkeypatch, caplog):
    _pretend_windows(monkeypatch, ("flag", None), ("windows", None), ("inside", True))
    assert keeper.Keeper(tmp_path).tied is True
    assert keeper.Orders.read(tmp_path).tied
    assert "way 2: tied=None in" in caplog.text and "way 3: tied=True in" in caplog.text


# --- the server, killed with everything its client started --------------------

_SERVER = """
import sys, time
from pathlib import Path
sys.path[:0] = sys.argv[1:3]
sys.stdin.readline()
from agent_fakes import START, FakeBackend, FakeGame
from puppetking.agent import keeper
user_dir, folder, when, way = Path(sys.argv[3]), Path(sys.argv[4]), sys.argv[5], sys.argv[6]
if way == "inside":
    keeper.start_outside_jobs = lambda command: None
backend = FakeBackend(user_dir)
keeper.write_record(folder, user_dir)
helper = keeper.Keeper(folder, backend.keeper_command)
class Control:
    def game_started(self, pid):
        if when == "named":
            helper.game_started(pid)
if when == "no game":
    keeper.Guardian(user_dir, folder / keeper.BACKUP_NAME).protect()
else:
    FakeGame(backend, Control(), START, folder)
print("tied" if helper.tied else "free", flush=True)
time.sleep(60)
"""


@pytest.fixture
def client(tmp_path):
    """Start a server as some clients do; ``end`` closes the job."""
    user_dir = make_user_dir(tmp_path)
    folder = tmp_path / "out" / "session-20261223-120000"
    folder.mkdir(parents=True)
    job = KillJob()
    servers = []

    def start(when, way="any"):
        here = Path(agent_fakes.__file__).parent
        source = Path(keeper.__file__).parents[2]
        server = subprocess.Popen(  # noqa: S603  fixed argument list, no shell
            [sys.executable, "-c", _SERVER, str(source), str(here), str(user_dir), str(folder),
             when, way],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
        )  # fmt: skip
        servers.append(server)
        job.add(server)
        server.stdin.write("go\n")
        server.stdin.flush()
        return server.stdout.readline().strip()

    yield start, job.close, user_dir, folder
    job.close()
    for server in servers:
        server.kill()
        server.communicate()


@pytest.mark.skipif(os.name != "nt", reason="jobs exist only on Windows")
@pytest.mark.parametrize("when", ["no game", "not named", "named"])
def test_files_come_back_when_the_job_of_the_client_is_closed(client, when):
    start, end, user_dir, folder = client
    before = player_files(user_dir)
    assert start(when) == "free"
    if when != "no game":
        assert player_files(user_dir) != before
    end()
    _wait_until(lambda: not (folder / keeper.BACKUP_NAME).exists(), 40)
    assert player_files(user_dir) == before


@pytest.mark.skipif(os.name != "nt", reason="jobs exist only on Windows")
def test_a_keeper_kept_in_the_job_dies_with_it_but_had_said_so(client):
    start, end, user_dir, folder = client
    assert start("named", "inside") == "tied"
    _wait_until(lambda: _log(folder))
    end()
    assert "come back at the next start of the server" in _log(folder)[0]
    before = player_files(user_dir)
    time.sleep(3)
    assert player_files(user_dir) == before and (folder / keeper.BACKUP_NAME).exists()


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
