"""The process that restores the player files when the test run was killed."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from puppetking import guardian as guardian_mod
from puppetking import restore_watch
from puppetking.guardian import Guardian
from puppetking.restore_watch import Watch

GAME = 222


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
        self.alive = {GAME: 2.0}
        self.script: list = []
        self.other_game = False
        self.watch = Watch(GAME, 2.0, str(self.user), str(self.backup), str(self.output))
        monkeypatch.setattr(guardian_mod, "_process_start", self.alive.get)

    def protect(self) -> None:
        Guardian(self.user, self.backup).protect()

    def sleep(self, _seconds: float) -> None:
        if self.script:
            self.script.pop(0)()

    def run(self, *script, released=lambda: False) -> str | None:
        """``script``: what happens at each pause once the owner is gone."""
        self.script = list(script)
        outcome = restore_watch.run(
            self.watch, released, lambda: self.other_game, sleep=self.sleep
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
        assert "restored when the game closes" in (world.output / "pilot_log.txt").read_text(
            encoding="utf-8"
        )

    outcome = world.run(game_still_open, lambda: world.alive.pop(GAME))
    assert outcome.startswith("player files restored")
    assert world.restored
    assert (world.output / "looking_around.ck3").is_file()
    assert list(world.saves.iterdir()) == []
    assert not world.backup.exists()


def test_does_nothing_when_released(world):
    # The backup is still there when the restore met anomalies: it is not done twice.
    assert world.run(released=lambda: True) is None
    assert not world.restored
    assert not (world.output / "pilot_log.txt").exists()


def test_does_nothing_when_the_owner_died_just_after_the_restore(world):
    def released():
        (world.backup / "snapshot.json").unlink()
        return False

    assert world.run(released=released) is None
    assert not (world.output / "pilot_log.txt").exists()


def test_leaves_the_backup_of_a_later_run_alone(world):
    def released():
        (world.backup / "snapshot.json").unlink()
        world.protect()
        return False

    assert world.run(released=released) is None
    assert (world.backup / "snapshot.json").is_file()


def test_never_restores_while_another_game_runs(world):
    world.alive.clear()
    world.other_game = True
    assert "another CK3 is running" in world.run()
    assert not world.restored
    assert (world.backup / "snapshot.json").is_file()


def test_a_reused_process_id_is_not_the_same_process(world):
    world.alive[GAME] = 60.0
    assert world.run().startswith("player files restored")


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
    assert restore_watch.start(world.watch) is None


def test_start_says_no_when_the_process_is_not_ready(world, monkeypatch):
    monkeypatch.setattr(restore_watch, "_CODE", "import sys; sys.exit(1)")
    assert restore_watch.start(world.watch) is None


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
        "import os, sys, time\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "from puppetking import restore_watch as w\n"
        "game = int(sys.argv[2])\n"
        "from puppetking.status import _process_start\n"
        "process = w.start(w.Watch(game, _process_start(game), *sys.argv[3:6]))\n"
        "print(process is not None, flush=True)\n"
        "if sys.argv[6] == 'True':\n"
        "    w.release(process)\n"
        "    print(process.returncode, flush=True)\n"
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
