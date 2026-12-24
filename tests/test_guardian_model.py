"""Random runs, killed at any moment: every file comes back and nothing of the player is lost.

Each case draws the files of the player, what the run and then the player write, and the
moments at which the restoration is killed. The seeds are fixed, so the CI always runs the
same cases and a failure can be replayed with its number.
"""

from __future__ import annotations

import os
import random
import sys
from pathlib import Path

import pytest

from puppetking.guardian import (
    CREATED_IF_ABSENT,
    ROOT_FILES,
    AlreadyRestored,
    Guardian,
    backup_id,
)

CASES = 80
CHANGES = {
    *("os.rename", "os.remove", "os.mkdir", "os.rmdir", "os.utime", "os.truncate"),
    *("shutil.copyfile", "shutil.copystat", "shutil.rmtree"),
}
GAME_WRITES = [
    *("save games/autosave.ck3", "save games/autosave_1.ck3", "save games/new.ck3"),
    *("last_save.ck3", "continue_game.json", "dlc_load.json"),
]
PLAYER_WRITES = [
    *("save games/autosave.ck3", "save games/Mine.ck3", "save games/later.ck3"),
    *("save games/new.ck3", "dlc_load.json"),
]


class Killed(BaseException):
    """Stands for the end of the process."""


class Killer:
    """Raise :class:`Killed` at the n-th change on the disk made by this thread."""

    def __init__(self) -> None:
        self.left: int | None = None

    def __call__(self, event: str, args: tuple) -> None:
        if self.left is None:
            return
        writes = event == "open" and isinstance(args[1], str) and set(args[1]) & set("wax+")
        if event in CHANGES or writes:
            self.left -= 1
            if self.left <= 0:
                self.left = None
                raise Killed


@pytest.fixture(scope="module")
def killer() -> Killer:
    hook = Killer()
    sys.addaudithook(hook)  # it cannot be removed: it does nothing while ``left`` is None
    return hook


def _contents(folder: Path) -> dict[str, str]:
    return {
        path.relative_to(folder).as_posix(): path.read_text(encoding="utf-8")
        for path in folder.rglob("*")
        if path.is_file()
    }


class Files:
    """Writes files whose content is unique and says who wrote it."""

    def __init__(self, folder: Path, draw: random.Random) -> None:
        self.folder, self.draw, self.count = folder, draw, 0

    def write(self, name: str, who: str) -> None:
        self.count += 1
        path = self.folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"{who} {self.count}" + "." * self.draw.randrange(3), encoding="utf-8")
        moment = 1_700_000_000 + self.count
        os.utime(path, (moment, moment))


def _restore(user_dir: Path, output: Path, draw: random.Random, killer: Killer) -> int:
    """Restore, again in another process each time it is killed; return the number of kills."""
    backup = output / "_guardian_backup"
    for kills in range(5):
        killer.left = draw.randint(1, 40) if kills < 4 else None
        try:
            guardian = Guardian.resume(user_dir, backup)
            with guardian.locked(5):
                report = guardian.restore(output)
                assert report.anomalies == []
                guardian.discard()
            return kills
        except AlreadyRestored:
            return kills
        except Killed:
            if backup_id(backup) is None:  # everything was restored
                return kills + 1
        finally:
            killer.left = None
    raise AssertionError("never restored")


@pytest.mark.parametrize("block", range(4))
def test_a_restoration_killed_at_any_moment_loses_nothing(tmp_path, killer, block):
    kills = 0
    for seed in range(block, CASES, 4):
        draw = random.Random(seed)  # noqa: S311  not for security
        user_dir, output = tmp_path / f"{seed}" / "ck3", tmp_path / f"{seed}" / "out"
        files = Files(user_dir, draw)
        (user_dir / "save games").mkdir(parents=True)
        for name in (*ROOT_FILES, *PLAYER_WRITES[:2], "save games/autosave_1.ck3"):
            if name not in CREATED_IF_ABSENT or draw.random() < 0.7:
                files.write(name, "before")
        before = _contents(user_dir)

        Guardian(user_dir, output / "_guardian_backup").protect(
            user_dir / "save games" / "Mine.ck3"
        )
        for _ in range(draw.randint(1, 6)):
            files.write(draw.choice(GAME_WRITES), "run")
        for _ in range(draw.randint(0, 5)):
            files.write(draw.choice(PLAYER_WRITES), "played since")
        played = {text for text in _contents(user_dir).values() if text.startswith("played")}

        kills += _restore(user_dir, output, draw, killer)
        assert _contents(user_dir) == before, f"seed {seed}"
        assert played <= set(_contents(output).values()), f"seed {seed}: a file of the player"
    assert kills > CASES / 8, "too few restorations were interrupted to prove anything"
