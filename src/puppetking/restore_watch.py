"""Restore the player files after the program that drove the game was killed.

:class:`~puppetking.Game` restores the files when it closes the game, and that needs its
Python process: closing the terminal window kills it at once. While the game is left open
for the player (``--ck3-keep-open``), that is easy to do, so :func:`start` first launches a
second Python process, without a window, that outlives the terminal.

It waits on a pipe held by the first process. :func:`release` tells it that the files were
restored, and it ends. When the pipe closes without that word, the first process is dead:
it then waits until the player quits the game and does the same restore as ``Game.close``,
never while another Crusader Kings III is running, and only from the very backup it was
started for. The outcome goes to ``pilot_log.txt``.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import asdict, dataclass
from pathlib import Path

from .guardian import AlreadyRestored, Guardian, ProcessId, backup_id, record_watcher
from .status import _append_log

READY = b"ready"
RELEASED = b"released"
POLL_SECONDS = 1.0
_RESTORED_BY_ANOTHER = "nothing changed: the player files were already restored"
_SETTLE_SECONDS = 2  # as Game.close: files the game is still writing
_CREATE_BREAKAWAY_FROM_JOB = 0x01000000
_CREATE_NO_WINDOW = 0x08000000  # a hidden console of its own, not the one of the terminal
# The package folder comes last: it can hold modules named like those of Python itself.
_CODE = (
    "import sys; sys.path.append(sys.argv[1]); "
    "from puppetking.restore_watch import main; sys.exit(main())"
)


@dataclass(frozen=True)
class Watch:
    """What to restore. ``game_start`` identifies the game: Windows reuses process ids."""

    game_pid: int
    game_start: float | None
    user_dir: str
    backup_dir: str
    output: str


def run(
    watch: Watch,
    released: Callable[[], bool],
    is_game_running: Callable[[], bool],
    sleep: Callable[[float], None] = time.sleep,
) -> str | None:
    """Watch until there is nothing left to do; return what was done, for the log.

    ``released`` blocks until the first process restored the files (``True``) or died.
    """
    backup_dir = Path(watch.backup_dir)
    backup = backup_id(backup_dir)
    if backup is None:
        return None
    if released() or backup_id(backup_dir) != backup:
        return None  # already restored; another run may even have its own backup there
    _append_log(
        Path(watch.output),
        "the test run was stopped before it restored the player files: "
        "they will be restored when the game closes",
    )
    game = ProcessId(watch.game_pid, watch.game_start)
    while game.is_alive():
        sleep(POLL_SECONDS)
    sleep(_SETTLE_SECONDS)
    recover = f"follow the recovery guide in docs/safety.md (backups in {watch.backup_dir})"
    if is_game_running():
        return f"another CK3 is running, player files not restored: close it, then {recover}"
    try:
        guardian = Guardian.resume(Path(watch.user_dir), backup_dir)
        if backup_id(backup_dir) != backup:
            return _RESTORED_BY_ANOTHER
        with guardian.locked():
            if is_game_running():  # started while waiting for the lock
                return f"a CK3 is running, player files not restored: close it, then {recover}"
            report = guardian.restore(Path(watch.output))
            if not report.anomalies:
                guardian.discard()
    except AlreadyRestored:
        return _RESTORED_BY_ANOTHER
    if report.anomalies:
        return f"player files restored with anomalies, {recover}: {'; '.join(report.anomalies)}"
    return (
        f"player files restored after the run was stopped: {len(report.restored)} restored, "
        f"{len(report.moved)} new save(s) moved to the output folder"
    )


def start(watch: Watch) -> subprocess.Popen | None:
    """Start the watching process, or return ``None`` if it is not ready to do its job.

    Keep the result until the files are restored, then pass it to :func:`release`.
    """
    package_root = str(Path(__file__).resolve().parents[1])
    # Outside of the terminal's job when it has one: closing it would end this process too.
    flags = [_CREATE_NO_WINDOW | _CREATE_BREAKAWAY_FROM_JOB, _CREATE_NO_WINDOW]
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
        with suppress(OSError):
            process.stdin.write(json.dumps(asdict(watch)).encode("utf-8") + b"\n")
            process.stdin.flush()
            if process.stdout.readline().strip() == READY:
                process.stdout.close()
                return process
        process.kill()
        process.communicate()
    return None


def release(process: subprocess.Popen) -> None:
    """The player files are restored: end the watching process. Never raises."""
    with suppress(OSError, subprocess.TimeoutExpired):
        process.stdin.write(RELEASED + b"\n")
        process.stdin.close()
        process.wait(10)


def main() -> int:
    """Entry point of the watching process."""
    from .game import is_game_running  # before it says it is ready: this can fail

    watch = Watch(**json.loads(sys.stdin.buffer.readline().decode("utf-8")))
    with suppress(OSError, ValueError):  # it only tells `restore` that this process exists
        record_watcher(Path(watch.backup_dir))

    def released() -> bool:
        sys.stdout.buffer.write(READY + b"\n")
        sys.stdout.buffer.flush()
        try:
            return sys.stdin.buffer.readline().strip() == RELEASED
        except OSError:  # the pipe broke
            return False

    try:
        outcome = run(watch, released, is_game_running)
    except Exception as exc:  # noqa: BLE001 - nobody sees this process: the log is its voice
        outcome = (
            f"player files not restored ({type(exc).__name__}: {exc}): follow the recovery "
            f"guide in docs/safety.md (backups in {watch.backup_dir})"
        )
    if outcome is not None:
        _append_log(Path(watch.output), outcome)
    return 0
