"""``python -m puppetking selfcheck``: check in the real game that Puppet King still works.

``STEPS`` is the only list of these checks. The command runs it from start to end, and
``tests/test_game_live.py`` runs the same steps through the pytest plugin.

Pure Python: importing this module imports no Windows-only module.
"""

from __future__ import annotations

import argparse
import hashlib
import platform
import re
import sys
import time
from collections.abc import Callable, Iterable, Sequence
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, TextIO

from . import __version__, dates
from .console_key import DEFAULT_CONSOLE_SCANCODE
from .extras import SCREEN_INSTALL, missing_screen_modules
from .game_queue import DEFAULT_WAIT, EXIT_BUSY
from .guardian import CREATED_IF_ABSENT, Guardian

if TYPE_CHECKING:
    from .game import Game

DEFAULT_OUTPUT = "puppetking-results/selfcheck"
EXIT_FAILED = 1
EXIT_REFUSED = 2  # as argparse does for a wrong option
EXIT_INTERRUPTED = 130

PASSED = "passed"
FAILED = "failed"
NOT_TRIED = "not tried"

TICK = "tick_day 1"  # keeps the game paused, and its reply is known [T]
TICK_REPLY = "Game ticked 1 days."
_HARMLESS = "effect debug_log_date = yes"
_ADVANCE_DAYS = 30
_SHORTCUT = "zoom_out"
_SAVE_NAME = "pk_selfcheck"
_CAPTURE_NAME = "selfcheck.png"
_NAMES_SHOWN = 5


class CheckFailed(Exception):
    """The game answered, but not what was expected."""


class NotTried(Exception):
    """The step cannot say anything about the game; the message is the reason."""


# --- player files --------------------------------------------------------------------
class PlayerFiles:
    """What the player files looked like before the launch.

    The files that the guardian puts back are compared by content: a copy has another
    time. The other saves must not be touched at all, so size and time are enough.
    """

    def __init__(self, user_dir: Path, save: str) -> None:
        self._saves_dir = Path(user_dir) / "save games"
        loaded = self._saves_dir / f"{save}.ck3"
        self._by_content = set(Guardian(user_dir, user_dir).files_to_copy(loaded_save=loaded))
        self._by_content |= {Path(user_dir) / name for name in CREATED_IF_ABSENT}
        self._before = self._read()

    def _read(self) -> dict[Path, str]:
        paths = set(self._by_content)
        if self._saves_dir.is_dir():
            paths |= {path for path in self._saves_dir.iterdir() if path.is_file()}
        return {path: self._fingerprint(path) for path in paths if path.exists()}

    def _fingerprint(self, path: Path) -> str:
        if path in self._by_content:
            with path.open("rb") as file:
                return hashlib.file_digest(file, "sha256").hexdigest()
        stat = path.stat()
        return f"{stat.st_size}:{stat.st_mtime_ns}"

    def __len__(self) -> int:
        return len(self._before)

    def differences(self) -> list[str]:
        """Names of the files changed, missing or added since, each with what happened."""
        after = self._read()
        found = []
        for path in self._before.keys() | after.keys():
            if path not in after:
                found.append(f"{path.name} (missing)")
            elif path not in self._before:
                found.append(f"{path.name} (new)")
            elif after[path] != self._before[path]:
                found.append(f"{path.name} (changed)")
        return sorted(found)


# --- running the steps ---------------------------------------------------------------
@dataclass(frozen=True)
class Step:
    """One check. ``run`` returns what to show, or raises if the check did not pass."""

    key: str
    title: str
    run: Callable[[SelfCheck], str]
    needs: tuple[str, ...] = ()
    screen: bool = False
    mouse: bool = False
    closing: bool = False  # tried whatever happened before


@dataclass(frozen=True)
class Outcome:
    step: Step
    state: str
    detail: str
    seconds: float = 0.0

    def line(self) -> str:
        from .report import format_duration

        spent = "" if self.state == NOT_TRIED else f" ({format_duration(self.seconds)})"
        return f"[{self.state:<9}] {self.step.title}: {self.detail}{spent}"


class SelfCheck:
    """One launch of the game, and what each step tried in it gave."""

    def __init__(
        self,
        save: str,
        output: str | Path,
        *,
        user_dir: Path,
        launch: Callable[[], Game],
        use_mouse: bool = True,
        private_folders: Iterable[tuple[Path, str]] = (),
    ) -> None:
        self.save = save
        self.output = Path(output).resolve()
        self.user_dir = Path(user_dir)
        self.launch = launch
        self.use_mouse = use_mouse
        self.game: Game | None = None
        self.files: PlayerFiles | None = None
        self.image: Any = None
        self.outcomes: dict[str, Outcome] = {}
        self._close_tried = False
        folders = [
            (self.output, "<output>"),
            (self.user_dir, "<CK3 user folder>"),
            *private_folders,
        ]
        # The longest first: one of these folders can be inside another.
        self._folders = sorted(folders, key=lambda item: len(str(item[0])), reverse=True)

    def failed(self, key: str) -> bool:
        return key in self.outcomes and self.outcomes[key].state == FAILED

    def attempt(self, step: Step) -> Outcome:
        """Try ``step`` and return its outcome. Only Ctrl+C and the like are raised."""
        reason = self._reason_not_to(step)
        if reason is not None:
            return self._record(step, NOT_TRIED, reason)
        started = time.monotonic()
        labelled = self.game is not None and not step.closing
        try:
            with self.game.step(step.title) if labelled else nullcontext():
                state, detail = PASSED, step.run(self)
        except NotTried as exc:
            state, detail = NOT_TRIED, str(exc)
        except Exception as exc:  # noqa: BLE001 - whatever broke, the next steps go on
            state, detail = FAILED, _describe(exc)
        return self._record(step, state, detail, time.monotonic() - started)

    def skip(self, step: Step, reason: str) -> Outcome:
        return self._record(step, NOT_TRIED, reason)

    def _record(self, step: Step, state: str, detail: str, seconds: float = 0.0) -> Outcome:
        outcome = Outcome(step, state, self.without_paths(detail), seconds)
        self.outcomes[step.key] = outcome
        return outcome

    def _reason_not_to(self, step: Step) -> str | None:
        if step.key == "launch" or step.key == "files":
            return None
        if self.game is None:
            return "the game did not start"
        if step.closing:
            return None
        if step.mouse and not self.use_mouse:
            return "skipped by --no-mouse"
        missing = missing_screen_modules() if step.screen else []
        if missing:
            return f"{', '.join(missing)} not installed ({SCREEN_INSTALL})"
        if self.game.process.poll() is not None:
            return "the game is no longer running"
        for key in step.needs:
            if key not in self.outcomes or self.outcomes[key].state != PASSED:
                needed = next(other.title for other in STEPS if other.key == key)
                return f"needs the step '{needed}'"
        return None

    def close(self) -> Any:
        """Close the game once, and restore the player files even if Ctrl+C is pressed again."""
        assert self.game is not None  # noqa: S101  type narrowing, checked by the callers
        self._close_tried = True
        while True:
            try:
                return self.game.close()
            except KeyboardInterrupt:  # a second call starts the restoration again
                continue

    def ensure_closed(self) -> None:
        if self.game is not None and not self._close_tried:
            self.close()

    def without_paths(self, text: str) -> str:
        """Return ``text`` on one line, without the folders of this computer."""
        from .report import _BOUNDARY_CHARS, _prefix_patterns
        from .timing import clean_label

        for folder, label in self._folders:
            for prefix in _prefix_patterns(folder):
                text = re.sub(
                    rf"(?<![A-Za-z0-9_]){prefix}(?=$|[{_BOUNDARY_CHARS}\\/])",
                    lambda _match, label=label: label,
                    text,
                    flags=re.IGNORECASE,
                )
        return " ".join(clean_label(text, self.output).split())


def _describe(exc: Exception) -> str:
    from .game import PilotError

    if isinstance(exc, (CheckFailed, PilotError)) and str(exc):
        return str(exc)
    return f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__


# --- the steps -----------------------------------------------------------------------
def _launch(check: SelfCheck) -> str:
    check.files = PlayerFiles(check.user_dir, check.save)
    check.game = check.launch()
    return f"save of {check.game.date} loaded"


def _command(check: SelfCheck) -> str:
    check.game.advance(1)  # types TICK, and follows the date
    return f"'{TICK}' confirmed"


def _reply(check: SelfCheck) -> str:
    reply = check.game.response(TICK)
    if reply != TICK_REPLY:
        raise CheckFailed(f"expected {TICK_REPLY!r}, got {reply!r}")
    return repr(reply)


def _source(game: Game) -> str:
    return "" if game._silent_from is None else ", read in error.log because debug.log is silent"


def _date(check: SelfCheck) -> str:
    game = check.game
    # A command that was not confirmed may have moved the date all the same.
    expected = None if check.failed("command") else game.date
    game.date = None  # unknown again if the reading fails
    game.date = seen = game._read_date(30, expected=expected)
    if expected is not None and dates.to_days(seen) != dates.to_days(expected):
        raise CheckFailed(f"the game is on {seen}, expected {expected}")
    return f"{seen}{_source(game)}"


def _advance(check: SelfCheck) -> str:
    game = check.game
    if game.date is None:
        game.date = game._read_date(30)
    target = dates.add_days(game.date, _ADVANCE_DAYS)
    game.advance_to(target)
    if dates.to_days(game.date) != dates.to_days(target):
        raise CheckFailed(f"the game is on {game.date}, expected {target}")
    return f"{_ADVANCE_DAYS} days, to {target}{_source(game)}"


def _save(check: SelfCheck) -> str:
    from .game import PilotError
    from .save import Save

    game = check.game
    if any(outcome.state == FAILED for outcome in check.outcomes.values()):
        # What is left of a lost command could change the name after 'save'.
        try:
            game.run(_HARMLESS)
        except PilotError as exc:
            raise NotTried(
                f"'save' is typed only when the console works, and another command failed: {exc}"
            ) from exc
    expected = game.date
    path = game.save(_SAVE_NAME)
    with Save.open(path) as save:
        written = save.meta.date
    if written is None:
        raise CheckFailed(f"no date in {path.name}")
    if expected is None:
        return f"{path.name}, dated {written} (the date in the game is not known)"
    if dates.to_days(written) != dates.to_days(expected):
        raise CheckFailed(f"{path.name} is dated {written}, expected {expected}")
    return f"{path.name}, dated {written}"


def _question(check: SelfCheck) -> str:
    for condition, expected in (("always = yes", True), ("always = no", False)):
        answer = check.game.is_true(condition)
        if answer is not expected:
            raise CheckFailed(f"'{condition}' was answered {answer}")
    return "a true and a false condition, both answered right"


def _shortcut(check: SelfCheck) -> str:
    check.game.shortcut(_SHORTCUT)
    time.sleep(1)
    check.game._ensure_alive()
    return f"'{_SHORTCUT}' sent (its effect on the map is not checked)"


def _capture(check: SelfCheck) -> str:
    game = check.game
    image = game.screen.capture()
    width, height = image.size
    if not (width and height):
        raise CheckFailed(f"empty image ({width}x{height})")
    if all(low == high for low, high in image.getextrema()):
        raise CheckFailed(f"the image ({width}x{height}) has a single colour")
    folder = check.output / "captures"
    folder.mkdir(parents=True, exist_ok=True)
    image.save(folder / _CAPTURE_NAME)
    game._record_output(folder / _CAPTURE_NAME, "capture")
    check.image = image
    return f"{width}x{height}, in captures/{_CAPTURE_NAME}"


def _text(check: SelfCheck) -> str:
    lines = [line for line in check.game.screen.read(image=check.image) if line.strip()]
    if not lines:
        raise CheckFailed("no text read in the image of the game")
    return f"{len(lines)} line(s) read"


def _reload(check: SelfCheck) -> str:
    from .game import detect_ocr_language

    game = check.game
    language = detect_ocr_language(game.guardian.user_dir)
    if language != "en":
        raise NotTried(f"reloading needs the game in English (it is in '{language}')")
    game.reload()
    if game.date is None or dates.to_days(game.date) != dates.to_days(game.save_date):
        raise CheckFailed(f"the game is on {game.date}, expected {game.save_date}")
    return f"back on {game.date}{_source(game)}"


def _close(check: SelfCheck) -> str:
    game = check.game
    exit_code = game.process.poll()
    report = check.close()
    problems = []
    if exit_code is not None:
        problems.append(f"the game had stopped by itself before (code {exit_code})")
    problems += report.anomalies
    if not report.anomalies and game.guardian.backup_dir.exists():
        problems.append(f"the backup was not deleted: {game.guardian.backup_dir}")
    if problems:
        raise CheckFailed("; ".join(problems))
    return f"{len(report.restored)} file(s) put back, {len(report.moved)} new save(s) moved out"


def _files(check: SelfCheck) -> str:
    from .game import is_game_running

    if check.files is None:
        raise NotTried("the files could not be read before the launch")
    if is_game_running():
        raise NotTried("Crusader Kings III is open and can change them")
    found = check.files.differences()
    if found:
        more = f" and {len(found) - _NAMES_SHOWN} more" if len(found) > _NAMES_SHOWN else ""
        raise CheckFailed(f"not as before: {', '.join(found[:_NAMES_SHOWN])}{more}")
    return f"{len(check.files)} file(s) identical to before"


STEPS: tuple[Step, ...] = (
    Step("launch", "launch the game and load the save", _launch),
    Step("command", "send a command", _command),
    Step("reply", "read its reply", _reply, needs=("command",)),
    Step("date", "read the date", _date),
    Step("advance", "advance time", _advance),
    Step("save", "save and read the save back", _save),
    Step("question", "ask the running game", _question),
    Step("shortcut", "send a shortcut", _shortcut),
    Step("capture", "capture the window", _capture, screen=True),
    Step("text", "read text on the screen", _text, needs=("capture",), screen=True),
    Step("reload", "reload the save", _reload, screen=True, mouse=True),
    Step("close", "close the game", _close, closing=True),
    Step("files", "player files", _files, closing=True),
)


# --- the command ---------------------------------------------------------------------
def versions() -> dict[str, str]:
    """Versions to give with the result, without anything personal."""
    from .game import installed_version

    return {
        "Puppet King": __version__,
        "Crusader Kings III": installed_version() or "unknown",
        "Windows": f"{platform.release()} (build {platform.version()})",
        "Python": platform.python_version(),
    }


def _run_steps(check: SelfCheck, steps: Sequence[Step], say: Callable[[str], None]) -> bool:
    """Try ``steps`` in order; return whether Ctrl+C stopped them."""
    try:
        for step in steps:
            say(check.attempt(step).line())
    except KeyboardInterrupt:
        for step in steps:
            if step.key not in check.outcomes:
                say(check.skip(step, "interrupted").line())
        return True
    return False


def run_selfcheck(
    save: str,
    *,
    output: str | Path = DEFAULT_OUTPUT,
    options: Sequence[str] = (),
    use_mouse: bool = True,
    user_dir: str | Path | None = None,
    console_scancode: int = DEFAULT_CONSOLE_SCANCODE,
    wait: float = DEFAULT_WAIT,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    """Try every step in one launch of the game and print what works.

    Returns ``0`` when no step failed, ``1`` when one did, or ``130`` after Ctrl+C. The
    game is closed and the player files are restored in every case. Returns ``2`` when the
    user folder is refused, and ``3`` when the game was still in use after ``wait`` seconds:
    in both cases, nothing was launched.
    """
    from .game import Game, GameBusy, PilotError, find_exe, game_turn, launch_user_dir

    stream = sys.stdout if out is None else out
    try:
        folder_in_use, _ = launch_user_dir(user_dir, options)
    except (PilotError, ValueError) as exc:
        (sys.stderr if err is None else err).write(f"{exc}\nThe game was not launched.\n")
        return EXIT_REFUSED

    def say(line: str) -> None:
        stream.write(line + "\n")
        stream.flush()

    def launch() -> Game:
        return Game.launch(
            save,
            output=output,
            options=tuple(options),
            mouse_policy="shared" if use_mouse else "keyboard_only",
            user_dir=user_dir,
            console_scancode=console_scancode,
        )

    check = SelfCheck(
        save,
        output,
        user_dir=folder_in_use,
        launch=launch,
        use_mouse=use_mouse,
        private_folders=[(find_exe().parent.parent, "<game folder>")],
    )
    for name, version in versions().items():
        say(f"{name}: {version}")
    try:
        # Until the last step: another program could change the files that it compares.
        turn = game_turn(
            f"puppetking selfcheck (save {Path(save).name})",
            wait=wait,
            user_dir=user_dir,
            options=options,
        )
    except PilotError as exc:
        (sys.stderr if err is None else err).write(f"{exc}\n")
        return EXIT_BUSY if isinstance(exc, GameBusy) else EXIT_REFUSED
    except KeyboardInterrupt:
        say("Interrupted while waiting: the game was not launched.")
        return EXIT_INTERRUPTED
    say("Starting the game. Leave the computer alone until the end. Ctrl+C stops the check.")
    try:
        interrupted = _run_steps(check, [step for step in STEPS if not step.closing], say)
        if interrupted:
            say("Interrupted: closing the game and putting your files back.")
        interrupted |= _run_steps(check, [step for step in STEPS if step.closing], say)
    finally:
        check.ensure_closed()
        turn.release()
    states = [outcome.state for outcome in check.outcomes.values()]
    say(", ".join(f"{states.count(state)} {state}" for state in (PASSED, FAILED, NOT_TRIED)))
    if interrupted:
        return EXIT_INTERRUPTED
    return EXIT_FAILED if FAILED in states else 0


def add_command(subparsers: argparse._SubParsersAction) -> argparse.ArgumentParser:
    """Add ``selfcheck`` to the main parser, and return its own parser."""
    parser = subparsers.add_parser(
        "selfcheck",
        help="Launch the game once and check, step by step, that Puppet King works in it",
    )
    parser.add_argument(
        "--save",
        required=True,
        metavar="NAME",
        help="throwaway save to load, without .ck3, with a played character",
    )
    parser.add_argument(
        "--output",
        default=DEFAULT_OUTPUT,
        metavar="FOLDER",
        help=f"folder for the save, the capture and the log (default: {DEFAULT_OUTPUT})",
    )
    parser.add_argument(
        "--option",
        action="append",
        default=[],
        metavar="OPTION",
        help="extra game option, written with '=' (repeat for several)",
    )
    parser.add_argument(
        "--no-mouse",
        action="store_true",
        help="never borrow the mouse: skips the step that reloads the save",
    )
    return parser


def run_command(args: argparse.Namespace) -> int:
    return run_selfcheck(
        args.save,
        output=args.output,
        options=args.option,
        use_mouse=not args.no_mouse,
        user_dir=args.user_dir,
        console_scancode=args.console_scancode,
        wait=args.wait,
    )
