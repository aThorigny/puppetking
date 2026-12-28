"""One game session for an agent: one operation at a time, always closed properly.

Every action on the game runs in a single worker thread, as an :class:`Operation` that a
tool call can wait for, come back to, or cancel. A second thread gives the session's signs
of life and closes it when it is idle for too long, too old, or when the game has exited.

This module knows the game only through a :class:`Backend`, so it imports no Windows-only
module and can be tested with a fake game.
"""

from __future__ import annotations

import contextlib
import json
import queue
import shutil
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, NoReturn, Protocol

from .. import game_queue
from ..estimate import format_duration
from ..guardian import needs_restore, played_since
from . import keeper as keeper_mod
from .policy import Policy, PolicyError

TICK_SECONDS = 5.0
#: Free space to leave on the output drive before writing one more save.
MIN_FREE_BYTES = 2 * 1024**3
_LOG_VALUE_LIMIT = 600


class SessionError(RuntimeError):
    """Raised when an action is not possible in the current state of the session."""


class Backend(Protocol):
    """What a session needs from the machine. The real one is in ``driver.py``."""

    keeper_command: list[str] | None

    def user_dir(self) -> Path: ...

    def is_running(self) -> bool: ...

    def is_another_running(self, pid: int) -> bool: ...

    def wait_for_game(
        self,
        policy: Policy,
        *,
        what: str,
        on_news: Callable[[game_queue.Waiting], None],
        stop: Callable[[], bool],
    ) -> game_queue.Turn:
        """Wait for the turn of this program; raise as :func:`puppetking.game_queue.take`."""
        ...

    def launch(
        self,
        policy: Policy,
        control: Control,
        *,
        save: str,
        folder: Path,
        ai: bool,
        mods: tuple[str, ...],
    ) -> Any: ...


class Operation:
    """One action running in the worker thread."""

    def __init__(self, number: int, name: str, detail: str, action: Callable[[], Any]):
        self.id = f"op-{number}"
        self.name = name
        self.detail = detail
        self.state = "waiting"  # waiting, running, done, failed, cancelled
        self.result: Any = None
        self.error: BaseException | None = None
        self.started = time.monotonic()
        self.seconds: float | None = None
        self.cancel_requested = False
        self.forced = False
        self.finished = threading.Event()
        #: Why the game is not free, while a launch waits for its turn.
        self.in_the_way: game_queue.Waiting | None = None
        self._action = action

    @property
    def elapsed(self) -> float:
        return self.seconds if self.seconds is not None else time.monotonic() - self.started

    def execute(self) -> None:
        """Run the action and keep its outcome; the worker sets ``finished`` afterwards."""
        self.state = "running"
        try:
            if self.cancel_requested:
                raise SessionError("cancelled before it started")
            self.result = self._action()
            self.state = "done"
        except BaseException as exc:  # noqa: BLE001  kept for the tool call that asks for it
            self.error = exc
            self.state = "cancelled" if self.cancel_requested else "failed"
        self.seconds = time.monotonic() - self.started


class Control:
    """Lets the waiting loops of the game driver notice a cancellation."""

    def __init__(self, session: AgentSession):
        self._session = session
        self._held = 0

    def cancelled(self) -> bool:
        """Return True if the running operation should stop now."""
        op = self._session.current
        return op is not None and (op.forced or (op.cancel_requested and not self._held))

    @contextmanager
    def hold(self) -> Iterator[None]:
        """Delay a cancellation until the end of the block (not a forced close)."""
        self._held += 1
        try:
            yield
        finally:
            self._held -= 1

    def game_started(self, pid: int) -> None:
        keeper = self._session.keeper
        if keeper is not None:
            keeper.game_started(pid)


class AgentSession:
    """The single game session of the server, and the queue of its operations."""

    def __init__(self, policy: Policy, backend: Backend):
        self.policy = policy
        self.backend = backend
        self.control = Control(self)
        self.game: Any = None
        self.folder: Path | None = None
        self.keeper: keeper_mod.Keeper | None = None
        self.current: Operation | None = None
        self.last: Operation | None = None
        self.last_session: dict[str, Any] | None = None
        self.saves_written = 0
        self.on_close: list[Callable[[], None]] = []
        #: Applied to the texts of the session's own reports, which can hold full paths.
        self.clean: Callable[[str], str] = str
        self._opened = 0.0
        self._last_use = time.monotonic()
        self._close_reason = ""
        self._game_ended: float | None = None  # when it was first seen
        self._count = 0
        self._lock = threading.RLock()
        self._log_lock = threading.Lock()
        self._queue: queue.Queue[Operation | None] = queue.Queue()
        self._pending_close: Operation | None = None
        self._stopping = threading.Event()
        self._threads: list[threading.Thread] = []

    # --- life of the server --------------------------------------------------

    def start(self) -> None:
        """Start the worker and watch threads; first repair interrupted sessions, if any."""
        self.policy.output.mkdir(parents=True, exist_ok=True)
        if keeper_mod.has_leftovers(self.policy.output):
            self._enqueue(
                "recover", "restore the files of an interrupted session", self._recover
            )
        for name, target in (("game", self._work), ("watch", self._watch)):
            thread = threading.Thread(target=target, name=f"puppetking-{name}", daemon=True)
            thread.start()
            self._threads.append(thread)

    def shutdown(self, timeout: float = 180) -> None:
        """Close the game if there is one and stop the threads. Safe to call twice."""
        with self._lock:
            if self._stopping.is_set():
                return
            self._stopping.set()
            op = None
            if self.game is not None or self._launching():
                op = self._request_close("the server is stopping")
            elif self.current is not None:
                self.current.cancel_requested = True
            self._queue.put(None)
        if op is not None:
            op.finished.wait(timeout)
        # There is no keeper left after a clean close; otherwise it takes over.
        if self.keeper is not None:
            self.keeper.abandon()
            self.keeper = None

    # --- operations ----------------------------------------------------------

    def submit(self, name: str, detail: str, action: Callable[[], Any]) -> Operation:
        """Queue ``action``; refuse it if another operation is still running."""
        with self._lock:
            if self._stopping.is_set():
                raise SessionError("the server is stopping")
            busy = self._pending_close or self.current
            if busy is not None:
                raise SessionError(
                    f"{busy.id} ({busy.detail}) is still running: call check_operation to wait "
                    "for it, or cancel_operation to stop it"
                )
            return self._enqueue(name, detail, action)

    def _enqueue(self, name: str, detail: str, action: Callable[[], Any]) -> Operation:
        self._count += 1
        op = Operation(self._count, name, detail, action)
        if name == "close_game":
            self._pending_close = op
        else:
            self.current = op
        self._queue.put(op)
        return op

    def _work(self) -> None:
        while (op := self._queue.get()) is not None:
            with self._lock:
                self.current = op
            op.execute()
            with self._lock:
                self.last = op
                self.current = None
                if self._pending_close is op:
                    self._pending_close = None
                self._last_use = time.monotonic()
            # Last, so that whoever was waiting can submit the next operation at once.
            op.finished.set()

    def running(self) -> Operation | None:
        """Return the operation in progress, the closing one first."""
        with self._lock:
            return self._pending_close or self.current

    def cancel(self) -> Operation | None:
        """Ask the running operation to stop; closing the game cannot be cancelled."""
        with self._lock:
            op = self.current
            if op is not None and op.name != "close_game":
                op.cancel_requested = True
            return op

    def cancel_if_running(self, op: Operation) -> None:
        """Cancel ``op`` because the client gave up on the call that started it."""
        if op.name != "close_game" and not op.finished.is_set():
            op.cancel_requested = True

    # --- the game ------------------------------------------------------------

    def _launching(self) -> bool:
        return self.current is not None and self.current.name == "launch_game"

    def require_game(self) -> Any:
        """Return the running game, or explain how to start one."""
        if self.game is None:
            raise SessionError("no game is running: call launch_game first")
        return self.game

    def launch(self, save: str, ai: bool, mods: tuple[str, ...]) -> Operation:
        """Start a session from ``save``; raise :class:`PolicyError` if it is not allowed."""
        if not self.policy.allows_save(save):
            raise PolicyError(f"the save {save[:80]!r} is not allowed")
        with self._lock:
            if self.game is not None:
                raise SessionError("a game is already running: call close_game first")
            return self.submit(
                "launch_game", f"launch {save}", lambda: self._launch_in_turn(save, ai, mods)
            )

    def _recover(self) -> dict[str, Any]:
        found = keeper_mod.recover_all(self.policy.output, is_running=self.backend.is_running)
        return {item.folder.name: self.clean(f"{item.status}: {item.detail}") for item in found}

    def _refuse_leftovers(self) -> None:
        found = keeper_mod.recover_all(self.policy.output, is_running=self.backend.is_running)
        for item in found:
            if item.status == "restored":
                continue
            if item.status == "restoring":
                raise SessionError(f"{item.folder.name}: {item.detail}; try again in a moment")
            if item.status == "active":
                raise SessionError(
                    f"{item.folder.name}: {item.detail}; try again in "
                    f"{keeper_mod.ALIVE_SECONDS:.0f} seconds"
                )
            raise SessionError(
                f"the player's files of an interrupted session were not restored "
                f"({item.folder.name}: {item.detail}). A person must do it: see 'Recovery "
                "After a Crash or Interrupted Script' in docs/safety.md"
            )

    def _new_folder(self) -> Path:
        stamp = time.strftime("session-%Y%m%d-%H%M%S")
        for suffix in ("", *(f"-{n}" for n in range(2, 100))):
            folder = self.policy.output / f"{stamp}{suffix}"
            with contextlib.suppress(FileExistsError):
                folder.mkdir(parents=True)
                return folder
        raise SessionError("could not create a session folder")

    def _launch_in_turn(self, save: str, ai: bool, mods: tuple[str, ...]) -> dict[str, Any]:
        # Once launched, the game itself keeps the turn until it is closed.
        with self._wait_for_game(save):
            return self._launch(save, ai, mods)

    def _wait_for_game(self, save: str) -> game_queue.Turn:
        """Wait until no other program and no player uses the game."""
        op = self.current
        assert op is not None  # noqa: S101  type narrowing, runs inside an operation
        news: game_queue.Waiting | None = None

        def on_news(waiting: game_queue.Waiting) -> None:
            nonlocal news
            news = op.in_the_way = waiting

        try:
            return self.backend.wait_for_game(
                self.policy,
                what=f"an AI agent (save {save})",
                on_news=on_news,
                stop=lambda: self.control.cancelled() or self._is_agent_silent(),
            )
        except game_queue.Stopped:
            if self.control.cancelled():
                raise SessionError("no longer waiting for the game") from None
            raise SessionError(
                "stopped waiting for the game: no request for "
                f"{self.policy.idle_minutes:g} minutes. Call launch_game again if needed"
            ) from None
        except game_queue.GameInUse:
            # Without the names: the scripts and saves of others are not for the agent.
            reason = "The game is in use" if news is None else news.message(names=False)
            waited = self.policy.wait_minutes * 60
            after = f" after {format_duration(waited)}" if waited else ""
            raise SessionError(
                f"{reason} It was not free{after}, so nothing was launched or changed. Call "
                "launch_game again later, or ask the person"
            ) from None
        finally:
            op.in_the_way = None

    def _is_agent_silent(self) -> bool:
        return time.monotonic() - self._last_use > self.policy.idle_minutes * 60

    def _launch(self, save: str, ai: bool, mods: tuple[str, ...]) -> dict[str, Any]:
        self._refuse_leftovers()
        if self.backend.is_running():
            raise SessionError(
                "Crusader Kings III is already running, probably a game of the player: "
                "it is never touched. Ask them to close it"
            )
        folder = self._new_folder()
        keeper_mod.write_record(folder, self.backend.user_dir())
        self.folder = folder
        self.saves_written = 0
        self._close_reason = ""
        self._game_ended = None
        try:
            self.keeper = keeper_mod.Keeper(folder, self.backend.keeper_command)
            game = self.backend.launch(
                self.policy, self.control, save=save, folder=folder, ai=ai, mods=mods
            )
        except BaseException:
            self._end_keeper(folder)
            self.folder = None
            own = {keeper_mod.RECORD_NAME, keeper_mod.ORDERS_NAME}
            if {path.name for path in folder.iterdir()} <= own:
                shutil.rmtree(folder, ignore_errors=True)  # refused before anything happened
            raise
        with self._lock:
            self.game = game
            self._opened = time.monotonic()
        result = {"session": folder.name, "save": save, "date": game.date}
        if self.keeper is not None and self.keeper.tied:
            result["warning"] = (
                "if this client or the server stops before close_game, the player's files come "
                "back only at the next start of the server: tell the person"
            )
        return result

    def _end_keeper(self, folder: Path) -> None:
        """Dismiss the keeper if the files are restored; otherwise let it do the work."""
        keeper, self.keeper = self.keeper, None
        if keeper is None:
            return
        if needs_restore(folder / keeper_mod.BACKUP_NAME):
            keeper.abandon()
        else:
            keeper.done()

    def close(self, reason: str) -> Operation:
        """Close the game and restore the player's files, stopping any running operation."""
        with self._lock:
            if self._pending_close is not None:
                return self._pending_close
            if self.game is None and not self._launching():
                raise SessionError("no game is running")
            return self._request_close(reason)

    def _request_close(self, reason: str) -> Operation:
        if self._pending_close is not None:
            return self._pending_close
        if self.current is not None:
            self.current.cancel_requested = self.current.forced = True
        self._close_reason = reason
        return self._enqueue("close_game", "close the game", self._close)

    def _close(self) -> dict[str, Any]:
        game, folder = self.game, self.folder
        if game is None or folder is None:  # the launch was stopped and cleaned up after itself
            return {"closed": True, "reason": self._close_reason}
        for callback in self.on_close:
            callback()
        self._note_end()
        if self._game_ended is not None and played_since(
            self.backend.user_dir(), self._game_ended
        ):
            self._leave_to_the_person("a save or a settings file was changed after the game ended")
        try:
            report = game.close()  # raises, and keeps the backups, if the game does not exit
        except Exception as exc:
            self._note_end()
            if self._is_the_player_playing():
                self._leave_to_the_person("the player's own game was running", exc)
            raise  # the watch thread will try again
        if needs_restore(folder / keeper_mod.BACKUP_NAME):
            # Some files are back, some are not: up to now, the changes were made here.
            with self._lock, contextlib.suppress(OSError):
                self._game_ended = time.time()
                self._write_record(folder)
        summary = {
            "closed": True,
            "reason": self._close_reason,
            "session": folder.name,
            "files_restored": list(report.restored),
            "saves_collected": [path.name for path in report.moved],
            "anomalies": [self.clean(text) for text in report.anomalies],
        }
        keeper, self.keeper = self.keeper, None
        if keeper is not None:
            keeper.done()
        with self._lock:
            self.game = None
            self.folder = None
            self.last_session = summary
        return summary

    def _note_end(self) -> None:
        """Note when the game was first seen ended: the later changes can be the player's."""
        game = self.game
        if game is not None and self._game_ended is None and game.process.poll() is not None:
            self._game_ended = time.time()

    def _is_the_player_playing(self) -> bool:
        """Whether a CK3 runs that is not the one of the session, which has ended."""
        if self.game is None or self._game_ended is None:
            return False
        with contextlib.suppress(RuntimeError, OSError):  # Windows cannot tell: try again later
            return self.backend.is_another_running(self.game.process.pid)
        return False

    def _leave_to_the_person(self, reason: str, cause: Exception | None = None) -> NoReturn:
        """End the session without restoring: that would undo what the player did since."""
        folder = self.folder
        assert folder is not None  # noqa: S101  type narrowing, only called by _close
        message = (
            f"the player's files were not put back: {reason}. Nothing was changed. A person must "
            f"do it: the command is in pilot_log.txt, in the folder {folder.name}"
        )
        with self._lock:  # the watch thread writes the record too
            self._write_record(folder)
            keeper_mod.leave_to_the_person(folder, reason)
            self.game = None
            self.folder = None
            self.last_session = {
                "closed": True,
                "reason": self._close_reason,
                "session": folder.name,
                "files_restored": [],
                "saves_collected": [],
                "anomalies": [message],
            }
        keeper, self.keeper = self.keeper, None
        if keeper is not None:
            keeper.leave()
        game_queue.give_up_turn()  # game.close() did not reach its end
        raise SessionError(message) from cause

    def _write_record(self, folder: Path) -> None:
        keeper_mod.write_record(folder, self.backend.user_dir(), game_ended=self._game_ended)

    def check_new_save(self, name: str) -> str:
        """Check the name, the number of saves and the disk before writing a save."""
        self.policy.check_save_name(name)
        if self.saves_written >= self.policy.max_saves:
            raise PolicyError(
                f"this session has already written {self.policy.max_saves} saves, its limit"
            )
        if self.folder is None:
            raise SessionError("no game is running: call launch_game first")
        if (self.folder / f"{name}.ck3").exists():
            raise PolicyError(f"this session already has a save named {name!r}")
        if shutil.disk_usage(self.folder).free < MIN_FREE_BYTES:
            raise SessionError("less than 2 GB free on the output drive: no more saves")
        return name

    # --- watching ------------------------------------------------------------

    def touch(self) -> None:
        """Note that the agent is still there."""
        self._last_use = time.monotonic()

    def _watch(self) -> None:
        while not self._stopping.wait(TICK_SECONDS):
            with contextlib.suppress(Exception):
                self.tick()

    def tick(self) -> None:
        """Give a sign of life, and close a session that is too old, idle or crashed."""
        self._note_end()
        with self._lock:
            if self.folder is None:
                return
            with contextlib.suppress(OSError):
                self._write_record(self.folder)
            if self.game is None or self._pending_close is not None or self._stopping.is_set():
                return
            if time.monotonic() - self._opened > self.policy.max_session_minutes * 60:
                self._request_close(
                    f"time limit of {self.policy.max_session_minutes:g} minutes reached"
                )
            elif self.current is not None:
                return
            elif self.game.process.poll() is not None:
                self._request_close("the game exited by itself")
            elif self._is_agent_silent():
                self._request_close(f"no request for {self.policy.idle_minutes:g} minutes")

    def minutes_left(self) -> float | None:
        if self.game is None:
            return None
        used = (time.monotonic() - self._opened) / 60
        return round(max(0.0, self.policy.max_session_minutes - used), 1)

    def log_call(self, tool: str, arguments: dict[str, Any], outcome: str) -> None:
        """Append one line to ``agent_log.jsonl``, for the person to read afterwards."""
        entry = {
            "at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "session": self.folder.name if self.folder is not None else None,
            "tool": tool,
            "arguments": {k: str(v)[:_LOG_VALUE_LIMIT] for k, v in arguments.items()},
            "outcome": outcome[:_LOG_VALUE_LIMIT],
        }
        with (
            self._log_lock,
            contextlib.suppress(OSError),
            (self.policy.output / "agent_log.jsonl").open("a", encoding="utf-8") as log,
        ):
            log.write(json.dumps(entry, ensure_ascii=False) + "\n")
