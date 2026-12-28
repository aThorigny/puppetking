"""Share the game between the programs of one computer: one at a time, in order.

Every program that wants the game writes a line in ``%LOCALAPPDATA%\\puppetking\\queue.json``
and waits for its turn. Nothing runs in the background: each waiting program looks at the file
every few seconds, and a line counts only while its process is alive, so a program that was
killed never blocks the next ones. A lock held by the system protects each change to the file.

A turn lasts from just before the launch until the player files are restored. Inside one
process, a turn that is already held is shared: a command can hold it around its launch.

The player always comes first. A game that Puppet King did not start is never closed, the
queue waits until some time after it was closed, and a reservation goes before every program.

This module knows nothing about Windows: the caller says how to look for a running game.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Self

from .estimate import format_duration
from .guardian import ProcessId
from .restore_lock import LockBusy, file_lock
from .status import _process_start
from .timing import default_path

SCHEMA = 1
FILE_NAME = "queue.json"
LOCK_NAME = "queue.lock"
#: Seconds a launch waits for its turn when nothing else is asked.
DEFAULT_WAIT = 3600.0
DEFAULT_RESERVATION = 2 * 3600.0
LONGEST_RESERVATION = 24 * 3600.0
POLL_SECONDS = 2.0
#: While the player has the game open: each look asks Windows for its programs.
OPEN_POLL_SECONDS = 5.0
#: The same news is told again after this time.
REMIND_SECONDS = 300.0
#: After a game opened by the player was closed: time for them to start it again.
CALM_SECONDS = 120.0
#: Exit code of the commands that gave up waiting: nothing was launched, nothing failed.
EXIT_BUSY = 3
WAIT_HELP = (
    "how long to wait while another program or you use the game, 0 to give up at once "
    f"(default: {DEFAULT_WAIT / 60:.0f})"
)
#: Windows may list a game for some time after its end.
CLOSING_SECONDS = 60.0
#: A waiting program that gave no sign for this long is passed by the next one. Selecting text
#: in a Windows terminal is enough to stop a program.
SILENT_SECONDS = 60.0
_SIGN_SECONDS = 15.0
_LOCK_WAIT = 10.0
_WHAT_LIMIT = 120

WAITING, PLAYING, RESERVED = "waiting", "playing", "reserved"
_STATES = (WAITING, PLAYING, RESERVED)

_now = time.time
_clock = time.monotonic
_sleep = time.sleep


def wait_argument(text: str) -> float:
    """Type of the command-line options: minutes, returned in seconds."""
    try:
        minutes = float(text)
    except ValueError:
        minutes = math.nan
    if not 0 <= minutes < math.inf:
        raise argparse.ArgumentTypeError(f"expected minutes, 0 or more, got {text!r}")
    return minutes * 60


class GameInUse(Exception):
    """The game was not free in time. ``queue`` is what :meth:`Waiting.to_dict` gave."""

    def __init__(self, message: str, queue: dict[str, Any]):
        super().__init__(message)
        self.queue = queue


class Stopped(Exception):
    """The caller asked to stop waiting."""


@dataclass(frozen=True)
class Entry:
    """A line of the queue. Times are seconds since 1970."""

    id: int
    state: str
    what: str
    since: float
    process: ProcessId | None = None
    seen: float = 0.0  # last sign of life of a waiting program
    started: float | None = None  # when its turn began
    game: ProcessId | None = None
    expected: float | None = None  # seconds its turn should last
    at_least: bool = False  # ``expected`` is only a minimum
    until: float | None = None  # end of a reservation

    def is_alive(self, now: float) -> bool:
        """Whether the line still counts. A game outlives the program that started it."""
        if self.state == RESERVED:
            # The second limit is for a clock that was set back.
            return self.until is not None and now < self.until <= now + LONGEST_RESERVATION + 60
        if self.process is not None and self.process.is_alive():
            return True
        return self.is_game_open()

    def is_game_open(self) -> bool:
        return self.game is not None and self.game.is_alive()

    def is_silent(self, now: float) -> bool:
        """Whether a waiting program gave no sign lately. The clock can also be set back."""
        return abs(now - self.seen) > SILENT_SECONDS

    def seconds_left(self, now: float) -> float | None:
        """Usual time left, or ``None`` when it is not known."""
        if self.state == RESERVED:
            return None if self.until is None else max(0.0, self.until - now)
        if self.expected is None:
            return None
        return max(0.0, self.expected - (now - self.started if self.started is not None else 0.0))

    def to_json(self) -> dict[str, Any]:
        data = {name: getattr(self, name) for name in self.__dataclass_fields__}
        for name in ("process", "game"):
            who = data[name]
            data[name] = None if who is None else [who.pid, who.start]
        return data

    @classmethod
    def from_json(cls, data: Any) -> Entry:
        """Read a line; raise ``ValueError``, ``TypeError`` or ``KeyError`` if it is not one."""
        times = {}
        for name in ("since", "seen", "started", "expected", "until"):
            value = data[name]
            times[name] = None if value is None else float(value)
        processes = {
            name: None if data[name] is None else ProcessId.from_json(*data[name])
            for name in ("process", "game")
        }
        if data["state"] not in _STATES or type(data["id"]) is not int:
            raise ValueError("not a line of the queue")
        return cls(
            id=data["id"],
            state=data["state"],
            what=str(data["what"])[:_WHAT_LIMIT],
            at_least=bool(data["at_least"]),
            **processes,
            **times,
        )


@dataclass(frozen=True)
class Queue:
    """The queue at one moment, without the lines that no longer count."""

    entries: tuple[Entry, ...] = ()
    #: Last game closed at the end of a turn, and when: Windows may still list it.
    closed: tuple[int, float] | None = None
    #: A game is open and no line is about it. ``None`` when nobody looked.
    other_game: bool | None = None

    @property
    def playing(self) -> Entry | None:
        return next((entry for entry in self.entries if entry.state == PLAYING), None)

    @property
    def reserved(self) -> Entry | None:
        return next((entry for entry in self.entries if entry.state == RESERVED), None)

    @property
    def waiting(self) -> tuple[Entry, ...]:
        return tuple(entry for entry in self.entries if entry.state == WAITING)

    def ahead_of(self, entry_id: int | None, now: float) -> list[Entry]:
        """The lines to wait for, in order; every line when ``entry_id`` is not in the queue."""
        ahead = [entry for entry in self.entries if entry.state == PLAYING]
        for entry in self.entries:
            if entry.id == entry_id:
                break
            if entry.state == PLAYING:
                continue
            if entry.state == RESERVED or not entry.is_silent(now):
                ahead.append(entry)
        return ahead

    def to_dict(self, entry_id: int | None = None, *, names: bool = True) -> dict[str, Any]:
        """Return the queue for a program or an AI agent.

        ``entry_id`` is the line of the one who asks. With ``names=False``, scripts and saves
        are left out.
        """
        now = _now()

        def line(entry: Entry) -> dict[str, Any]:
            left = entry.seconds_left(now)
            data: dict[str, Any] = {"id": entry.id}
            if names:
                data["what"] = entry.what
            if entry.state != RESERVED:
                start = entry.started if entry.started is not None else entry.since
                data["seconds"] = round(max(0.0, now - start))
            data["seconds_left"] = None if left is None else round(left)
            if entry.state == PLAYING:
                data["left_by_a_stopped_program"] = _is_abandoned(entry)
            return data

        ahead = self.ahead_of(entry_id, now)
        playing, reserved = self.playing, self.reserved
        seconds, exact = time_to_wait(ahead, now)
        return {
            "free": not ahead and not self.other_game,
            "opened_by_the_player": bool(self.other_game),
            "playing": None if playing is None else line(playing),
            "reserved_by_the_player": None if reserved is None else line(reserved),
            "waiting": [line(entry) for entry in self.waiting],
            "ahead_of_you": len(ahead) + bool(self.other_game),
            "seconds_to_wait": round(seconds) if exact and not self.other_game else None,
        }


def _is_abandoned(entry: Entry) -> bool:
    return entry.process is None or not entry.process.is_alive()


def time_to_wait(entries: list[Entry], now: float) -> tuple[float, bool]:
    """Return the usual time before ``entries`` are done, and whether it is all known."""
    total, exact = 0.0, True
    for entry in entries:
        left = entry.seconds_left(now)
        if left is None or entry.at_least:
            exact = False
        total += left or 0.0
    return total, exact


# --- the file --------------------------------------------------------------------------
def path() -> Path:
    """Return the file of the queue, next to the timing journal."""
    return default_path().parent / FILE_NAME


def _load() -> tuple[list[Entry], tuple[int, float] | None]:
    """Read the file. A damaged one counts as empty: the running game is looked for too.

    Raises ``OSError`` if it cannot be read, or if a later version, which may still run, wrote
    it in another way: replacing it would drop the lines of the others.
    """
    for tries_left in reversed(range(5)):
        try:
            text = path().read_text(encoding="utf-8")
            break
        except FileNotFoundError:
            return [], None
        except PermissionError:  # Windows: it is being replaced
            if not tries_left:
                raise
            time.sleep(0.05)
    try:
        data = json.loads(text)
        if type(data["v"]) is int and data["v"] > SCHEMA:
            raise OSError(f"{path()} was written by a later version of Puppet King")
        if data["v"] != SCHEMA:
            return [], None
        entries = [Entry.from_json(item) for item in data["entries"]]
        closed = data["closed"]
        return entries, None if closed is None else (int(closed[0]), float(closed[1]))
    except (ValueError, TypeError, KeyError, IndexError, RecursionError, OverflowError):
        return [], None


def _store(entries: list[Entry], closed: tuple[int, float] | None) -> None:
    data = {"v": SCHEMA, "closed": closed, "entries": [entry.to_json() for entry in entries]}
    target = path()
    temporary = target.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, indent=1), encoding="utf-8")
    for tries_left in reversed(range(20)):
        try:
            os.replace(temporary, target)
            return
        except PermissionError:  # Windows: another program is reading it
            if not tries_left:
                raise
            time.sleep(0.05)


class _Change:
    """The lines, to be changed while the lock is held."""

    def __init__(self) -> None:
        entries, closed = _load()
        now = _now()
        self.me = ProcessId.current()
        self.entries = [
            entry
            for entry in entries
            if entry.is_alive(now) and not (entry.id in _stale and entry.process == self.me)
        ]
        self.closed = closed
        for entry in entries:
            if entry not in self.entries:
                self._note_closed(entry)
        self.before = (entries, closed)

    def _note_closed(self, entry: Entry) -> None:
        if entry.game is not None:
            self.closed = (entry.game.pid, _now())

    def get(self, entry_id: int) -> Entry | None:
        return next((entry for entry in self.entries if entry.id == entry_id), None)

    def mine(self, entry_id: int | None) -> Entry | None:
        """Return a line of this process. Numbers start again if the file was deleted."""
        entry = None if entry_id is None else self.get(entry_id)
        return entry if entry is not None and entry.process == self.me else None

    def put(self, entry: Entry) -> None:
        """Replace the line with the same number."""
        self.entries = [entry if old.id == entry.id else old for old in self.entries]

    def remove(self, entry: Entry) -> None:
        self._note_closed(entry)
        self.entries.remove(entry)

    def new_id(self) -> int:
        return max((entry.id for entry in self.entries), default=0) + 1

    def queue(self) -> Queue:
        return Queue(tuple(self.entries), self.closed)


@contextmanager
def _changing() -> Iterator[_Change]:
    """Change the queue: nobody else can meanwhile. Raises ``OSError`` or ``LockBusy``."""
    folder = path().parent
    folder.mkdir(parents=True, exist_ok=True)
    with file_lock(folder / LOCK_NAME, {"pid": os.getpid()}, _LOCK_WAIT):
        change = _Change()
        yield change
        if (change.entries, change.closed) != change.before:
            _store(change.entries, change.closed)
        _stale.clear()


def read(
    is_game_running: Callable[[], bool] | None = None,
    is_another_running: Callable[[int], bool] | None = None,
) -> Queue:
    """Return the queue now, without changing it. Raises ``OSError`` if it cannot be read.

    With the two functions, it also tells whether a game is open outside of the queue.
    """
    change = _Change()
    queue = change.queue()
    if is_game_running is None or is_another_running is None:
        return queue
    other = queue.playing is None and is_game_running()
    if other and is_closing(queue.closed, is_another_running):
        other = False
    return replace(queue, other_game=other)


def is_closing(
    closed: tuple[int, float] | None, is_another_running: Callable[[int], bool]
) -> bool:
    """Whether the game that runs is only the last one of the queue, still listed by Windows."""
    if closed is None or not 0 <= _now() - closed[1] < CLOSING_SECONDS:
        return False
    try:
        return not is_another_running(closed[0])
    except (RuntimeError, OSError):
        return False


# --- the turn of this process --------------------------------------------------------------
@dataclass
class _Held:
    """The turn that this process has. ``entry_id`` is ``None`` if no file could be written."""

    entry_id: int | None
    users: int = 1


_held: _Held | None = None
_held_lock = threading.RLock()
_waited = 0.0
#: Lines of this process that could not be removed: the next change does it.
_stale: set[int] = set()


def waited() -> float:
    """Return the seconds this process has spent waiting for its turns since its start.

    Subtract two values to leave that time out of a duration.
    """
    return _waited


class Turn:
    """The right to use the game, until :meth:`release` or the end of the ``with`` block."""

    def __init__(self, held: _Held):
        self._held: _Held | None = held

    def release(self) -> None:
        """Let the next program have the game. Never raises, and can be called twice."""
        global _held
        with _held_lock:
            held, self._held = self._held, None
            if held is None or held is not _held:
                return
            held.users -= 1
            if held.users > 0:
                return
            _held = None
        _remove(held.entry_id)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.release()


def give_up_turn() -> None:
    """End the turn of this process at once, whoever holds it. Never raises."""
    global _held
    with _held_lock:
        held, _held = _held, None
    if held is not None:
        _remove(held.entry_id)


def _remove(entry_id: int | None) -> None:
    if entry_id is None:
        return
    for tries_left in reversed(range(3)):
        try:
            with _changing() as change:
                entry = change.mine(entry_id)
                if entry is not None:
                    change.remove(entry)
            return
        except (OSError, LockBusy):
            if tries_left:
                time.sleep(0.2)
    _stale.add(entry_id)  # at the latest, it is dropped with this process


def _update(**fields: Any) -> None:
    """Change the line of the turn of this process, if it has one. Never raises."""
    with _held_lock:
        held = _held
    if held is None or held.entry_id is None:
        return
    with suppress(OSError, LockBusy), _changing() as change:
        entry = change.mine(held.entry_id)
        if entry is not None:
            change.put(replace(entry, **fields))


def game_started(pid: int) -> None:
    """Name the game of the turn: the next one waits for its end, even without this process."""
    start = _process_start(pid)
    if start is not None:  # otherwise it has already ended, and its number can be used again
        _update(game=ProcessId(pid, start))


def program_name() -> str:
    """Return a short name for the program that runs, such as ``puppetking run``."""
    name = Path(sys.argv[0] if sys.argv else "").name
    if name == "__main__.py":
        folder = Path(sys.argv[0]).parent.name
        # Only a command of Puppet King: another argument can be a private path.
        return " ".join([folder, *(sys.argv[1:2] if folder == "puppetking" else [])])
    return name.removesuffix(".exe") if name not in ("", "-c") else "a Python program"


# --- waiting -------------------------------------------------------------------------------
def _clock_time(moment: float) -> str:
    then, today = time.localtime(moment), time.localtime(_now())
    return time.strftime("%H:%M" if then[:3] == today[:3] else "%H:%M on %Y-%m-%d", then)


def _left(entry: Entry, now: float) -> str:
    left = entry.seconds_left(now)
    if left is None:
        return "time left not known"
    if entry.at_least:
        return f"at least {format_duration(left)} left" if left else "time left not known"
    return f"about {format_duration(left)} left" if left else "longer than usual"


def describe(entry: Entry, *, names: bool = True) -> str:
    """Say who has the game, or will have it."""
    now = _now()
    what = entry.what if names else "another program"
    if entry.state == RESERVED:
        return f"reserved for the player until {_clock_time(entry.until or now)}"
    if entry.state == WAITING:
        return f"kept for {what}, which was there first"
    if _is_abandoned(entry):
        return (
            f"open since {_clock_time(entry.started or entry.since)}, started by {what}, which was "
            "stopped. Quit the game to let the next program go on"
        )
    since = format_duration(now - (entry.started or entry.since))
    return f"in use by {what} for {since}, {_left(entry, now)}"


OPENED_BY_PLAYER = (
    "already running, and not started from this queue: probably by the player. It is never "
    "closed, and nothing starts until a little after it is"
)


@dataclass(frozen=True)
class Waiting:
    """What a waiting program knows, for the person or the agent who asks for news.

    ``kind`` changes when the reason does: the text can hold times that change all the time.
    """

    kind: tuple[object, ...]
    reason: str
    queue: Queue
    entry_id: int | None
    ahead: tuple[Entry, ...] = ()  # the lines to wait for, when that is the reason
    seconds: float | None = None  # time left when no line is ahead, if it is known

    def to_dict(self, *, names: bool = True) -> dict[str, Any]:
        data = self.queue.to_dict(self.entry_id, names=names)
        if not self.ahead:  # the queue does not know about this reason
            data["free"] = False
            data["seconds_to_wait"] = None if self.seconds is None else round(self.seconds)
        return data

    def message(self, *, names: bool = True) -> str:
        """Return the news in one or two sentences."""
        now = _now()
        ahead = list(self.ahead)
        reason = describe(ahead[0], names=names) if ahead else self.reason
        text = f"Crusader Kings III is {reason}."
        if len(ahead) > 1:
            seconds, exact = time_to_wait(ahead, now)
            text += f" {len(ahead)} to go before you"
            text += f", about {format_duration(seconds)}." if exact else "."
        return text


class _Wait:
    """One program that waits for its turn."""

    def __init__(
        self,
        entry_id: int | None,
        is_game_running: Callable[[], bool],
        is_another_running: Callable[[int], bool],
        not_ready: Callable[[], str | None],
    ):
        self.entry_id = entry_id
        self._is_game_running = is_game_running
        self._is_another_running = is_another_running
        self._not_ready = not_ready
        self._asked = False
        self._seen_open = False
        self._free_since: float | None = None
        self._last: Waiting | None = None

    def _is_open(self) -> bool:
        """Whether a game runs. Once waiting, no answer from Windows is taken for a yes."""
        try:
            return self._is_game_running()
        except (RuntimeError, OSError):
            if not self._asked:
                raise
            return True
        finally:
            self._asked = True

    def _look(self, queue: Queue) -> Waiting | None:
        """Look for a running game, once no line is ahead."""
        if self._is_open():
            self._free_since = None
            if is_closing(queue.closed, self._is_another_running):
                return self._news(queue, "closing", "closing")
            self._seen_open = True
            return self._news(replace(queue, other_game=True), "open", OPENED_BY_PLAYER)
        if self._seen_open:
            if self._free_since is None:
                self._free_since = _clock()
            left = CALM_SECONDS - (_clock() - self._free_since)
            if left > 0:
                return self._news(
                    queue, "calm", f"closed: waiting {format_duration(CALM_SECONDS)} in case you "
                    "start it again", left
                )
        reason = self._not_ready()
        return None if reason is None else self._news(queue, "files", reason)

    def _news(
        self, queue: Queue, kind: str, reason: str, seconds: float | None = None
    ) -> Waiting:
        return Waiting((kind,), reason, queue, self.entry_id, seconds=seconds)

    def _blocked(self, queue: Queue) -> Waiting | None:
        ahead = queue.ahead_of(self.entry_id, _now())
        if not ahead:
            return None
        first = ahead[0]
        # Once a program goes first again, the calm after the player's game is over.
        self._seen_open = False
        kind = (first.id, first.state, _is_abandoned(first), first.until, len(ahead))
        reason = describe(first, names=False)
        return Waiting(kind, reason, queue, self.entry_id, tuple(ahead))

    def step(self) -> Waiting | None:
        """Take the turn and return ``None``, or say what is in the way."""
        self._last = self._step()
        return self._last

    def _step(self) -> Waiting | None:
        now = _now()
        with _file_errors(), _changing() as change:
            mine = change.mine(self.entry_id)
            if mine is None:  # the file was deleted or damaged: back to the end
                raise _Lost
            if abs(now - mine.seen) > _SIGN_SECONDS:
                change.put(replace(mine, seen=now))
            queue = change.queue()
        if mine.is_silent(now) and self._last is not None:
            # The computer was asleep, or its clock was set: the others look silent too. Let
            # them give a sign before passing them.
            return self._last
        # Without the lock, and only by the first one: asking Windows takes time.
        news = self._blocked(queue) or self._look(queue)
        if news is not None:
            return news
        with _file_errors(), _changing() as change:
            mine = change.mine(self.entry_id)
            if mine is None:
                raise _Lost
            news = self._blocked(change.queue())
            if news is None:
                change.put(replace(mine, state=PLAYING, started=_now(), seen=_now()))
        return news

    def look_alone(self) -> Waiting | None:
        """As :meth:`step`, without a line: the file of the queue cannot be written."""
        try:
            queue = read()
        except OSError:
            queue = Queue()
        # Without a place, there is no order: only the turn and the reservation count.
        kept = tuple(entry for entry in queue.entries if entry.state != WAITING)
        queue = replace(queue, entries=kept)
        return self._blocked(queue) or self._look(queue)


class _FileBusy(Exception):
    """The file of the queue could not be changed this time."""


@contextmanager
def _file_errors() -> Iterator[None]:
    try:
        yield
    except (OSError, LockBusy) as exc:
        raise _FileBusy from exc


class _Lost(Exception):
    """The line of this program is no longer in the queue."""


def _join(what: str, expected: float | None, at_least: bool) -> int | None:
    """Add a line at the end, and return its number; ``None`` if the file cannot be used.

    Raises :class:`_FileBusy` when another program holds the file: it can be used later.
    """
    for tries_left in reversed(range(3)):
        try:
            return _add(what, expected, at_least)
        except LockBusy as exc:
            raise _FileBusy from exc
        except OSError:  # Windows also refuses for a moment, while the lock is being deleted
            if tries_left:
                time.sleep(0.2)
    return None


def _add(what: str, expected: float | None, at_least: bool) -> int:
    now = _now()
    with _changing() as change:
        entry = Entry(
            id=change.new_id(),
            state=WAITING,
            what=what[:_WHAT_LIMIT],
            since=now,
            process=ProcessId.current(),
            seen=now,
            expected=expected,
            at_least=at_least,
        )
        change.entries.append(entry)
    return entry.id


def print_news(line: str) -> None:
    """Print a line on the error output, never crashing."""
    with suppress(Exception):
        stream = sys.stderr
        encoding = getattr(stream, "encoding", None) or "utf-8"
        stream.write(line.encode(encoding, errors="replace").decode(encoding) + "\n")
        stream.flush()


def take(
    what: str,
    *,
    is_game_running: Callable[[], bool],
    is_another_running: Callable[[int], bool],
    wait: float = DEFAULT_WAIT,
    not_ready: Callable[[], str | None] = lambda: None,
    before_waiting: Callable[[], None] = lambda: None,
    say: Callable[[str], None] | None = None,
    on_news: Callable[[Waiting], None] = lambda news: None,
    stop: Callable[[], bool] = lambda: False,
    expected: float | None = None,
    at_least: bool = False,
) -> Turn:
    """Wait for the game and return the turn of this program.

    Raises :class:`GameInUse` when it is not free after ``wait`` seconds, at once with ``0``,
    and :class:`Stopped` once ``stop`` returns true. In both cases, and after Ctrl+C, the
    program has left the queue.

    ``not_ready`` tells what else to wait for once the game is closed. ``before_waiting`` is
    called once if there is something to wait for: it can raise to refuse now what would be
    refused later. ``say`` receives each change as text (default: the error output) and
    ``on_news`` each look at the queue. ``expected`` is the usual length of the turn.
    """
    global _held, _waited
    if not wait >= 0:  # also refuses nan
        raise ValueError(f"wait must be 0 or more seconds, got {wait!r}")
    with _held_lock:
        if _held is not None:
            _held.users += 1
            return Turn(_held)
    say = print_news if say is None else say
    watch = _Wait(None, is_game_running, is_another_running, not_ready)
    started = looked = _clock()
    spent = 0.0
    told: tuple[object, ...] | None = None
    told_at = 0.0
    news: Waiting | None = None
    try:
        while True:
            try:
                if watch.entry_id is None:
                    watch.entry_id = _join(what, expected, at_least)
                # Without a line, a running game is still looked for, as for any launch.
                news = watch.look_alone() if watch.entry_id is None else watch.step()
                if news is None:
                    break
            except _Lost:
                watch.entry_id = None
                reason = "not known to be free: the file of the queue was deleted or damaged"
                news = Waiting(("lost",), reason, Queue(), None)
            except _FileBusy:
                # Somebody holds the file for a moment. The game itself was free, or unknown.
                if news is None:
                    reason = "not known to be free: the file of the queue is in use"
                    news = Waiting(("file",), reason, Queue(), None)
            on_news(news)
            # Without the time during which the computer was asleep.
            spent += min(_clock() - looked, SILENT_SECONDS)
            looked = _clock()
            left = wait - spent
            if left <= 0:
                raise GameInUse(news.message(), news.to_dict())
            if stop():
                raise Stopped
            if told is None:
                before_waiting()
            if told != news.kind or _clock() - told_at >= REMIND_SECONDS:
                if told is None:
                    say(
                        f"Waiting for the game, up to {format_duration(wait)}. Ctrl+C gives up. "
                        "To see the queue: python -m puppetking queue"
                    )
                say(news.message())
                told, told_at = news.kind, _clock()
            _sleep(min(OPEN_POLL_SECONDS if news.kind == ("open",) else POLL_SECONDS, left))
        with _held_lock:
            held = _held = _Held(watch.entry_id)
    except BaseException:
        _remove(watch.entry_id)
        raise
    finally:
        _waited += _clock() - started
    if told is not None:
        say("The game is free: going on.")
    return Turn(held)


# --- the player ------------------------------------------------------------------------------
def reserve(seconds: float = DEFAULT_RESERVATION) -> Entry:
    """Keep the game for the player from now on: no program starts it before the end.

    It goes before every waiting program, does not stop the one that plays, and replaces an
    earlier reservation.
    """
    if not 0 < seconds <= LONGEST_RESERVATION:
        raise ValueError(
            f"a reservation lasts up to {LONGEST_RESERVATION / 3600:.0f} hours"
        )
    now = _now()
    with _changing() as change:
        change.entries = [entry for entry in change.entries if entry.state != RESERVED]
        entry = Entry(change.new_id(), RESERVED, "the player", now, until=now + seconds)
        change.entries.insert(0, entry)
    return entry


def release_reservation() -> bool:
    """End the reservation; return ``False`` when there was none."""
    with _changing() as change:
        kept = [entry for entry in change.entries if entry.state != RESERVED]
        found = len(kept) != len(change.entries)
        change.entries = kept
    return found


def move_first(entry_id: int) -> Entry | None:
    """Put a waiting program before every other line, even a reservation.

    Returns its line, or ``None`` when no waiting program has this number.
    """
    with _changing() as change:
        entry = change.get(entry_id)
        if entry is None or entry.state != WAITING:
            return None
        change.entries.remove(entry)
        change.entries.insert(0, entry)
    return entry
