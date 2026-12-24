"""The process that restores the player files when the test run was killed."""

from __future__ import annotations

import os
import subprocess
import sys
import time
import types
from pathlib import Path

import pytest

from puppetking import guardian as guardian_mod
from puppetking import restore_watch
from puppetking.guardian import Guardian, ProcessId, backup_id
from puppetking.restore_watch import Ending, Watch

GAME = ProcessId(222, 2.0)
start = restore_watch.start  # conftest.py replaces it during the tests


class World:
    """Player files changed by a session whose owner and game are fake processes."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.user = tmp_path / "user"
        self.saves = self.user / "save games"
        self.output = tmp_path / "out"
        self.backup = self.output / "_guardian_backup"
        self.saves.mkdir(parents=True)
        self.settings = self.user / "pdx_settings.txt"
        self.settings.write_text("mine", encoding="utf-8")
        self.protect()
        self.settings.write_text("changed by the game", encoding="utf-8")
        (self.saves / "looking_around.ck3").write_text("new", encoding="utf-8")
        self.alive = {GAME.pid: GAME.start}
        self.script: list = []
        self.slept = 0.0
        self.other_game = False
        self.still_listed = False  # the game of the run, by Windows, after its end
        self.watch = Watch(str(self.user), str(self.backup), str(self.output))
        monkeypatch.setattr(guardian_mod, "_process_start", self.alive.get)

    def protect(self) -> None:
        Guardian(self.user, self.backup).protect()

    def sleep(self, seconds: float) -> None:
        self.slept += seconds
        if self.script:
            self.script.pop(0)()

    def log(self) -> str:
        path = self.output / "pilot_log.txt"
        return path.read_text(encoding="utf-8") if path.exists() else ""

    def run(self, *script, end=lambda: Ending(False, GAME)) -> str | None:
        """``script``: what happens at each pause once the owner is gone."""
        self.script = list(script)
        outcome = restore_watch.run(
            self.watch,
            end,
            lambda: self.other_game or self.still_listed,
            lambda pid: pid != GAME.pid or self.other_game,
            sleep=self.sleep,
        )
        assert not self.script
        return outcome

    @property
    def restored(self) -> bool:
        return self.settings.read_text(encoding="utf-8") == "mine"


@pytest.fixture
def world(tmp_path, monkeypatch) -> World:
    return World(tmp_path, monkeypatch)


def test_restores_once_the_owner_and_then_the_game_are_gone(world):
    def game_still_open():
        assert not world.restored
        assert "restored when the game closes" in world.log()

    outcome = world.run(game_still_open, lambda: world.alive.pop(GAME.pid))
    assert outcome.startswith("player files restored")
    assert world.restored
    assert (world.output / "looking_around.ck3").is_file()
    assert list(world.saves.iterdir()) == []
    assert not world.backup.exists()


def test_does_nothing_when_released(world):
    # The backup is still there when the restore met anomalies: it is not done twice.
    assert world.run(end=lambda: Ending(True, GAME)) is None
    assert not world.restored
    assert world.log() == ""


def test_does_nothing_when_the_owner_died_just_after_the_restore(world):
    def killed():
        (world.backup / "snapshot.json").unlink()
        return Ending(False, GAME)

    assert world.run(end=killed) is None
    assert world.log() == ""


def test_leaves_the_backup_of_a_later_run_alone(world):
    def killed():
        (world.backup / "snapshot.json").unlink()
        world.protect()
        return Ending(False, GAME)

    assert world.run(end=killed) is None
    assert (world.backup / "snapshot.json").is_file()


def test_never_restores_while_another_game_runs(world):
    world.alive.clear()
    world.other_game = True
    outcome = world.run()
    assert "player files not restored" in outcome
    assert f'puppetking restore "{world.output}"' in outcome
    assert not world.restored
    assert (world.backup / "snapshot.json").is_file()


@pytest.mark.parametrize("start", [GAME.start, None])
def test_a_game_that_windows_is_slow_to_free_is_not_taken_for_another_one(world, start):
    world.alive.clear()
    world.still_listed = True
    pauses = [lambda: None] * (9 if start is None else 10)
    outcome = world.run(
        *pauses,
        lambda: setattr(world, "still_listed", False),
        end=lambda: Ending(False, ProcessId(GAME.pid, start)),
    )
    assert outcome.startswith("player files restored") and world.restored


def test_a_game_that_windows_never_frees_is_not_waited_for_without_end(world):
    world.alive.clear()
    world.still_listed = True
    assert "player files not restored" in world.run()
    assert world.slept == restore_watch._SETTLE_SECONDS + restore_watch.CLOSING_SECONDS
    assert not world.restored and backup_id(world.backup) is not None


def test_a_game_started_and_closed_while_windows_frees_the_first_one_stops_all(world):
    """The player started the game again: what it wrote is theirs, even once it is closed."""
    world.alive.clear()
    world.still_listed = True
    seen = []

    def started_again():
        world.other_game = True

    def is_another_running(pid):
        seen.append(world.other_game)
        return world.other_game

    def sleep(seconds):
        world.sleep(seconds)
        if world.slept == restore_watch._SETTLE_SECONDS + 5:
            started_again()
        elif world.slept == restore_watch._SETTLE_SECONDS + 10:
            world.still_listed = world.other_game = False

    outcome = restore_watch.run(
        world.watch,
        lambda: Ending(False, GAME),
        lambda: world.other_game or world.still_listed,
        is_another_running,
        sleep=sleep,
    )
    assert "player files not restored" in outcome and seen == [False] * 5 + [True]
    assert not world.restored and backup_id(world.backup) is not None


def test_never_restores_when_another_game_starts_during_the_wait_for_the_lock(world, monkeypatch):
    world.alive.clear()
    answers = [False, True]
    outcome = restore_watch.run(
        world.watch,
        lambda: Ending(False, GAME),
        lambda: answers.pop(0),
        lambda pid: False,
        sleep=world.sleep,
    )
    assert "player files not restored" in outcome
    assert not world.restored and backup_id(world.backup) is not None


def test_unknown_game_restores_after_a_quiet_time(world):
    assert world.run(end=lambda: Ending(False)).startswith("player files restored")
    assert world.slept == restore_watch.UNKNOWN_GAME_SECONDS


def test_unknown_game_that_shows_up_is_never_taken_for_the_one_of_the_run(world):
    def appears():
        world.other_game = True

    outcome = world.run(lambda: None, appears, end=lambda: Ending(False))
    assert "player files not restored" in outcome
    assert not world.restored and backup_id(world.backup) is not None


def test_a_game_that_had_already_exited_is_not_waited_for(world):
    world.alive[GAME.pid] = 60.0  # its number is used again
    outcome = world.run(end=lambda: Ending(False, ProcessId(GAME.pid, None)))
    assert outcome.startswith("player files restored") and world.slept == 0


def test_a_reused_process_id_is_not_the_same_process(world):
    world.alive[GAME.pid] = 60.0
    assert world.run().startswith("player files restored")


def test_never_undoes_a_game_played_since_the_one_of_the_run(world):
    """The script stayed open for long after its game had ended, and was then killed."""
    world.alive.clear()
    long_ago = time.time() - 3600
    outcome = world.run(end=lambda: Ending(False, GAME, long_ago))
    assert "you may have played since" in outcome
    assert f'puppetking restore "{world.output}"' in outcome
    assert not world.restored and backup_id(world.backup) is not None
    assert "will be restored" not in world.log()


def test_restores_when_nothing_changed_since_the_game_ended(world):
    world.alive.clear()
    outcome = world.run(end=lambda: Ending(False, GAME, time.time() - 5))
    assert outcome.startswith("player files restored") and world.restored


def test_the_end_of_the_game_is_noted_while_the_owner_lives(monkeypatch):
    monkeypatch.setattr(restore_watch, "POLL_SECONDS", 0.01)
    alive = {GAME.pid: GAME.start}
    monkeypatch.setattr(guardian_mod, "_process_start", alive.get)
    named = b"game [222, 2.0]\n"

    def owner(game_ends):
        yield named
        if game_ends:
            alive.clear()
        time.sleep(0.5)

    assert restore_watch._wait_for_owner(owner(False)) == Ending(False, GAME)
    ending = restore_watch._wait_for_owner(owner(True))
    assert ending.game == GAME and abs(time.time() - ending.game_ended) < 10
    assert restore_watch._wait_for_owner([named, b"released\n"]).released
    assert restore_watch._wait_for_owner([]) == Ending(False)


def test_keeps_the_backup_when_something_is_wrong(world):
    world.alive.clear()
    (world.saves / "looking_around.ck3").unlink()
    guardian = Guardian.resume(world.user, world.backup)
    assert guardian.restore(world.output).anomalies == []
    lost = world.saves / "campaign.ck3"
    lost.write_text("x", encoding="utf-8")
    (world.backup / "snapshot.json").unlink()
    world.protect()
    lost.unlink()
    assert "missing save: campaign.ck3" in world.run()
    assert world.backup.exists()


def test_says_so_when_the_files_were_restored_during_the_wait(world):
    def restored_by_hand():
        guardian = Guardian.resume(world.user, world.backup)
        guardian.restore(world.output)
        guardian.discard()
        world.settings.write_text("changed since", encoding="utf-8")
        world.alive.clear()

    assert world.run(restored_by_hand) == "nothing changed: the player files were already restored"
    assert world.settings.read_text(encoding="utf-8") == "changed since"


def test_start_says_no_when_the_process_cannot_start(world, monkeypatch):
    def refuse(*_args, **_kwargs):
        raise OSError("no")

    monkeypatch.setattr(restore_watch.subprocess, "Popen", refuse)
    assert start(world.watch) is None


def test_start_says_no_when_the_process_is_not_ready(world, monkeypatch):
    monkeypatch.setattr(restore_watch, "_CODE", "import sys; sys.exit(1)")
    assert start(world.watch) is None


def test_start_says_no_when_the_process_never_answers(world, monkeypatch):
    monkeypatch.setattr(restore_watch, "_CODE", "import sys; sys.stdin.read()")
    monkeypatch.setattr(restore_watch, "_READY_SECONDS", 0.2)
    assert start(world.watch) is None


def test_start_stays_in_the_job_when_it_cannot_leave(world, monkeypatch):
    """Windows refuses the first try: the second one says that it belongs to the job."""
    tries = []
    real = subprocess.Popen

    def popen(*args, creationflags, **kwargs):
        tries.append(creationflags)
        if creationflags & restore_watch.CREATE_BREAKAWAY_FROM_JOB:
            raise PermissionError("access denied")
        return real(*args, **kwargs)

    monkeypatch.setattr(restore_watch, "_CODE", "print('ready', flush=True); input(); input()")
    monkeypatch.setattr(restore_watch, "in_job", lambda pid: True)
    monkeypatch.setattr(restore_watch, "os", types.SimpleNamespace(name="nt"))
    monkeypatch.setattr(restore_watch.subprocess, "Popen", popen)
    watcher = start(world.watch)
    monkeypatch.undo()
    assert len(tries) == 2 and watcher.in_job and watcher.is_alive()
    watcher.release()
    assert not watcher.is_alive()
    watcher.release()  # harmless


def test_the_game_is_named_with_its_start_time():
    line = f"game [{os.getpid()}, 12.5]\n".encode()
    assert restore_watch._read_game(line) == ProcessId(os.getpid(), 12.5)
    assert restore_watch._read_game(b"released\n") is None


@pytest.mark.skipif(os.name != "nt", reason="the game module needs Windows")
@pytest.mark.parametrize("released", [False, True])
def test_real_processes(tmp_path, released):
    """The owner is killed the hard way, then the game ends: the files come back."""
    user, output = tmp_path / "user", tmp_path / "out"
    (user / "save games").mkdir(parents=True)
    settings = user / "pdx_settings.txt"
    settings.write_text("mine", encoding="utf-8")
    Guardian(user, output / "_guardian_backup").protect()
    settings.write_text("changed by the game", encoding="utf-8")

    wait = "import sys; print('up', flush=True); sys.stdin.read()"
    game = subprocess.Popen(  # noqa: S603  fixed argument list, no shell
        [sys.executable, "-c", wait], stdin=subprocess.PIPE, stdout=subprocess.PIPE
    )
    game.stdout.readline()
    owner_code = (
        "import sys, time\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "from puppetking import restore_watch as w\n"
        "watcher = w.start(w.Watch(*sys.argv[3:6]))\n"
        "watcher.game_started(int(sys.argv[2]))\n"  # before the word that gets it killed
        "print(watcher is not None, flush=True)\n"
        "if sys.argv[6] == 'True':\n"
        "    watcher.release()\n"
        "    print(watcher.process.returncode, flush=True)\n"
        "time.sleep(60)\n"
    )
    src = Path(restore_watch.__file__).resolve().parents[1]
    owner = subprocess.Popen(  # noqa: S603  fixed argument list, no shell
        [sys.executable, "-c", owner_code, str(src), str(game.pid), str(user),
         str(output / "_guardian_backup"), str(output), str(released)],
        stdout=subprocess.PIPE,
    )
    try:
        assert owner.stdout.readline().strip() == b"True"
        if released:
            assert owner.stdout.readline().strip() == b"0"
            return
        owner.kill()
        owner.wait(10)
        time.sleep(2)
        assert settings.read_text(encoding="utf-8") == "changed by the game"
        game.stdin.close()
        game.wait(10)
        deadline = time.monotonic() + 30
        while (output / "_guardian_backup").exists() and time.monotonic() < deadline:
            time.sleep(0.2)
        assert settings.read_text(encoding="utf-8") == "mine"
    finally:
        for process in (owner, game):
            process.kill()
            process.communicate()
