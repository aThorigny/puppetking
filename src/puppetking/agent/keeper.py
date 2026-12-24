"""Restore the player's files even when the server is killed.

An MCP client may stop a server without warning, a few seconds after closing its input.
Closing CK3 and copying the saves back can take longer than that. So each game session has
a *keeper*: a small separate process that watches the server. When the server dies, however
it dies, the keeper ends the game that this session started and runs the guardian's restore.

Some clients put the server in a Windows job, which kills everything the server started and
does not let it leave. The keeper is then started by Windows itself, outside of the job
(:func:`~puppetking.windows_job.start_outside_jobs`). No pipe can reach such a process, so
the server gives its orders in a small file of the session folder.

If the keeper was killed too, the next launch repairs the session, but only when no player
file has changed since: a restore done after the player has played again would undo their
game. When in doubt nothing is touched and the person is told what to do. For the same reason,
a session that ends while the player is playing their own game is left to the person for good
(:func:`leave_to_the_person`): nothing is restored the moment they quit.
"""

from __future__ import annotations

import contextlib
import json
import logging
import math
import os
import secrets
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from ..guardian import (
    CHANGE_MARGIN,
    LOCK_WAIT,
    AlreadyRestored,
    Guardian,
    ProcessId,
    Report,
    RestoreBusy,
    latest_change,
    needs_restore,
    played_since,
    read_snapshot,
    record_watcher,
    recorded_process,
)
from ..leftovers import restore_command
from ..status import _append_log, _process_start
from ..system_tool import system_tool
from ..windows_job import CREATE_BREAKAWAY_FROM_JOB, in_job, start_outside_jobs

_logger = logging.getLogger(__name__)

RECORD_NAME = "agent_session.json"
BACKUP_NAME = "_guardian_backup"
#: A session whose record is younger than this may still be running.
ALIVE_SECONDS = 30.0
ORDERS_NAME = "agent_keeper.json"
READY_NAME = "agent_keeper_ready.json"
POLL_SECONDS = 0.2
#: How long Windows may still list the game of the session after its end, on a slow computer.
CLOSING_SECONDS = 30.0
_READY_SECONDS = 30.0
_PACKAGE_ROOT = str(Path(__file__).resolve().parents[2])
#: ``-P`` keeps the current folder out of the import path of the new process. The package
#: folder comes last in it: it can hold modules named like those of Python itself.
COMMAND = [
    sys.executable,
    "-P",
    "-c",
    "import sys; sys.path.append(sys.argv.pop(1)); "
    "from puppetking.agent.keeper import main; sys.exit(main())",
    _PACKAGE_ROOT,
]


@dataclass(frozen=True, slots=True)
class Leftover:
    """A session folder that still holds a guardian backup."""

    folder: Path
    # "restored", "active", "restoring", "changed", "left", "game_running", "failed"
    status: str
    detail: str = ""


def _write_json(path: Path, data: dict[str, object]) -> None:
    """Write ``path`` in one step, trying again while the other process is reading it."""
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    for tries_left in reversed(range(10)):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if not tries_left:
                raise
            time.sleep(0.05)


# --- session record ----------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Record:
    """What a session says about itself.

    ``alive`` is its last sign of life, ``game_ended`` the time when its game was first seen
    ended. ``left`` says why the files are left to the person, once they are.
    """

    alive: float
    user_dir: Path
    game_ended: float | None = None
    left: str | None = None

    @property
    def end(self) -> float:
        """The end of the run, as far as we know: well after it, a change is the player's."""
        return self.alive if self.game_ended is None else self.game_ended


def write_record(
    folder: Path, user_dir: Path, *, now: float | None = None, game_ended: float | None = None
) -> None:
    """Write the sign of life of a session, and when its game ended if it has."""
    _write_record(folder, Record(time.time() if now is None else now, user_dir, game_ended))


def _write_record(folder: Path, record: Record) -> None:
    _write_json(folder / RECORD_NAME, {**asdict(record), "user_dir": str(record.user_dir)})


def read_record(folder: Path) -> Record | None:
    """Return the record of a session, or None if it is unreadable."""
    try:
        data = json.loads((folder / RECORD_NAME).read_text(encoding="utf-8"))
        ended, left = data.get("game_ended"), data.get("left")
        record = Record(
            float(data["alive"]),
            Path(data["user_dir"]),
            None if ended is None else float(ended),
            None if left is None else str(left),
        )
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        OverflowError,
        RecursionError,
    ):
        return None
    if not (math.isfinite(record.alive) and math.isfinite(record.end)):
        return None
    if not record.user_dir.is_absolute() or "\0" in str(record.user_dir):
        return None
    return record


def leave_to_the_person(folder: Path, reason: str) -> None:
    """Never restore this session automatically: only the ``restore`` command will."""
    record = read_record(folder)
    if record is not None and record.left is None:
        _write_record(folder, replace(record, left=reason))
        _append_log(
            folder,
            f"player files not restored: {reason}. Nothing will be restored automatically. Close "
            "CK3, stop the program that uses the MCP server, then run: "
            f"{restore_command(folder / BACKUP_NAME, record.user_dir)}",
        )


# --- recovery ----------------------------------------------------------------


def _may_be_running(is_running: Callable[[], bool]) -> bool:
    """True also when Windows cannot tell: nothing is restored under a running game."""
    return _is_running(is_running) is not False


def _is_running(is_running: Callable[[], bool]) -> bool | None:
    """Return None when Windows cannot tell."""
    try:
        return is_running()
    except RuntimeError:
        return None


def restore_session(
    folder: Path, user_dir: Path, *, is_running: Callable[[], bool], wait: float = 0.0
) -> Report | None:
    """Run the guardian's restore for ``folder``; delete the backup if nothing is odd.

    ``wait`` is how long another process may keep the lock of the backup. Returns None, with
    nothing restored, if a game was started meanwhile.
    """
    guardian = Guardian.resume(user_dir, folder / BACKUP_NAME)
    with guardian.locked(wait):
        if _may_be_running(is_running):
            return None
        report = guardian.restore(folder)
        if not report.anomalies:
            guardian.discard()
    return report


def _is_being_restored(folder: Path) -> bool:
    """Whether the keeper of a server that is gone is still at work on this session."""
    try:
        snapshot = read_snapshot(folder / BACKUP_NAME)
    except (OSError, ValueError):
        return False
    watcher = recorded_process(snapshot, "watcher")
    server = recorded_process(snapshot, "session")
    if watcher is None or not watcher.is_alive():
        return False
    # The current server only asks this without a game: it gave this session up itself.
    return server is None or server.pid == os.getpid() or not server.is_alive()


def recover(
    folder: Path,
    *,
    is_running: Callable[[], bool],
    just_died: bool = False,
) -> Leftover | None:
    """Repair one interrupted session, or say why it was left alone.

    Returns None when ``folder`` holds no backup, or only one whose files were all put
    back. ``just_died`` is passed by the keeper, which acts the moment the server disappears:
    the player had no time to start a game.
    """
    if not needs_restore(folder / BACKUP_NAME):
        return None
    record = read_record(folder)
    if record is None:
        return Leftover(folder, "failed", "the session record is missing or unreadable")
    if record.left is not None:
        return Leftover(folder, "left", record.left)
    user_dir = record.user_dir
    if not just_died and _is_being_restored(folder):
        return Leftover(folder, "restoring", "the files are being restored")
    if not just_died and time.time() - record.alive < ALIVE_SECONDS:
        return Leftover(folder, "active", "another session is running or has just stopped")
    if _may_be_running(is_running):
        return Leftover(
            folder, "game_running", "Crusader Kings III is running, or Windows cannot tell"
        )
    # A server that dies long after its game leaves the player time to play.
    waited = not just_died or record.game_ended is not None
    if waited and played_since(user_dir, record.end):
        return Leftover(
            folder, "changed", "a save or a settings file was changed after the interruption"
        )
    try:
        wait = LOCK_WAIT if just_died else 0.0
        report = restore_session(folder, user_dir, is_running=is_running, wait=wait)
    except AlreadyRestored:
        return Leftover(folder, "restored", "the files were already restored")
    except RestoreBusy:
        return Leftover(folder, "restoring", "the files are being restored")
    except (OSError, ValueError, KeyError) as exc:
        return Leftover(folder, "failed", f"{type(exc).__name__}: {exc}")
    if report is None:
        return Leftover(
            folder, "game_running", "Crusader Kings III is running, or Windows cannot tell"
        )
    if report.unrestored:
        # The files put back so far changed the folder: the next try must not take that for
        # a change of the player.
        own = latest_change(user_dir) - CHANGE_MARGIN + 1
        with contextlib.suppress(OSError):
            _write_record(folder, replace(record, alive=max(record.end, own), game_ended=None))
        return Leftover(folder, "failed", "; ".join(report.anomalies))
    with contextlib.suppress(OSError):  # left when the keeper was killed
        (folder / ORDERS_NAME).unlink()
    detail = f"{len(report.restored)} file(s) restored"
    if report.anomalies:
        detail += f"; the backup is kept, something else had changed: {'; '.join(report.anomalies)}"
    return Leftover(folder, "restored", detail)


def has_leftovers(output: Path) -> bool:
    """Return True if a session under ``output`` still has player files to put back."""
    return any(
        needs_restore(snapshot.parent) for snapshot in output.glob(f"*/{BACKUP_NAME}/snapshot.json")
    )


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


@dataclass(frozen=True, slots=True)
class Orders:
    """What the server tells its keeper."""

    attempt: str  # a keeper started by an earlier attempt finds another one here, and leaves
    server: ProcessId
    game: ProcessId | None = None
    state: str = "watch"  # then "done" (files restored), "leave" (to the person) or "take over"
    tied: bool = False  # Windows may stop the keeper together with the client

    def write(self, folder: Path) -> None:
        def pair(process: ProcessId | None) -> list[object] | None:
            return None if process is None else [process.pid, process.start]

        data = {
            "attempt": self.attempt,
            "server": pair(self.server),
            "game": pair(self.game),
            "state": self.state,
            "tied": self.tied,
        }
        _write_json(folder / ORDERS_NAME, data)

    @classmethod
    def read(cls, folder: Path) -> Orders | None:
        """Return the orders, or None if they are missing or unreadable."""
        try:
            data = json.loads((folder / ORDERS_NAME).read_text(encoding="utf-8"))
            game = data["game"]
            return cls(
                data["attempt"],
                ProcessId.from_json(*data["server"]),
                None if game is None else ProcessId.from_json(*game),
                data["state"],
                data["tied"],
            )
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            return None


def _log(folder: Path, text: str) -> None:
    """Add a line to ``pilot_log.txt``, without creating the folder again."""
    with (
        contextlib.suppress(OSError),
        (folder / "pilot_log.txt").open("a", encoding="utf-8") as log,
    ):
        log.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] keeper: {text}\n")


def _start_watching(folder: Path, orders: Orders) -> None:
    with contextlib.suppress(OSError, ValueError):  # only `restore` and `recover` read this
        record_watcher(folder / BACKUP_NAME)
    text = f"watching the server (process {orders.server.pid}) from process {os.getpid()}"
    if orders.tied:
        text += (
            "; Windows may stop this process together with the client: the files would then "
            "come back at the next start of the server"
        )
    _log(folder, text)


def watch(
    folder: Path,
    attempt: str,
    *,
    is_running: Callable[[], bool],
    is_another_running: Callable[[int], bool],
    end_game: Callable[[int], None] = _end_game,
    wait: float = 60.0,
) -> Leftover | None:
    """Wait for the server to finish or die; in the second case, close the game and restore.

    ``is_another_running`` says whether a game other than the given process is running.
    """
    orders = Orders.read(folder)
    if orders is None or orders.attempt != attempt:
        return None
    me = ProcessId.current()
    with contextlib.suppress(OSError):
        _write_json(folder / READY_NAME, {"attempt": attempt, "pid": me.pid, "start": me.start})
    snapshot = folder / BACKUP_NAME / "snapshot.json"
    watching = False
    while True:
        latest = Orders.read(folder)
        if latest is not None:
            if latest.attempt != attempt:
                return None
            orders = latest
        elif not folder.is_dir():
            return None  # the launch was refused
        if not watching and snapshot.is_file():
            watching = True
            _start_watching(folder, orders)
        if orders.state != "watch" or not orders.server.is_alive():
            break
        time.sleep(POLL_SECONDS)
    result = None
    if orders.state not in ("done", "leave") and needs_restore(folder / BACKUP_NAME):
        result = _take_over(folder, orders, is_running, is_another_running, end_game, wait)
        _log(folder, f"server stopped, {result.status} ({result.detail})")
    elif watching and orders.state == "leave":
        _log(folder, "ended, the server left the files to the person")
    elif watching:
        who = "the server" if orders.state == "done" else "another process"
        _log(folder, f"ended, {who} restored the files")
    with contextlib.suppress(OSError):
        (folder / ORDERS_NAME).unlink()
    return result


def _take_over(
    folder: Path,
    orders: Orders,
    is_running: Callable[[], bool],
    is_another_running: Callable[[int], bool],
    end_game: Callable[[int], None],
    wait: float,
) -> Leftover:
    """Do what the server can no longer do: end its game, then restore the files."""
    game = orders.game
    # Without a start time, it had already exited when the server named it.
    if game is not None and game.start is not None and game.is_alive():
        end_game(game.pid)
    # A game that the server had no time to name may be ending with it, in the same job.
    ended = game is not None and not game.is_alive()
    started = time.monotonic()
    while (running := _is_running(is_running)) is not False:
        # Not when Windows cannot tell: that may not last.
        closing = ended and running
        if closing and _is_running(lambda: is_another_running(game.pid)):
            # Give up at once: a game started and closed during this wait would go unnoticed.
            reason = "another Crusader Kings III is running"
            with contextlib.suppress(OSError):
                leave_to_the_person(folder, reason)
            return Leftover(folder, "game_running", reason)
        if time.monotonic() - started >= (min(wait, CLOSING_SECONDS) if closing else wait):
            break
        time.sleep(0.5)
    time.sleep(min(2.0, wait))  # as Game.close: let Windows release the files
    result = recover(folder, is_running=is_running, just_died=True)
    if result is not None and (
        result.status == "changed"
        or (result.status == "game_running" and ended and _is_running(is_running))
    ):
        with contextlib.suppress(OSError):
            leave_to_the_person(folder, result.detail)
    return result or Leftover(folder, "restored", "the files were already restored")


class Keeper:
    """The keeper process, seen from the server.

    ``tied`` is true when Windows may stop the keeper together with the client.
    """

    def __init__(self, folder: Path, command: list[str] | None = None):
        self._folder = folder
        self._command = list(command or COMMAND)
        self._process: ProcessId | None = None
        self._orders = Orders("", ProcessId.current())
        tries = []
        for number, start in enumerate(_ways_to_start(), start=1):
            began = time.monotonic()
            self._orders = replace(self._orders, attempt=secrets.token_hex(8))
            self._orders.write(folder)
            tied = start(self._command, [str(folder), self._orders.attempt])
            answered = time.monotonic()
            ready = tied is not None and self._is_ready()
            tries.append(
                f"way {number}: tied={tied} in {answered - began:.1f} s, "
                f"ready={ready} in {time.monotonic() - answered:.1f} s"
            )
            if ready:
                if tied:  # goes to the error output of the server, which clients keep
                    _logger.warning("the keeper may end with the client (%s)", "; ".join(tries))
                self._orders = replace(self._orders, tied=tied)
                self._orders.write(folder)
                return
        with contextlib.suppress(OSError):
            (folder / ORDERS_NAME).unlink()
        reasons = "; ".join(tries)
        raise OSError(
            f"the process that protects the player's files could not be started ({reasons})"
        )

    @property
    def tied(self) -> bool:
        return self._orders.tied

    def _is_ready(self) -> bool:
        path = self._folder / READY_NAME
        deadline = time.monotonic() + _READY_SECONDS
        while time.monotonic() < deadline:
            with contextlib.suppress(OSError, ValueError, KeyError, TypeError):
                data = json.loads(path.read_text(encoding="utf-8"))
                if data["attempt"] == self._orders.attempt:
                    self._process = ProcessId(data["pid"], data["start"])
                    path.unlink()
                    return True
            time.sleep(0.05)
        return False

    def _tell(self, **changes: object) -> None:
        self._orders = replace(self._orders, **changes)
        with contextlib.suppress(OSError):
            self._orders.write(self._folder)

    def game_started(self, pid: int) -> None:
        self._tell(game=ProcessId(pid, _process_start(pid)))

    def done(self) -> None:
        """Tell the keeper that the files are restored, and give it a moment to exit."""
        self._end("done")

    def leave(self) -> None:
        """Tell the keeper that the person will restore the files, and let it exit."""
        self._end("leave")

    def _end(self, state: str) -> None:
        self._tell(state=state)
        deadline = time.monotonic() + 5
        while self._process.is_alive() and time.monotonic() < deadline:
            time.sleep(0.05)

    def abandon(self) -> None:
        """Let the keeper end the game and restore the files, although the server lives."""
        self._tell(state="take over")


def _popen(command: list[str], **kwargs: object) -> subprocess.Popen:
    return subprocess.Popen(  # noqa: S603  argument list built by Puppet King
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        cwd=_PACKAGE_ROOT,  # not the session folder: Windows would lock it
        **kwargs,
    )


def _ways_to_start() -> list[Callable[[list[str], list[str]], bool | None]]:
    """Return functions that start the keeper, given its command and arguments; best first.

    Each returns whether the keeper may be tied to the client's job, or None if it did not
    start, or not where it was wanted.
    """
    if sys.platform != "win32":
        return [lambda command, args: _launch(command, args, start_new_session=True)]
    flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP

    def leave_the_job(command: list[str], args: list[str]) -> bool | None:
        # It can also start and stay in an outer job: that one is not wanted.
        flag = flags | CREATE_BREAKAWAY_FROM_JOB
        return False if _launch(command, args, creationflags=flag) is False else None

    def through_windows(command: list[str], args: list[str]) -> bool | None:
        started = start_outside_jobs([*command, *args])
        return None if started is None else not started.outside

    return [
        leave_the_job,
        through_windows,
        lambda command, args: _launch(command, args, creationflags=flags),
    ]


def _launch(command: list[str], args: list[str], **kwargs: object) -> bool | None:
    """Start a first process, which starts the real keeper and exits.

    So a client that kills the server's process tree does not find the keeper in it.
    """
    try:
        process = _popen([*command, "--detach", *args], **kwargs)
    except OSError:
        return None
    tied = in_job(process.pid)
    try:
        code = process.wait(_READY_SECONDS)
    except subprocess.TimeoutExpired:
        process.kill()
        code = 1
    return tied if code == 0 else None


def main(
    argv: list[str] | None = None,
    *,
    command: list[str] | None = None,
    is_running: Callable[[], bool] | None = None,
    is_another_running: Callable[[int], bool] | None = None,
    end_game: Callable[[int], None] = _end_game,
) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) == 3 and args[0] == "--detach":
        kwargs: dict[str, object] = {"start_new_session": True}
        if sys.platform == "win32":
            kwargs = {
                "creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
            }
        _popen([*(command or COMMAND), *args[1:]], **kwargs)
        return 0
    if len(args) != 2:
        return 2
    if is_running is None:
        from ..game import game_may_be_running as is_running
    if is_another_running is None:
        from ..game import is_another_game_running as is_another_running
    watch(
        Path(args[0]),
        args[1],
        is_running=is_running,
        is_another_running=is_another_running,
        end_game=end_game,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
