"""Restore the player files after the program that drove the game was killed.

:class:`~puppetking.Game` restores the files when it closes the game, and that needs its
Python process: closing the terminal window kills it at once. So ``Game.launch`` calls
:func:`start` as soon as the files are backed up: a second Python process, without a window,
that outlives the first one and usually the terminal.

It waits on a pipe held by the first process, which tells it the game process once there is
one (:meth:`Watcher.game_started`), then that the files were restored
(:meth:`Watcher.release`): it then ends. When the pipe closes without that last word, the
first process is dead: it waits until the player quits the game and does the same restore as
``Game.close``, never while another Crusader Kings III is running, and only from the very
backup it was started for. When the game had ended long before the first process, and a save
or a settings file has changed since, the player has played: nothing is restored. The outcome
goes to ``pilot_log.txt``.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterable
from contextlib import suppress
from dataclasses import asdict, dataclass
from pathlib import Path

from .guardian import (
    AlreadyRestored,
    Guardian,
    ProcessId,
    backup_id,
    needs_restore,
    played_since,
    record_watcher,
)
from .status import _append_log, _process_start
from .windows_job import CREATE_BREAKAWAY_FROM_JOB, in_job

READY = b"ready"
RELEASED = b"released"
GAME = b"game"
POLL_SECONDS = 1.0
#: How long no CK3 must be seen when the first process died before naming its own.
UNKNOWN_GAME_SECONDS = 30
#: How long Windows may still list the game of the run after its end, on a slow computer.
CLOSING_SECONDS = 30
_READY_SECONDS = 30  # to wait for the second process
_RESTORED_BY_ANOTHER = "nothing changed: the player files were already restored"
_SETTLE_SECONDS = 2  # as Game.close: files the game is still writing
_CREATE_NO_WINDOW = 0x08000000  # a hidden console of its own, not the one of the terminal
# The package folder comes last: it can hold modules named like those of Python itself.
_CODE = (
    "import sys; sys.path.append(sys.argv[1]); "
    "from puppetking.restore_watch import main; sys.exit(main())"
)


@dataclass(frozen=True)
class Watch:
    """What to restore."""

    user_dir: str
    backup_dir: str
    output: str


@dataclass(frozen=True)
class Ending:
    """How the wait on the first process ended.

    ``game`` is the game it started, or ``None`` if it died before naming one. ``game_ended``
    is the time at which that game ended, or ``None`` if it was still running.
    """

    released: bool
    game: ProcessId | None = None
    game_ended: float | None = None


def _wait_for_game(
    game: ProcessId | None,
    is_game_running: Callable[[], bool],
    is_another_running: Callable[[int], bool],
    sleep: Callable[[float], None],
) -> bool:
    """Wait for the end of the game of the run; return ``False`` if another one is running."""
    if game is None:
        # It may have been started just before the end: then nothing tells it from yours.
        for _ in range(UNKNOWN_GAME_SECONDS):
            if is_game_running():
                return False
            sleep(1)
        return not is_game_running()
    if game.start is not None:  # without a start time, it had already exited
        while game.is_alive():
            sleep(POLL_SECONDS)
        sleep(_SETTLE_SECONDS)
    for _ in range(CLOSING_SECONDS):
        if not is_game_running():
            return True
        # Give up at once: a game started and closed during this wait would go unnoticed.
        if is_another_running(game.pid):
            return False
        sleep(1)
    return not is_game_running()


def run(
    watch: Watch,
    wait_for_end: Callable[[], Ending],
    is_game_running: Callable[[], bool],
    is_another_running: Callable[[int], bool],
    sleep: Callable[[float], None] = time.sleep,
) -> str | None:
    """Watch until there is nothing left to do; return what was done, for the log.

    ``wait_for_end`` blocks until the first process restored the files, or died.
    ``is_another_running`` says whether a game other than the given process is running.
    """
    backup_dir = Path(watch.backup_dir)
    backup = backup_id(backup_dir)
    if backup is None:
        return None
    ending = wait_for_end()
    if ending.released or backup_id(backup_dir) != backup or not needs_restore(backup_dir):
        return None  # already restored; another run may even have its own backup there
    command = f'python -m puppetking restore "{watch.output}"'
    ended = ending.game_ended
    if ended is not None and played_since(Path(watch.user_dir), ended):
        return (
            "player files not restored: a save or a settings file was changed after the game of "
            "the run had closed, so you may have played since. To see what a restoration would "
            f"change, run: {command}"
        )
    _append_log(
        Path(watch.output),
        "the run was stopped before it restored the player files: "
        "they will be restored when the game closes",
    )
    busy = (
        "a CK3 is running, or Windows did not say, player files not restored: "
        f"close it, then run: {command}"
    )
    if not _wait_for_game(ending.game, is_game_running, is_another_running, sleep):
        return busy
    try:
        guardian = Guardian.resume(Path(watch.user_dir), backup_dir)
        if backup_id(backup_dir) != backup:
            return _RESTORED_BY_ANOTHER
        with guardian.locked():
            if is_game_running():  # started while waiting for the lock
                return busy
            report = guardian.restore(Path(watch.output))
            if not report.anomalies:
                guardian.discard()
    except AlreadyRestored:
        return _RESTORED_BY_ANOTHER
    if report.anomalies and not report.unrestored:
        return (
            "player files restored after the run was stopped, but something else had changed "
            f"({'; '.join(report.anomalies)}): the backup is kept in {backup_dir}. Delete it once "
            "you no longer need it"
        )
    if report.anomalies:
        return (
            f"player files restored with anomalies ({'; '.join(report.anomalies)}). "
            f"Once the cause is fixed, run: {command}"
        )
    return (
        f"player files restored after the run was stopped: {len(report.restored)} restored, "
        f"{len(report.moved)} new save(s) moved to the output folder"
    )


class Watcher:
    """The watching process, seen from the process that drives the game.

    Keep it as long as the files are not restored: losing it closes the pipe. ``in_job`` is
    true when Windows may end the watching process together with the terminal.
    """

    def __init__(self, process: subprocess.Popen, in_job: bool = False):
        self.process = process
        self.in_job = in_job

    def is_alive(self) -> bool:
        return self.process.poll() is None

    def game_started(self, pid: int) -> None:
        """Name the game process, whose end the watching process will wait for."""
        data = json.dumps([pid, _process_start(pid)]).encode("ascii")
        with suppress(OSError, ValueError):
            self.process.stdin.write(GAME + b" " + data + b"\n")
            self.process.stdin.flush()

    def release(self) -> None:
        """The player files are restored: end the watching process. Never raises."""
        with suppress(OSError, ValueError, subprocess.TimeoutExpired):
            self.process.stdin.write(RELEASED + b"\n")
            self.process.stdin.close()
            self.process.wait(10)


def _is_ready(process: subprocess.Popen) -> bool:
    """Wait for the first line of the watching process, but not for ever."""
    lines: list[bytes] = []

    def read() -> None:
        with suppress(OSError, ValueError):
            lines.append(process.stdout.readline())

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    reader.join(_READY_SECONDS)
    return bool(lines) and lines[0].strip() == READY


def start(watch: Watch) -> Watcher | None:
    """Start the watching process, or return ``None`` if it is not ready to do its job."""
    package_root = str(Path(__file__).resolve().parents[1])
    # Outside of the terminal's job when it has one: closing it could end this process too.
    flags = [_CREATE_NO_WINDOW | CREATE_BREAKAWAY_FROM_JOB, _CREATE_NO_WINDOW]
    for creationflags in flags if os.name == "nt" else [0]:
        try:
            process = subprocess.Popen(  # noqa: S603  fixed argument list, no shell
                [sys.executable, "-P", "-c", _CODE, package_root],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                cwd=package_root,  # not the output folder: Windows would lock it
                creationflags=creationflags,
                start_new_session=os.name != "nt",
            )
        except OSError:
            continue  # the job does not allow its processes to leave it
        # It can also start and stay in an outer job.
        tied = in_job(process.pid)
        with suppress(OSError):
            process.stdin.write(json.dumps(asdict(watch)).encode("utf-8") + b"\n")
            process.stdin.flush()
            if _is_ready(process):
                process.stdout.close()
                return Watcher(process, tied)
        process.kill()
        process.communicate()
    return None


def _read_game(line: bytes) -> ProcessId | None:
    """Return the process named by a ``game`` line, or ``None`` for any other line."""
    word, _, data = line.partition(b" ")
    if word != GAME:
        return None
    pid, started = json.loads(data)
    return ProcessId(pid, started)


def _wait_for_owner(lines: Iterable[bytes]) -> Ending:
    """Read what the first process says until it restored the files, or died."""
    game = None
    ended: list[float] = []

    def note_end(process: ProcessId) -> None:
        while process.is_alive():
            time.sleep(POLL_SECONDS)
        ended.append(time.time())

    with suppress(OSError):  # the pipe broke: the same as a closed one
        for line in lines:
            if line.strip() == RELEASED:
                return Ending(True, game)
            named = _read_game(line)
            if named is not None:
                game = named
                threading.Thread(target=note_end, args=(game,), daemon=True).start()
    return Ending(False, game, ended[0] if ended else None)


def main() -> int:
    """Entry point of the watching process."""
    # Before it says it is ready: this can fail.
    from .game import another_game_may_be_running, game_may_be_running

    watch = Watch(**json.loads(sys.stdin.buffer.readline().decode("utf-8")))
    with suppress(OSError, ValueError):  # it only tells `restore` that this process exists
        record_watcher(Path(watch.backup_dir))

    def wait_for_end() -> Ending:
        sys.stdout.buffer.write(READY + b"\n")
        sys.stdout.buffer.flush()
        return _wait_for_owner(sys.stdin.buffer)

    try:
        outcome = run(watch, wait_for_end, game_may_be_running, another_game_may_be_running)
    except Exception as exc:  # noqa: BLE001 - nobody sees this process: the log is its voice
        outcome = (
            f"player files not restored ({type(exc).__name__}: {exc}). Close CK3, then run: "
            f'python -m puppetking restore "{watch.output}"'
        )
    if outcome is not None:
        _append_log(Path(watch.output), outcome)
    return 0
