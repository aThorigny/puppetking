"""Restore the player's files even when the server is killed.

An MCP client may stop a server without warning, a few seconds after closing its input.
Closing CK3 and copying the saves back can take longer than that. So each game session has
a *keeper*: a small separate process that waits on a pipe held by the server. The pipe
closes when the server dies, however it dies; the keeper then ends the game that this
session started and runs the guardian's restore.

If the client also killed the keeper, the next launch repairs the session, but only when no
player file has changed since: a restore done after the player has played again would undo
their game. When in doubt nothing is touched and the person is told what to do.
"""

from __future__ import annotations

import contextlib
import json
import math
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

from ..guardian import ROOT_FILES, Guardian, Report
from ..system_tool import system_tool

RECORD_NAME = "agent_session.json"
LOCK_NAME = "agent_recovery.lock"
BACKUP_NAME = "_guardian_backup"
#: A session whose record is younger than this may still be running.
ALIVE_SECONDS = 30.0
#: The game can write its last files a little after the last sign of life of the server.
CHANGE_MARGIN = 120.0
#: A recovery lock older than this belongs to a process that died.
LOCK_SECONDS = 600.0
#: ``-P`` keeps the current folder out of the import path of the new process.
COMMAND = [sys.executable, "-P", "-m", "puppetking.agent.keeper"]


@dataclass(frozen=True, slots=True)
class Leftover:
    """A session folder that still holds a guardian backup."""

    folder: Path
    status: str  # "restored", "active", "changed", "game_running", "failed"
    detail: str = ""


# --- session record ----------------------------------------------------------


def write_record(folder: Path, user_dir: Path, *, now: float | None = None) -> None:
    """Write the sign of life of a session (time and CK3 user directory)."""
    data = {"alive": time.time() if now is None else now, "user_dir": str(user_dir)}
    path = folder / RECORD_NAME
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    os.replace(tmp, path)


def read_record(folder: Path) -> tuple[float, Path] | None:
    """Return ``(last sign of life, user directory)``, or None if the record is unreadable."""
    try:
        data = json.loads((folder / RECORD_NAME).read_text(encoding="utf-8"))
        alive, user_dir = float(data["alive"]), Path(data["user_dir"])
    except (OSError, ValueError, KeyError, TypeError, OverflowError):
        return None
    return (alive, user_dir) if math.isfinite(alive) else None


def _latest_change(user_dir: Path) -> float:
    """Return the latest modification time among the files the guardian looks after."""
    latest = 0.0
    paths = [user_dir / name for name in ROOT_FILES]
    with contextlib.suppress(OSError):
        paths += list((user_dir / "save games").iterdir())
    for path in paths:
        with contextlib.suppress(OSError):
            if path.is_file():
                latest = max(latest, path.stat().st_mtime)
    return latest


# --- recovery ----------------------------------------------------------------


def _take_lock(folder: Path) -> bool:
    lock = folder / LOCK_NAME
    for _ in range(2):
        try:
            os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            return True
        except FileExistsError:
            try:
                if time.time() - lock.stat().st_mtime < LOCK_SECONDS:
                    return False
                lock.unlink()
            except OSError:
                return False
    return False


def restore_session(folder: Path, user_dir: Path) -> Report:
    """Run the guardian's restore for ``folder``; delete the backup if nothing is odd."""
    backup = folder / BACKUP_NAME
    report = Guardian.resume(user_dir, backup).restore(folder)
    if not report.anomalies:
        shutil.rmtree(backup, ignore_errors=True)
    return report


def recover(
    folder: Path,
    *,
    is_running: Callable[[], bool],
    just_died: bool = False,
) -> Leftover | None:
    """Repair one interrupted session, or say why it was left alone.

    Returns None when ``folder`` holds no backup. ``just_died`` is passed by the keeper,
    which acts the moment the server disappears: the player had no time to start a game.
    """
    if not (folder / BACKUP_NAME / "snapshot.json").is_file():
        return None
    record = read_record(folder)
    if record is None:
        return Leftover(folder, "failed", "the session record is missing or unreadable")
    alive, user_dir = record
    if not just_died and time.time() - alive < ALIVE_SECONDS:
        return Leftover(folder, "active", "another session is running or has just stopped")
    if is_running():
        return Leftover(folder, "game_running", "Crusader Kings III is running")
    if not just_died and _latest_change(user_dir) > alive + CHANGE_MARGIN:
        return Leftover(
            folder, "changed", "a save or a settings file was changed after the interruption"
        )
    if not _take_lock(folder):
        return Leftover(folder, "active", "the files are being restored")
    try:
        report = restore_session(folder, user_dir)
    except (OSError, ValueError, KeyError) as exc:
        return Leftover(folder, "failed", f"{type(exc).__name__}: {exc}")
    finally:
        with contextlib.suppress(OSError):
            (folder / LOCK_NAME).unlink()
    if report.anomalies:
        return Leftover(folder, "failed", "; ".join(report.anomalies))
    return Leftover(folder, "restored", f"{len(report.restored)} file(s) restored")


def has_leftovers(output: Path) -> bool:
    """Return True if a session under ``output`` still holds a guardian backup."""
    return any(output.glob(f"*/{BACKUP_NAME}/snapshot.json"))


def recover_all(output: Path, *, is_running: Callable[[], bool]) -> list[Leftover]:
    """Repair every interrupted session found directly under ``output``."""
    if not output.is_dir():
        return []
    found = (
        recover(folder, is_running=is_running)
        for folder in sorted(output.iterdir())
        if folder.is_dir()
    )
    return [item for item in found if item is not None]


# --- the keeper process ------------------------------------------------------


def _end_game(pid: int) -> None:
    """End the game started by this session; the name filter guards against a reused PID."""
    subprocess.run(  # noqa: S603  fixed argument list, no shell
        [system_tool("taskkill"), "/PID", str(pid), "/FI", "IMAGENAME eq ck3.exe", "/F"],
        check=False,
        capture_output=True,
        stdin=subprocess.DEVNULL,
    )


def watch(
    pipe: TextIO,
    folder: Path,
    *,
    is_running: Callable[[], bool],
    end_game: Callable[[int], None] = _end_game,
    wait: float = 60.0,
) -> Leftover | None:
    """Wait for the server to finish or die; in the second case, close the game and restore.

    The server writes ``pid <n>`` once the game has started and ``done`` once the files
    are restored.
    """
    pid: int | None = None
    try:
        for line in pipe:
            word, _, value = line.strip().partition(" ")
            if word == "done":
                return None
            if word == "pid" and value.isdigit():
                pid = int(value)
    except (OSError, ValueError):
        pass  # a broken pipe means the same as a closed one
    if not (folder / BACKUP_NAME / "snapshot.json").is_file():
        return None
    if pid is not None:
        end_game(pid)
        deadline = time.monotonic() + wait
        while is_running() and time.monotonic() < deadline:
            time.sleep(0.5)
        time.sleep(min(2.0, wait))  # as Game.close: let Windows release the files
    result = recover(folder, is_running=is_running, just_died=True)
    if result is not None:
        with (
            contextlib.suppress(OSError),
            (folder / "pilot_log.txt").open("a", encoding="utf-8") as log,
        ):
            stamp = time.strftime("%Y-%m-%d %H:%M:%S")
            log.write(f"[{stamp}] keeper: server stopped, {result.status} ({result.detail})\n")
    return result


class Keeper:
    """The server's end of the pipe to the keeper process."""

    def __init__(self, folder: Path, command: list[str] | None = None):
        self._pipe: TextIO | None = None
        args = [*(command or COMMAND), "--detach", str(folder)]
        for flags in _creation_flags():
            try:
                proc = subprocess.Popen(  # noqa: S603  argument list built by Puppet King
                    args,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    text=True,
                    encoding="utf-8",
                    **flags,
                )
            except OSError:
                continue
            # The first process only starts the real keeper, then exits: a client that
            # kills the server's process tree does not find the keeper in it.
            try:
                code = proc.wait(30)
            except subprocess.TimeoutExpired:
                proc.kill()
                code = 1
            if code == 0:
                self._pipe = proc.stdin
                return
            if proc.stdin is not None:
                proc.stdin.close()
        raise OSError("the process that protects the player's files could not be started")

    def _send(self, line: str) -> None:
        if self._pipe is not None:
            with contextlib.suppress(OSError, ValueError):
                self._pipe.write(line + "\n")
                self._pipe.flush()

    def game_started(self, pid: int) -> None:
        self._send(f"pid {pid}")

    def done(self) -> None:
        """Tell the keeper that the files are restored, and let it exit."""
        self._send("done")
        self.abandon()

    def abandon(self) -> None:
        """Close the pipe: unless ``done`` was sent, the keeper restores the files."""
        pipe, self._pipe = self._pipe, None
        if pipe is not None:
            with contextlib.suppress(OSError):
                pipe.close()


def _creation_flags() -> list[dict[str, object]]:
    if sys.platform != "win32":
        return [{"start_new_session": True}]
    base = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    # Leaving the client's job object is refused by some clients: then stay inside it.
    return [
        {"creationflags": base | subprocess.CREATE_BREAKAWAY_FROM_JOB},
        {"creationflags": base},
    ]


def main(
    argv: list[str] | None = None,
    *,
    command: list[str] | None = None,
    is_running: Callable[[], bool] | None = None,
    end_game: Callable[[int], None] = _end_game,
) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) == 2 and args[0] == "--detach":
        kwargs = _creation_flags()[-1]
        subprocess.Popen(  # noqa: S603  argument list built by Puppet King
            [*(command or COMMAND), args[1]],
            stdin=sys.stdin,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            **kwargs,
        )
        return 0
    if len(args) != 1:
        return 2
    if is_running is None:
        from ..game import is_game_running as is_running
    watch(sys.stdin, Path(args[0]), is_running=is_running, end_game=end_game)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
