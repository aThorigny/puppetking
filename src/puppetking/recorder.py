"""``python -m puppetking record``: play, type commands, and get a test file.

The game is started by :meth:`Game.launch`, so the player files get the protection of
any other session. While the person plays, Puppet King only reads files: it sends no key
to the game. After Ctrl+C it asks the game for its date, which also makes the game write
the lines of ``debug.log`` that it was holding back, then closes the game.
"""

from __future__ import annotations

import os
import signal
import sys
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, TextIO

from . import __version__, dates
from .console_key import DEFAULT_CONSOLE_SCANCODE
from .debug_log import LogTimeout
from .game_queue import DEFAULT_WAIT, EXIT_BUSY
from .recording import (
    HistoryFollower,
    Item,
    LogFollower,
    check_dates,
    expected_date,
    merge,
    save_name_of,
    without_probes,
)
from .recording_file import Header, check_text, count_steps, render, suffix_of
from .scenario import SUFFIX, ScenarioFileError, _toml, check_setup, parse_scenario

if TYPE_CHECKING:
    from .game import Game

__all__ = ["EXIT_FAILED", "EXIT_REFUSED", "Recorder", "record"]

EXIT_FAILED = 1
EXIT_REFUSED = 2
DEFAULT_OUTPUT = "puppetking-results"
_POLL = 0.5
_STABLE_READS = 4  # about 2 s without a change, as Game.save does
_CLOCK_MARGIN = 5.0  # seconds between the write of a save and the read of its command
_FINAL_CHECK = 90.0
_FINAL_SAVE_WAIT = 15.0


@dataclass
class _SaveWatch:
    """A ``save`` command whose file is expected, to read its in-game date."""

    index: int
    path: Path
    since: float
    size: int = -1
    stable: int = 0


class Recorder:
    """Follow the commands typed in a running game. ``history`` comes from before the launch."""

    def __init__(
        self, game: Game, history: HistoryFollower, read_save_date: Callable[[Path], str | None]
    ) -> None:
        self.game = game
        self.history = history
        self.start_date = game.date
        self.end_date: str | None = None
        self._read_save_date = read_save_date
        self._log = LogFollower()
        self._launch_probes = [entry.command for entry in game.history]
        self._final_probes: list[str] = []
        self._watches: list[_SaveWatch] = []
        self._saved_dates: dict[int, str] = {}
        lines = game.debug_log.lines
        loaded = [i for i, line in enumerate(lines) if "Setting idler 'In Game'" in line]
        self._next_line = loaded[-1] if loaded else len(lines)

    def poll(self) -> tuple[list[str], bool]:
        """Read the files once: the new commands, and whether the recording changed."""
        before = len(self.history.commands)
        commands = self.history.poll()
        for index in range(before, len(self.history.commands)):
            self._watch_save(index)
        changed = bool(commands) or len(self.history.commands) > before
        log = self.game.debug_log
        log.read()
        if len(log.lines) < self._next_line:  # recreated by the game
            self._next_line = 0
        changed = self._log.feed(log.lines[self._next_line :]) or changed
        self._next_line = len(log.lines)
        return commands, self._read_saves() or changed

    def _watch_save(self, index: int) -> None:
        command = self.history.commands[index]
        name = save_name_of(command) if command else None
        if name is None or any(char in name for char in '\\/:*?"<>|'):
            return
        folder = Path(self.game.guardian.saves_dir)
        self._watches.append(
            _SaveWatch(index, folder / f"{name}.ck3", time.time() - _CLOCK_MARGIN)
        )

    def _read_saves(self) -> bool:
        changed = False
        for watch in list(self._watches):
            try:
                stat = watch.path.stat()
                if stat.st_mtime < watch.since:
                    continue
                same = stat.st_size == watch.size and stat.st_size > 0
                watch.size, watch.stable = stat.st_size, watch.stable + 1 if same else 0
                if watch.stable < _STABLE_READS:
                    continue
                date = self._read_save_date(watch.path)
                if date is not None:
                    dates.parse(date)
            except FileNotFoundError:
                continue
            except (OSError, ValueError):
                date = None
            self._watches.remove(watch)
            if date is not None:
                self._saved_dates[watch.index] = date
                changed = True
        return changed

    def items(self, *, finished: bool) -> list[Item]:
        """The recording so far. ``finished`` also judges its end."""
        return check_dates(self._merged(), self.start_date, self.end_date, finished=finished)

    def _merged(self) -> list[Item]:
        history = self.history.commands
        kept = without_probes(history, self._launch_probes, at_end=False)
        shift = len(history) - len(kept)
        log = without_probes(self._log.events, self._launch_probes, at_end=False)
        typed = without_probes(log, self._final_probes, at_end=True)
        end_logged = len(typed) < len(log) if self._final_probes else None
        return merge(
            kept,
            typed,
            last_before=None if shift else self.history.last_before,
            saved_dates={index - shift: date for index, date in self._saved_dates.items()},
            end_logged=end_logged,
        )

    # --- end of the recording ---------------------------------------------------------
    def finish(self) -> str | None:
        """Read what is left once the person stopped; return why the check failed, if it did.

        This is the only moment when Puppet King types in the game.
        """
        self._settle()
        problem = None
        if self.game.process.poll() is not None:
            problem = "the game was already closed"
        else:
            sent = len(self.game.history)
            typed = len(self.history.commands)
            try:
                self.end_date = self._final_date()
            except Exception as exc:  # noqa: BLE001 - the recording is kept whatever happens
                problem = str(exc) or type(exc).__name__
            self._final_probes = [entry.command for entry in self.game.history[sent:]]
            self.poll()
            self.poll()
            del self.history.commands[typed:]  # the probes, not the person
        return problem

    def _settle(self) -> None:
        """Let the last command and the last save reach the disk."""
        self.poll()
        time.sleep(_POLL)
        self.poll()
        deadline = time.monotonic() + _FINAL_SAVE_WAIT
        while self._watches and time.monotonic() < deadline:
            time.sleep(_POLL)
            self.poll()

    def _final_date(self) -> str:
        """Ask for the date until the typed days have passed, or the date stops moving."""
        expected = expected_date(self._merged(), self.start_date)
        deadline = time.monotonic() + _FINAL_CHECK
        seen: str | None = None
        while True:
            current = self._probe()
            if (
                expected is None
                or dates.days_between(expected, current) >= 0
                or current == seen
                or time.monotonic() > deadline
            ):
                return current
            seen = current

    def _probe(self) -> str:
        from .game import PilotError

        self.game._forget_console_line()  # the person types there too
        try:
            return self.game._probe_date()
        except PilotError as exc:
            if isinstance(exc.__cause__, LogTimeout) or self.game._keys is None:
                raise
        # Not received: the person probably left the console open, and the console key
        # closed it. Press it once more, so that the next try opens the console.
        self.game._keys.key(self.game._console_scancode)
        time.sleep(_POLL)
        return self.game._probe_date()


# --- command line ---------------------------------------------------------------------
class _Stop:
    """What Ctrl+C does: stop a launch once, otherwise only note that the person stopped.

    While the game loads, the first Ctrl+C interrupts :meth:`Game.launch`, which then
    closes the game and puts the player files back; any later press is only noted, so
    that it cannot interrupt that restore. Once the game is loaded, Ctrl+C is a flag.
    """

    def __init__(self) -> None:
        self.loading = True
        self.pressed = False

    def __call__(self, _number: int, _frame: object) -> None:
        first = not self.pressed
        self.pressed = True
        if first and self.loading:
            raise KeyboardInterrupt


@contextmanager
def _ctrl_c() -> Iterator[_Stop]:
    """Install :class:`_Stop` for Ctrl+C (and Ctrl+Break on Windows) inside the block."""
    stop = _Stop()
    numbers = [signal.SIGINT]
    if hasattr(signal, "SIGBREAK"):  # Windows only
        numbers.append(signal.SIGBREAK)
    previous = {}
    try:
        for number in numbers:
            previous[number] = signal.signal(number, stop)
    except ValueError:  # not in the main thread: Ctrl+C does not come here
        pass
    try:
        yield stop
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)


def _write(path: Path, text: str) -> None:
    """Replace ``path`` in one go, so that a crash never leaves half a file."""
    temporary = path.with_name(f"{path.name}.tmp")
    try:
        temporary.write_text(text, encoding="utf-8", newline="\n")
        os.replace(temporary, path)
    except OSError:
        with suppress(OSError):
            temporary.unlink(missing_ok=True)
        raise


def _refusal(path: Path, overwrite: bool) -> str | None:
    if suffix_of(path) is None:
        return f"the file name must end with {SUFFIX} (scenario) or .py (Python script): {path}"
    if not path.parent.is_dir():
        return f"folder not found: {path.parent}"
    if path.is_dir():
        return f"this is a folder: {path}"
    if path.exists() and not overwrite:
        return f"{path} already exists: choose another name, or add --overwrite"
    return None


def _setup_problems(save: str, mods: Sequence[str], user_dir: Path) -> list[str]:
    """Check the save and the mods with the rules of the scenario files."""
    source = f"save = {_toml(save)}\nmods = {_toml(list(mods))}\n[[step]]\nadvance = 1\n"
    try:
        check_setup(parse_scenario(source), user_dir)
    except ScenarioFileError as exc:
        return [
            problem.message + (f"\n  fix: {problem.fix}" if problem.fix else "")
            for problem in exc.problems
        ]
    return []


def _session_folder(wanted: Path) -> Path:
    """``wanted``, or a numbered neighbour if it holds the saves of an earlier recording.

    A folder whose player files were not restored is kept, so that the launch refuses it.
    """
    folder, count = wanted, 1
    while not (folder / "_guardian_backup" / "snapshot.json").exists() and any(
        folder.glob("*.ck3")
    ):
        count += 1
        folder = wanted.with_name(f"{wanted.name}_{count}")
    return folder


def record(
    target: str | Path,
    *,
    save: str,
    mods: Sequence[str] = (),
    ai: bool = False,
    options: Sequence[str] = (),
    output: str | Path = DEFAULT_OUTPUT,
    overwrite: bool = False,
    user_dir: str | Path | None = None,
    console_scancode: int = DEFAULT_CONSOLE_SCANCODE,
    wait: float = DEFAULT_WAIT,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    """Launch the game, record the typed commands until Ctrl+C, and write ``target``.

    Returns ``0`` when the file was written, ``1`` when nothing usable was recorded or
    the game did not start or close cleanly, and ``2`` when nothing was launched, or ``3``
    when that is because the game was still in use after ``wait`` seconds.
    """
    out = sys.stdout if out is None else out
    err = sys.stderr if err is None else err
    path = Path(target)
    refusal = _refusal(path, overwrite)
    if refusal is not None:
        err.write(f"{refusal}\nThe game was not launched.\n")
        return EXIT_REFUSED

    from .game import GameBusy, PilotError, game_turn, launch_user_dir

    try:
        folder_in_use, _ = launch_user_dir(user_dir, options)
    except (PilotError, ValueError) as exc:
        err.write(f"{exc}\nThe game was not launched.\n")
        return EXIT_REFUSED
    problems = _setup_problems(save, mods, folder_in_use)
    if problems:
        err.write("\n".join(problems) + "\nThe game was not launched.\n")
        return EXIT_REFUSED

    try:
        # Before reading console_history.txt, which another program could still be changing.
        turn = game_turn(
            f"puppetking record (save {Path(save.strip()).name})",
            wait=wait,
            user_dir=user_dir,
            options=options,
        )
    except PilotError as exc:
        err.write(f"{exc}\n")
        return EXIT_BUSY if isinstance(exc, GameBusy) else EXIT_REFUSED
    with turn:
        return _record(
            path,
            save=save,
            mods=mods,
            ai=ai,
            options=options,
            output=output,
            user_dir=user_dir,
            folder_in_use=folder_in_use,
            console_scancode=console_scancode,
            out=out,
            err=err,
        )


def _record(
    path: Path,
    *,
    save: str,
    mods: Sequence[str],
    ai: bool,
    options: Sequence[str],
    output: str | Path,
    user_dir: str | Path | None,
    folder_in_use: Path,
    console_scancode: int,
    out: TextIO,
    err: TextIO,
) -> int:
    """Record once the game is free."""
    from .game import Game, save_date

    title = path.name[: -len(suffix_of(path) or "")]
    folder = _session_folder(Path(output) / f"{title}_recording")
    header = Header(
        title=title,
        save=save.strip(),
        mods=tuple(mods),
        ai=ai,
        version=__version__,
        day=time.strftime("%Y-%m-%d"),
        finished=False,
        user_dir=None if user_dir is None else folder_in_use.as_posix(),
        console_scancode=console_scancode,
    )
    _say(out, "Starting the game. Wait for the message that says you can type.")
    history = HistoryFollower(folder_in_use / "console_history.txt")
    with _ctrl_c() as stop:
        try:
            game = Game.launch(
                header.save,
                output=folder,
                ai=ai,
                mods=header.mods,
                options=tuple(options),
                background=False,
                user_dir=user_dir,
                console_scancode=console_scancode,
            )
        except Exception as exc:  # noqa: BLE001 - shown to the person, nothing to record
            err.write(f"The game did not start: {exc}\n")
            return EXIT_FAILED
        finally:
            stop.loading = False
        closed = True
        try:
            recorder = Recorder(game, history, save_date)
            header = replace(header, start_date=recorder.start_date)
            written = _follow(recorder, path, header, lambda: stop.pressed, out, err)
        finally:
            closed = _close(game, out, err)
    return 0 if written and closed else EXIT_FAILED


def _say(out: TextIO, line: str) -> None:
    out.write(f"{line}\n")
    out.flush()


def _follow(
    recorder: Recorder,
    path: Path,
    header: Header,
    stopped: Callable[[], bool],
    out: TextIO,
    err: TextIO,
) -> bool:
    _say(out, "Recording. Type your commands in the game console.")
    _say(out, "To stop: close the console, come back here and press Ctrl+C.")
    _say(out, "Your files are put back at the end, so do not use this session to continue a")
    _say(out, "campaign, and do not save over one of your other saves: it has no backup.")
    live = True
    while not stopped() and recorder.game.process.poll() is None:
        commands, changed = recorder.poll()
        for command in commands:
            _say(out, f"  {command}")
        items = recorder.items(finished=False) if changed and live else []
        if count_steps(items)[0]:
            try:
                _write(path, render(path, header, items))
            except OSError as exc:
                live = False  # tried again at the end
                _say(out, f"WARNING: the file cannot be written for now: {exc}")
        time.sleep(_POLL)
    _say(out, "Checking the end of the recording (up to two minutes). Do not touch the game.")
    problem = recorder.finish()
    if problem is not None:
        _say(out, f"WARNING: the end could not be checked: {problem}")
    return _write_result(path, replace(header, finished=True), recorder, out, err)


def _write_result(
    path: Path, header: Header, recorder: Recorder, out: TextIO, err: TextIO
) -> bool:
    items = recorder.items(finished=True)
    steps, checks = count_steps(items)
    if not steps:
        err.write("No command to replay was recorded, so there is no test to write.\n")
        return False
    text = render(path, header, items)
    try:
        _write(path, text)
    except OSError as exc:
        # The person may have the file open in an editor: never lose the recording.
        spare = Path(recorder.game.output) / path.name
        err.write(f"{path} cannot be written ({exc}). The recording is in {spare}\n")
        spare.parent.mkdir(parents=True, exist_ok=True)
        _write(spare, text)
        path = spare
    _say(out, f"{path}: {steps} step(s), {checks} place(s) to check (search for CHECK).")
    try:
        check_text(path, text)
    except (ScenarioFileError, SyntaxError, ValueError) as exc:
        err.write(f"The file needs a correction before it can run:\n{exc}\n")
        return False
    return True


def _close(game: Game, out: TextIO, err: TextIO) -> bool:
    try:
        report = game.close()
    except Exception as exc:  # noqa: BLE001 - the message says how to recover
        err.write(f"WARNING: {exc}\n")
        return False
    for moved in report.moved:
        _say(out, f"Save made while recording: {moved}")
    for anomaly in report.anomalies:
        err.write(f"WARNING: player files: {anomaly}\n")
    return not report.anomalies
