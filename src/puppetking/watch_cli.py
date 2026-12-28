"""``python -m puppetking watch``: run a scenario again each time the mod changes.

The game stays open. After a change, the game reads the files again, the starting save is
reloaded through the pause menu, and the scenario runs. When the game cannot be trusted to use
a changed file, nothing is run until it is launched again.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import threading
import time
from collections.abc import Callable, Sequence
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, NoReturn, TextIO

from . import __version__
from .console_key import DEFAULT_CONSOLE_SCANCODE
from .error_groups import signature
from .extras import SCREEN_INSTALL, missing_screen_modules
from .game_queue import DEFAULT_WAIT, EXIT_BUSY
from .mods import ModDescriptorError, mod_dir, mod_errors, split_entries
from .mod_refresh import _LOG_TIME, _places
from .report import RunInfo, TestRecord, format_duration, write_report
from .scenario import _RUN_FILE_RE, Scenario, ScenarioFileError, check_setup, load_scenario
from .scenario_cli import (
    DEFAULT_OUTPUT,
    EXIT_FAILED,
    EXIT_INVALID,
    _folder_name,
    _write_line,
    actions_so_far,
    collect_actions,
    print_result,
)
from .scenario_run import game_files, run_scenario

if TYPE_CHECKING:
    from .game import Game
    from .mod_refresh import ModFile, ModFiles

__all__ = ["add_command", "run_command", "watch"]

QUIET = 1.5
"""Seconds without any other change before a run: an editor can save several files in a row."""
IDLE_LIMIT = 30 * 60
"""Seconds without a change before the game is closed."""
MOUSE_REST = 10
"""Seconds that the mouse must stay still before it is borrowed after a refusal."""
_POLL = 0.5
_MAX_SHOWN = 5


class _Restart(Exception):
    """The game must be launched again, and may be."""


class _End(Exception):
    """The watch is over; the message says why."""


class _Enter:
    """Tell when Enter is pressed, without blocking the rest."""

    def __init__(self) -> None:
        with suppress(ImportError):  # an Enter pressed before the question is no answer
            import msvcrt

            while msvcrt.kbhit():  # type: ignore[attr-defined]
                msvcrt.getwch()  # type: ignore[attr-defined]
        self.line: str | None = None
        self._done = threading.Event()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        try:
            self.line = sys.stdin.readline() if sys.stdin is not None else ""
        except (OSError, ValueError):
            self.line = ""
        self._done.set()

    def pressed(self, wait: float) -> bool:
        """Wait up to ``wait`` seconds. Raises ``_End`` when there is no keyboard to ask."""
        if not self._done.wait(wait):
            return False
        if not self.line:
            time.sleep(_POLL)  # Ctrl+C can end the reading just before it is seen here
            raise _End("nobody can press Enter here: add --restart to start the game by itself")
        return True


def _stamp(path: Path) -> tuple[int, int] | None:
    try:
        info = os.stat(path)
    except OSError:
        return None
    return info.st_size, info.st_mtime_ns


class _Watch:
    def __init__(
        self,
        path: Path,
        *,
        output: Path,
        save: str | None,
        options: Sequence[str],
        user_dir: str | Path | None,
        folder_in_use: Path,
        console_scancode: int,
        wait: float,
        restart: bool,
        out: TextIO,
        err: TextIO,
        enter: Callable[[], _Enter],
    ) -> None:
        self.path = path
        self.root = output
        self.save = save
        self.options = tuple(options)
        self.user_dir = user_dir
        self.folder = folder_in_use
        self.console_scancode = console_scancode
        self.wait = wait
        self.restart = restart
        self.out = out
        self.err = err
        self.enter = enter
        self.own: dict[Path, tuple[int, int] | None] = {}  # the scenario, and its run files
        self.valid = False
        self.fresh = True  # the game is on the starting save
        # Errors of the mod files as the game read them; None before the first refresh.
        self.known_errors: list[str] | None = None
        self.last_read: list[str] = []  # errors written at the last look at the files
        self.edited: set[tuple[str, str]] = set()  # mod and file, since the watch started
        self.last_files: ModFiles | None = None  # those of the game before this one
        self.doubts: list[str] = []  # files with a mistake from before the watch
        self.last_errors: dict[str, str] = {}  # errors of the scripts in the last run
        self.failed = False  # the game did not start, or did not close
        self.launched = False
        self.busy = False  # the first launch gave up waiting for the game

    def say(self, line: str) -> None:
        _write_line(self.out, line)

    # --- scenario ------------------------------------------------------------
    def load(self) -> Scenario | None:
        """Read the scenario; show its mistakes and return ``None`` if it has some."""
        self.own = {self.path: _stamp(self.path)}
        self.valid = False
        try:
            scenario = load_scenario(self.path)
            for step in scenario.steps:
                match = _RUN_FILE_RE.fullmatch(step.value) if step.action == "run" else None
                if match is not None:
                    file = self.folder / "run" / match.group(1).strip().strip('"')
                    self.own[file] = _stamp(file)
            check_setup(scenario, self.folder, save=self.save)
            if not scenario.mods:
                raise ModDescriptorError(
                    f'{self.path.name}: watch needs a mod to look at: add mods = ["mod/NAME.mod"] '
                    "above the first [[step]]"
                )
            for mod in scenario.mods:
                mod_dir(self.folder, mod)
        except (ScenarioFileError, ModDescriptorError) as exc:
            self.err.write(f"{exc}\n")
            self.err.flush()
            return None
        self.valid = True
        return scenario

    def start_save(self, scenario: Scenario) -> str:
        return self.save or scenario.save or ""

    # --- one game ------------------------------------------------------------
    def session(self, scenario: Scenario) -> None:
        """Launch the game and run the scenario until the game must be launched again."""
        from .game import Game, GameBusy, PilotError

        folder = self.root / _folder_name(scenario)
        self.say("Starting the game...")
        try:
            game = Game.launch(
                self.start_save(scenario),
                output=folder,
                ai=scenario.ai,
                mods=scenario.mods,
                options=self.options,
                user_dir=self.user_dir,
                console_scancode=self.console_scancode,
                wait=self.wait,
            )
        except Exception as exc:
            self.busy = isinstance(exc, GameBusy) and not self.launched
            self.failed = True
            raise _End(f"the game did not start: {exc}") from exc
        try:
            self.launched = self.fresh = True
            self.known_errors = None
            self.last_errors = {}
            self.check_brackets(game)
            with suppress(PilotError):  # the game can hold back an error of the loading
                game._error_probe.flush(15)
            self.follow(game, scenario, folder)
        finally:
            self.last_files = game._mod_files
            self.close(game)

    def check_brackets(self, game: Game) -> None:
        """Look at all the files once: the game may have loaded a broken one without a word.

        One that was edited since the watch started stops the runs, as any other change. The
        others may come from someone else: they are only shown.
        """
        self.doubts = []
        if game._mod_files is None:
            return
        if self.last_files is not None:  # saved while the game was closing or starting
            self.note_edits(self.last_files)
        for item in game._mod_files.problems():
            if (item.mod, item.file) in self.edited:
                game._mod_files.distrust(item)
            else:
                self.doubts.append(f"{item} (the game can accept such a file without a word)")
        for doubt in self.doubts[:_MAX_SHOWN]:
            self.say(f"WARNING: {doubt}")
        if len(self.doubts) > _MAX_SHOWN:
            self.say(f"WARNING: and {len(self.doubts) - _MAX_SHOWN} more, listed in the reports")

    def note_edits(self, files: ModFiles | None) -> None:
        if files is not None:
            self.edited.update((key.mod, key.file) for key in files.changed(files.scan()))

    def close(self, game: Game) -> None:
        self.say("Closing the game and putting your files back...")
        while True:
            try:
                report = game.close()
            except KeyboardInterrupt:  # Ctrl+C again: a second call finishes the closing
                continue
            except Exception as exc:  # noqa: BLE001 - must not hide why the watch ends
                self.failed = True
                self.say(f"WARNING: {exc}")
                return
            for anomaly in report.anomalies:
                self.say(f"WARNING: player files: {anomaly}")
            return

    def follow(self, game: Game, scenario: Scenario, folder: Path) -> None:
        """Run the scenario, then again after each change. Ends with ``_Restart`` or ``_End``."""
        changed_at: float | None = None
        while True:
            ready = True
            if not self.valid or any(_stamp(file) != old for file, old in self.own.items()):
                now = self.load()
                if now is None:
                    self.say("The game stays open. Correct the scenario file and save it.")
                    ready = False
                else:
                    self.check_same_game(game, scenario, now)
                    scenario = now
            if ready and self.refresh(game) and self.back_to_start(game):
                if self.moved(game):  # the game read them without being asked: look first
                    self.say("Files were saved meanwhile: looking at them before the run.")
                    self.wait_until_quiet(game)
                    continue
                self.run(game, scenario, folder, changed_at)
            changed_at = self.wait_for_change(game, scenario_only=not ready)

    def moved(self, game: Game) -> bool:
        """Whether a file of the mods or of the scenario changed since it was last looked at."""
        files = game._mod_files
        return (files is not None and bool(files.changed(files.scan()))) or any(
            _stamp(file) != old for file, old in self.own.items()
        )

    def check_same_game(self, game: Game, old: Scenario, new: Scenario) -> None:
        reasons = [
            f"{self.path.name}: {what} changed, which needs a new launch"
            for what, before, after in (
                ("the starting save", self.start_save(old), self.start_save(new)),
                ("the list of mods", old.mods, new.mods),
                ("ai", old.ai, new.ai),
            )
            if before != after
        ]
        if reasons:
            self.launch_again(game, reasons)

    def alive(self, game: Game) -> None:
        if game.process.poll() is not None:
            raise _End("the game was closed")

    # --- before a run --------------------------------------------------------
    def refresh(self, game: Game) -> bool:
        """Make sure that the game uses the changed files; return whether to run."""
        self.note_edits(game._mod_files)
        try:
            found = game.refresh_mods()
        except Exception as exc:  # noqa: BLE001 - whatever it is, the files are not sure
            self.alive(game)
            self.note_edits(game._mod_files)
            self.launch_again(game, [str(exc) or type(exc).__name__])
        read = {item.file.lower() for item in (*found.used, *found.unconfirmed)}
        self.edited.update(
            (item.mod, item.file)
            for files in (
                found.used, found.unconfirmed, found.needs_restart, found.not_known, found.mistakes
            )
            for item in files
        )
        if self.known_errors is None:  # now that the game wrote the errors that it held back
            mark = game._mod_files.error_mark if game._mod_files is not None else 0
            self.known_errors = [
                entry for entry in split_entries(game.errors()[:mark]) if entry not in found.errors
            ]
            self.last_read = self.known_errors
        # An error is written once, when the file is read. It holds until that file is read again.
        self.known_errors = [
            entry for entry in self.known_errors if not read.intersection(_places(entry)[:1])
        ]
        # A remark that was gone the last time and comes back is a new mistake: it is shown again.
        errors = _without_repeats(found.errors, self.last_read)
        self.known_errors += _without_repeats(errors, self.known_errors)
        if read:
            self.last_read = found.errors
        if found.used:
            self.say(f"Read again by the game: {_names(found.used)}")
        if found.unconfirmed:
            self.say(
                f"Changed: {_names(found.unconfirmed)} (the game reads such files again, "
                "but does not write that it did)"
            )
        if errors:
            self.say(f"The game wrote {len(errors)} error(s) while reading them:")
            for entry in errors[:_MAX_SHOWN]:
                self.say(f"  {entry.splitlines()[0]}")
        blocking = [*found.needs_restart, *found.not_known]
        if blocking:
            self.launch_again(game, [str(item) for item in blocking])
        for item in found.mistakes:
            self.say(f"MISTAKE in {item}")
        if found.mistakes:
            self.say("Nothing was run: the game can accept such a file without a word. Correct it.")
        return not found.mistakes

    def back_to_start(self, game: Game) -> bool:
        """Reload the starting save if a run was made; return whether to run."""
        if self.fresh:
            return True
        deadline = time.monotonic() + IDLE_LIMIT
        told = False
        while True:
            try:
                game.reload()
                self.fresh = True
                return True
            except Exception as exc:  # noqa: BLE001 - no result may be shown after it
                self.alive(game)
                # Not isinstance: importing MouseRefused would load the Windows-only modules.
                refusal = getattr(exc, "refusal", None)
                if refusal is None or game.date is None:  # no date: Load was already clicked
                    self.launch_again(game, [f"the starting save was not reloaded: {exc}"])
            if refusal != "pause":
                if not told:
                    self.say(
                        "The mouse is in use. The run starts once it has not moved for "
                        f"{MOUSE_REST} s. Press Pause to skip this run."
                    )
                    told = True
                try:
                    if self.mouse_is_free(game, deadline):
                        continue
                except Exception as exc:
                    if getattr(exc, "refusal", None) != "pause":
                        raise
            self.say("Pause was pressed: nothing was run. Save a file to run the scenario.")
            return False

    def mouse_is_free(self, game: Game, deadline: float) -> bool:
        assert game.mouse is not None  # noqa: S101  it has just refused a loan
        free = game.mouse.wait_until_free(
            max(0.0, deadline - time.monotonic()),
            MOUSE_REST,
            stop=lambda: game.process.poll() is not None,
        )
        self.alive(game)
        if not free:
            raise _End(f"the mouse was in use for {format_duration(IDLE_LIMIT)}")
        return True

    def launch_again(self, game: Game, reasons: Sequence[str]) -> NoReturn:
        """Say why the game must be launched again, then wait for Enter without ``--restart``."""
        self.say("The game must be launched again:")
        for reason in reasons:
            self.say(f"  {reason}")
        while self.load() is None:  # before the game is closed
            self.say("Correct the scenario file and save it.")
            self.wait_for_change(game, scenario_only=True)
        if self.restart:
            raise _Restart
        self.say("Press Enter to launch it again, or Ctrl+C to stop.")
        deadline = time.monotonic() + IDLE_LIMIT
        enter = self.enter()
        while not enter.pressed(_POLL):
            self.alive(game)
            if time.monotonic() >= deadline:
                raise _End(f"no answer for {format_duration(IDLE_LIMIT)}")
        raise _Restart

    # --- the run -------------------------------------------------------------
    def run(self, game: Game, scenario: Scenario, folder: Path, changed_at: float | None) -> None:
        number = _next_number(folder)
        place = folder / f"run-{number:03d}"
        with suppress(OSError):  # said below, when the report cannot be written
            place.mkdir(parents=True)
        prefix = re.sub(r"[^A-Za-z0-9_-]+", "_", _folder_name(scenario))[:50]
        # Loading the save can write errors too.
        since_launch = game.errors()
        mark = game._mod_files.error_mark if game._mod_files is not None else 0
        earlier = list(self.known_errors or ())
        earlier += _without_repeats(split_entries(since_launch[mark:]), earlier)
        info = RunInfo(
            puppetking_version=__version__,
            save=self.start_save(scenario),
            start_date=game.date,
            end_date=None,
            game_version=game.game_version,
            guardian_unavailable="the game was still open: your files come back when watch ends",
            loading_errors=earlier,
            started_at=datetime.now().astimezone(),
            mods=list(scenario.mods),
            mod_problems=list(self.doubts),
        )
        record = TestRecord(nodeid=scenario.path.name, outcome="error", duration=0.0)
        actions = actions_so_far(game)
        self.fresh = False
        started = time.monotonic()
        result = run_scenario(
            game, scenario, save_prefix=f"{prefix}_r{number:03d}_", earlier_errors=earlier
        )
        record.duration = time.monotonic() - started
        record.outcome = "passed" if result.ok else "failed"
        record.error = result.failure
        record.game_errors = game.errors()[len(since_launch) :]
        info.end_date = game.date
        info.total_seconds = time.monotonic() - (started if changed_at is None else changed_at)
        collect_actions(game, record, actions)
        print_result(self.out, f"{scenario.name} (run {number})", result)
        if self.moved(game):
            mixed = "files were saved during this run: it may mix two versions"
            info.mod_problems.append(mixed)
            self.say(f"WARNING: {mixed}. Do not trust this result.")
        self.compare_errors(scenario, record.game_errors)
        try:
            self.say(f"Report: {write_report(place / 'report.md', info, [record])}")
        except OSError as exc:
            self.say(f"WARNING: report not written: {exc}")
        if changed_at is not None:
            self.say(f"Result {format_duration(info.total_seconds)} after the change.")

    def compare_errors(self, scenario: Scenario, lines: Sequence[str]) -> None:
        """Say when errors of the last run did not come back.

        The game writes a script error each time the script runs, also after a reload [T].
        """
        with suppress(ModDescriptorError):
            folders = [mod_dir(self.folder, mod) for mod in scenario.mods]
            found = {signature(e): e for e in mod_errors(lines, folders, game_files())}
            gone = [entry for key, entry in self.last_errors.items() if key not in found]
            self.last_errors = found
            if gone:
                self.say(f"{len(gone)} error(s) of the last run were not written this time:")
                for entry in gone[:_MAX_SHOWN]:
                    self.say(f"  {entry[:300]}")

    # --- waiting -------------------------------------------------------------
    def wait_until_quiet(self, game: Game) -> None:
        """Return once nothing was saved for ``QUIET`` seconds, or after 30 minutes."""
        limit = time.monotonic() + IDLE_LIMIT
        last: object = None
        while time.monotonic() < limit:
            self.alive(game)
            files = game._mod_files.scan() if game._mod_files is not None else {}
            now = files, {file: _stamp(file) for file in self.own}
            if now == last:
                return
            last = now
            time.sleep(QUIET)

    def wait_for_change(self, game: Game, scenario_only: bool = False) -> float:
        """Return once files changed and are quiet, with the time of the first change seen.

        With ``scenario_only``, the files of the mods do not count: they wait for a scenario
        that can be run.
        """
        files = game._mod_files
        assert files is not None  # noqa: S101  the scenario has mods, with their folders
        self.say("Waiting for a change... Press Ctrl+C to stop.")
        limit = time.monotonic() + IDLE_LIMIT
        first = since = 0.0
        last: object = None
        while True:
            self.alive(game)
            began = time.monotonic()
            scan = files.scan()
            own = {file: _stamp(file) for file in self.own}
            now = time.monotonic()
            if own == self.own and (scenario_only or not files.changed(scan)):
                last = None
                if now >= limit:
                    raise _End(f"no change for {format_duration(IDLE_LIMIT)}")
            elif last is None:
                last, first, since = (scan, own), began, now
            elif last != (scan, own):
                last, since = (scan, own), now
            elif now - since >= QUIET:
                return first
            # A large mod takes time to look through: rest much longer than that.
            time.sleep(max(_POLL, 5 * (now - began)))


def _without_repeats(entries: Sequence[str], known: Sequence[str]) -> list[str]:
    """Leave out the remarks about the whole mod that are in ``known``.

    The game writes them again each time it reads a script, whichever it is, and names no
    file: ``Variable 'x' is used but is never set`` [T]. An entry about a file is always kept.
    """
    seen = {_LOG_TIME.sub("", entry) for entry in known if not _places(entry)}
    kept = []
    for entry in entries:
        if not _places(entry):
            text = _LOG_TIME.sub("", entry)
            if text in seen:
                continue
            seen.add(text)
        kept.append(entry)
    return kept


def _names(files: Sequence[ModFile]) -> str:
    shown = ", ".join(item.file for item in files[:_MAX_SHOWN])
    more = len(files) - _MAX_SHOWN
    return f"{shown}, and {more} more" if more > 0 else shown


def _next_number(folder: Path) -> int:
    """One more than the last run in ``folder``, so that no run replaces another one."""
    numbers = [
        int(match.group(1))
        for path in folder.glob("run-*")
        if (match := re.fullmatch(r"run-(\d{3,9})", path.name))
    ]
    return max(numbers, default=0) + 1


def watch(
    path: str | Path,
    *,
    output: str | Path = DEFAULT_OUTPUT,
    save: str | None = None,
    options: Sequence[str] = (),
    user_dir: str | Path | None = None,
    console_scancode: int = DEFAULT_CONSOLE_SCANCODE,
    wait: float = DEFAULT_WAIT,
    restart: bool = False,
    out: TextIO | None = None,
    err: TextIO | None = None,
    enter: Callable[[], _Enter] = _Enter,
) -> int:
    """Run the scenario file ``path``, then again after each change, in the same game.

    Returns ``0`` when the watch ended normally, whatever the results: Ctrl+C, the game was
    closed, or nothing changed for 30 minutes. Returns ``1`` when the game did not start or
    did not close, ``2`` when something was refused and nothing was launched, and ``3`` when
    the game was still in use after ``wait`` seconds, before the first launch.
    """
    out = sys.stdout if out is None else out
    err = sys.stderr if err is None else err
    from .game import PilotError, launch_user_dir

    missing = missing_screen_modules()
    if missing:
        err.write(
            f"watch goes back to the starting save through the pause menu, which needs "
            f"{', '.join(missing)}: {SCREEN_INSTALL}\nThe game was not launched.\n"
        )
        return EXIT_INVALID
    try:
        folder_in_use, _ = launch_user_dir(user_dir, options)
    except (PilotError, ValueError) as exc:
        err.write(f"{exc}\nThe game was not launched.\n")
        return EXIT_INVALID
    state = _Watch(
        Path(path),
        output=Path(output),
        save=save,
        options=options,
        user_dir=user_dir,
        folder_in_use=Path(folder_in_use),
        console_scancode=console_scancode,
        wait=wait,
        restart=restart,
        out=out,
        err=err,
        enter=enter,
    )
    scenario = state.load()
    if scenario is None:
        err.write("The game was not launched.\n")
        return EXIT_INVALID
    state.say(
        "The game stays open and the scenario runs again after each change. Before each run "
        "but the first, the mouse is borrowed for a moment, a few times. Press Ctrl+C to stop."
    )
    try:
        while True:
            try:
                state.session(scenario)
            except _Restart:
                again = state.load()  # it may have changed since
                if again is None:
                    raise _End("the scenario file has a mistake") from None
                scenario = again
    except _End as exc:
        state.say(f"Stopped: {exc}.")
    except KeyboardInterrupt:
        state.say("Stopped.")
    if state.busy:
        return EXIT_BUSY
    return EXIT_FAILED if state.failed else 0


def add_command(subparsers: argparse._SubParsersAction) -> argparse.ArgumentParser:
    """Add ``watch`` to the main parser."""
    parser = subparsers.add_parser(
        "watch",
        help="Run a scenario again in the open game each time the mod changes",
        description=(
            "Launch the game, run a no-code scenario, and run it again in the same game each "
            "time a file of its mods, or the scenario itself, is saved. Reloads the starting "
            "save through the pause menu, which borrows the mouse for a moment."
        ),
    )
    parser.add_argument("file", metavar="FILE", help="scenario file (*.ck3test.toml)")
    parser.add_argument(
        "--restart",
        action="store_true",
        help="launch the game again by itself when a change needs it, without asking",
    )
    parser.add_argument(
        "--save",
        default=None,
        metavar="NAME",
        help="starting save, without .ck3, instead of the one in the file",
    )
    parser.add_argument(
        "--output",
        default=DEFAULT_OUTPUT,
        metavar="FOLDER",
        help=f"folder for the reports and saves (default: {DEFAULT_OUTPUT})",
    )
    parser.add_argument(
        "--option",
        action="append",
        default=[],
        metavar="OPTION",
        help="extra game option, written with '=' (repeat for several)",
    )
    return parser


def run_command(args: argparse.Namespace) -> int:
    return watch(
        args.file,
        output=args.output,
        save=args.save,
        options=args.option,
        user_dir=args.user_dir,
        console_scancode=args.console_scancode,
        wait=args.wait,
        restart=args.restart,
    )
