"""``python -m puppetking try-events``: fire every event of a mod and keep its window.

The game fires each event once, from the console. The windows that open are captured and
closed with a click on an option. Nothing here says whether an event is good or broken: an
event fired on its own misses what its caller would give, and the errors that come from it
look like real ones [T].
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, TextIO, TypeVar

from . import __version__, event_windows
from .console_key import DEFAULT_CONSOLE_SCANCODE
from .error_groups import group_errors, without_time
from .event_windows import EventWindow, Lines
from .extras import SCREEN_INSTALL, missing_screen_modules
from .game_queue import DEFAULT_WAIT, EXIT_BUSY
from .mod_events import DEFAULT_SCOPE, ModEvent, ModEvents, read_events, read_titles
from .mods import ModDescriptorError, mod_dir, mod_errors
from .report import format_duration
from .separate_load import normalize_descriptor

if TYPE_CHECKING:
    from .game import Game

__all__ = ["EventResult", "Results", "WindowResult", "add_command", "run_command", "try_events"]

DEFAULT_OUTPUT = "puppetking-results/events"
EXIT_STOPPED = 1
EXIT_REFUSED = 2
EXIT_INTERRUPTED = 130

FIRED, NOT_FIRED, NOT_REACHED = "fired", "not_fired", "not_reached"

SAVE_EVERY = 8
"""Events fired between two reloads of the save: a clicked option changes the game."""
MAX_WINDOWS = 8
"""Windows followed for one event."""
MAX_FAILURES = 3
"""Events in a row that could not be tried before the run stops."""
MOUSE_LIMIT = 30 * 60
"""Seconds that the run waits for a mouse in use."""
MOUSE_REST = 10
_SECONDS_PER_EVENT = 30  # [T] 30.2 s, reloads included, one mod on one laptop
_WINDOW_WAIT = 2.5
_FLUSH_WAIT = 15.0
_ERRORS_KEPT = 200  # different errors kept for one event

_T = TypeVar("_T")


class _End(Exception):
    """The run cannot go on; the message says why."""


class _ScreenNotEmpty(Exception):
    """Something is open before the event: its image would go to the wrong one."""


@dataclass
class OtherScreen:
    """A screen that is not a window of the event. ``image`` is as in ``WindowResult``."""

    why: str
    image: str | None = None


@dataclass
class WindowResult:
    """One window. ``image`` is relative to the output folder, or None with --no-captures."""

    image: str | None = None
    closed: bool = False
    from_click: bool = False  # opened by the click that closed the window before
    problem: str | None = None


@dataclass
class EventResult:
    """What happened to one event. It is never a verdict: see ``notes`` and ``errors``."""

    event: ModEvent
    title: str | None = None
    file_note: str | None = None  # known from the files, before anything is fired
    state: str = NOT_REACHED
    reason: str | None = None
    reply: str | None = None
    windows: list[WindowResult] = field(default_factory=list)
    other_screens: list[OtherScreen] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    errors: list[tuple[str, int]] = field(default_factory=list)  # text, times written
    seconds: float | None = None

    @property
    def to_check(self) -> bool:
        return self.state == FIRED and bool(self.errors)


@dataclass
class Results:
    """A whole run, as written in ``events-NNN.json``."""

    mod: str
    save: str
    game_version: str | None
    started_at: datetime
    captures: bool
    events: list[EventResult]
    loading_errors: list[tuple[str, int]] = field(default_factory=list)
    file_problems: list[str] = field(default_factory=list)
    seconds: float = 0.0
    complete: bool = False
    stopped: str | None = None

    def count(self, state: str) -> int:
        return sum(result.state == state for result in self.events)

    def as_dict(self, clean: Callable[[str], str]) -> dict[str, Any]:
        def errors(found: list[tuple[str, int]]) -> list[dict[str, Any]]:
            return [{"text": clean(text), "count": count} for text, count in found]

        def one(result: EventResult) -> dict[str, Any]:
            event = result.event
            return {
                "id": event.id,
                "title": result.title,
                "file": event.file,
                "line": event.line,
                "type": event.type,
                "hidden": event.hidden,
                "scope": event.scope,
                "state": result.state,
                "to_check": result.to_check,
                "reason": clean(result.reason) if result.reason else None,
                "reply": clean(result.reply) if result.reply else None,
                "windows": [vars(window) for window in result.windows],
                "other_screens": [
                    {**vars(screen), "why": clean(screen.why)} for screen in result.other_screens
                ],
                "notes": [*([result.file_note] if result.file_note else []), *result.notes],
                "errors": errors(result.errors),
                "seconds": None if result.seconds is None else round(result.seconds, 1),
            }

        return {
            "format": 1,
            "puppetking_version": __version__,
            "game_version": self.game_version,
            "mod": self.mod,
            "save": self.save,
            "started_at": self.started_at.isoformat(timespec="seconds"),
            "seconds": round(self.seconds, 1),
            "complete": self.complete,
            "stopped": clean(self.stopped) if self.stopped else None,
            "captures": self.captures,
            "file_problems": [clean(text) for text in self.file_problems],
            "loading_errors": errors(self.loading_errors),
            "events": [one(result) for result in self.events],
        }


# --- the files written ----------------------------------------------------------------
def _next_number(folder: Path) -> int:
    """One more than the last run in ``folder``, so that no run replaces another one."""
    numbers = [
        int(match[1])
        for path in folder.glob("events-*")
        if (match := re.fullmatch(r"events-(\d{3,9})\.\w+", path.name))
    ]
    return max(numbers, default=0) + 1


def _replace(path: Path, text: str) -> None:
    """Write ``path`` in one go: a run that is killed never leaves half a file."""
    draft = path.with_name(path.name + ".tmp")
    draft.write_text(text, encoding="utf-8", newline="\n")
    for wait in (0.1, 0.3, 1.0, None):
        try:
            os.replace(draft, path)
            return
        except PermissionError:  # open in another program for a moment
            if wait is None:
                raise
            time.sleep(wait)


def format_markdown(data: dict[str, Any]) -> str:
    """``events-NNN.md``: the same results as plain text."""
    from .report import _MARKDOWN_SPECIAL, _code_fence, _inline_code, _markdown_link

    events = data["events"]

    def plain(text: str) -> str:
        """``text`` on one line, without formatting: it can hold words of the mod."""
        return _MARKDOWN_SPECIAL.sub(r"\\\g<0>", " ".join(text.split()))

    def some(state: str) -> list[dict[str, Any]]:
        return [event for event in events if event["state"] == state]

    lines = [
        f"# Events of {_inline_code(data['mod'])}",
        "",
        "This list does not say if an event is good or broken. An error can come only from the "
        "way the event was fired, and an event without an error can still be wrong.",
        "",
        f"- Fired: {len(some(FIRED))} of {len(events)}",
        f"- To check: {sum(event['to_check'] for event in events)}",
        f"- Starting save: {_inline_code(data['save'])}",
        f"- Game version: {data['game_version'] or 'unknown'}",
        f"- Duration: {format_duration(data['seconds'])}",
    ]
    if not data["complete"]:
        why = plain(data["stopped"] or "It did not end.")
        lines += ["", f"**This run is not complete.** {why}"]
    if data["file_problems"]:
        lines += ["", "Files not read to their end:", ""]
        lines += [f"- {_inline_code(text)}" for text in data["file_problems"]]

    def show(event: dict[str, Any]) -> list[str]:
        name = "hidden event" if event["hidden"] else event["title"]
        head = f"### {_inline_code(event['id'])}"
        shown = [head, "", _inline_code(f"{event['file']}:{event['line']}")]
        if name:
            shown[-1] += f", {_inline_code(name)}"
        for window in event["windows"]:
            words = [
                _markdown_link("window", window["image"]) if window["image"] else "window",
                "opened by the click before" if window["from_click"] else "",
                "" if window["closed"] else f"not closed: {window['problem']}",
            ]
            shown.append("- " + ", ".join(word for word in words if word))
        shown[3:3] = [""] if event["windows"] else []
        for text in (event["reason"], *event["notes"]):
            shown += ["", plain(text)] if text else []
        for screen in event["other_screens"]:
            link = (
                f" {_markdown_link('See the screen', screen['image'])}" if screen["image"] else ""
            )
            shown += ["", plain(screen["why"]) + link]
        if event["errors"]:
            text = "\n".join(_with_count(error) for error in event["errors"])
            shown += ["", f"{_code_fence(text)}text", text, _code_fence(text)]
        return [*shown, ""]

    checked = [event for event in some(FIRED) if event["to_check"]]
    others = [event for event in some(FIRED) if not event["to_check"]]
    for title, group in (
        ("To check", checked),
        ("Not fired", some(NOT_FIRED)),
        ("Other events", others),
    ):
        if group:
            lines += ["", f"## {title} ({len(group)})", ""]
            for event in group:
                lines += show(event)
    if left := some(NOT_REACHED):
        lines += ["", f"## Not reached ({len(left)})", ""]
        lines += [f"- {_inline_code(event['id'])}" for event in left]
    if data["loading_errors"]:
        text = "\n".join(_with_count(error) for error in data["loading_errors"])
        lines += [
            "",
            "## Written while the game was loading",
            "",
            "These errors are not repeated under an event.",
            "",
            f"{_code_fence(text)}text",
            text,
            _code_fence(text),
        ]
    return "\n".join(lines).rstrip() + "\n"


def _with_count(error: dict[str, Any]) -> str:
    return error["text"] + (f" (written {error['count']} times)" if error["count"] > 1 else "")


class _Files:
    """The three files of a run, written again after each event."""

    def __init__(self, folder: Path, say: Callable[[str], None]) -> None:
        self.folder = folder
        self.number = _next_number(folder)
        self.say = say
        self.warned = False

    def path(self, suffix: str) -> Path:
        return self.folder / f"events-{self.number:03d}.{suffix}"

    @property
    def main(self) -> Path:
        """The file to open first."""
        return self.path("html")

    def write(self, results: Results) -> None:
        from .events_page import render_events_page
        from .report_html import _cleaner

        data = results.as_dict(_cleaner(self.folder))
        texts = {
            "json": json.dumps(data, indent=1) + "\n",
            "md": format_markdown(data),
            "html": render_events_page(data),
        }
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            for suffix, text in texts.items():
                _replace(self.path(suffix), text)
        except OSError as exc:
            if not self.warned:  # the next event tries again
                self.say(f"WARNING: results not written: {exc}")
            self.warned = True


# --- the run --------------------------------------------------------------------------
class _Run:
    def __init__(
        self,
        results: Results,
        files: _Files,
        *,
        launch: Callable[[], Game],
        folder: Path,
        say: Callable[[str], None],
    ) -> None:
        self.results = results
        self.files = files
        self.launch = launch
        self.folder = folder
        self.say = say
        self.game: Game | None = None
        self.since_save = 0
        self.known: set[str] = set()  # errors already written while the game was loading
        self.background: Lines = ()  # what the map writes in the middle of the screen
        self.empty: Any = None  # the image of the screen once the save is loaded
        self.close_failed = False
        self.pointer_from: tuple[int, int] | None = None  # where the player left it, on the screen
        self.told_mouse = False
        self.began = time.monotonic()

    # --- game and save ---
    def open(self) -> None:
        self.say("Starting the game...")
        from .mouse import cursor_position

        self.pointer_from = cursor_position()
        self.game = game = self.launch()
        self.save_loaded()
        self.flush()
        lines = game.errors()
        self.known = {group.signature for group in group_errors(lines)}
        if not self.results.loading_errors:
            from .scenario_run import game_files

            own = mod_errors(lines, [self.folder], game_files())
            self.results.loading_errors = _errors(own)
        self.results.game_version = game.game_version
        game._pointer_rest = event_windows.rest_place(game)
        now = cursor_position()
        if not self.in_game(now):  # in the game, the launch may have put it there
            self.pointer_from = now
        game._log(f"try-events: the pointer was at {now}, and goes back to {self.pointer_from}")
        self.with_mouse(self.rest_pointer)

    def save_loaded(self) -> None:
        self.since_save, self.background, self.empty = 0, (), None

    def in_game(self, place: tuple[int, int]) -> bool:
        """Whether ``place``, on the screen, is in the window of the game."""
        from .mouse import client_size, client_to_screen

        hwnd = self.the_game().hwnd or 0
        left, top = client_to_screen(hwnd, 0, 0)
        right, bottom = client_to_screen(hwnd, *client_size(hwnd))
        return left <= place[0] < right and top <= place[1] < bottom

    def rest_pointer(self) -> None:
        """Put the pointer where it opens nothing over the windows and scrolls no map."""
        game = self.the_game()
        assert game.mouse is not None  # noqa: S101  type narrowing, set in Game.launch
        with game.mouse.borrow(
            "try-events: put the pointer on the date",
            park=event_windows.rest_place(game),
            always_park=True,
        ):
            pass

    def the_game(self) -> Game:
        assert self.game is not None  # noqa: S101  type narrowing, set by open()
        return self.game

    def gone(self) -> bool:
        return self.game is None or self.game.process.poll() is not None

    def flush(self) -> None:
        """Make the game write the errors that it holds back, also if debug.log is silent."""
        self.the_game()._error_probe.flush(_FLUSH_WAIT)

    def close(self) -> None:
        game = self.game
        if game is None:
            return
        self.say("Closing the game and putting your files back...")
        with self.pointer_given_back():
            self.game = None
            self.close_game(game)

    @contextmanager
    def pointer_given_back(self) -> Iterator[None]:
        """Put the pointer where the player had left it, unless the player moves the mouse.

        This is done before the game closes, and checked after: the pointer can also be moved
        by the game or by Windows.
        """
        from . import mouse

        game, place, hooks = self.the_game(), self.pointer_from, None

        def note(text: str) -> None:
            with suppress(Exception):  # a full disk must not keep the game open
                game._log(f"try-events: {text}")

        try:
            if place is not None and game.mouse is not None and not game.mouse.used_since_loan():
                note(f"pointer given back at {mouse.return_cursor(place)}")
                hooks = mouse.MouseHooks()
        except (Exception, KeyboardInterrupt) as exc:  # the game must be closed all the same
            note(f"the pointer was not given back: {exc}")
        began = time.monotonic()
        try:
            yield
        finally:
            try:
                if hooks is not None and place is not None:
                    hooks.close()
                    now = mouse.cursor_position()
                    if now != place and hooks.last_activity <= began:
                        after = mouse.return_cursor(place)
                        note(f"the closing left the pointer at {now}, now at {after}")
            except (Exception, KeyboardInterrupt) as exc:  # the results must be shown all the same
                note(f"the pointer was not checked after the closing: {exc}")

    def close_game(self, game: Game) -> None:
        while True:
            try:
                report = game.close()
            except KeyboardInterrupt:  # Ctrl+C again: a second call finishes the closing
                continue
            except Exception as exc:  # noqa: BLE001 - must not hide the results
                self.close_failed = True
                self.say(f"WARNING: {exc}")
                return
            for anomaly in report.anomalies:
                self.say(f"WARNING: player files: {anomaly}")
            return

    def fresh_save(self) -> None:
        """Go back to the starting save, with a new launch when it cannot be reloaded."""
        if not self.gone():
            try:
                self.with_mouse(self.the_game().reload)
                self.flush()
                self.save_loaded()
                return
            except _End:
                raise
            except Exception as exc:  # noqa: BLE001 - whatever it is, a launch replaces it
                self.say(f"The save was not reloaded ({exc}). Launching the game again.")
        self.close()
        if self.close_failed:
            raise _End("the game could not be closed properly")
        try:
            self.open()
        except _End:
            raise
        except Exception as exc:
            raise _End(f"the game did not start again: {exc}") from exc

    # --- mouse ---
    def with_mouse(self, action: Callable[[], _T]) -> _T:
        """Do ``action``, and again once the player no longer uses the mouse."""
        while True:
            self.heed_pause()
            try:
                return action()
            except Exception as exc:
                # Not isinstance: importing MouseRefused would load the Windows-only modules.
                refusal = getattr(exc, "refusal", None)
                if refusal == "pause":  # also after a click on Load: no new launch then
                    raise _End("Pause was pressed") from exc
                if refusal is None or self.gone() or self.the_game().date is None:
                    raise  # no date: Load was already clicked
            self.wait_for_mouse()

    def heed_pause(self) -> None:
        """End the run if ``Pause`` was pressed since the last loan: the next one forgets it."""
        game = self.the_game()
        assert game.mouse is not None  # noqa: S101  type narrowing, set in Game.launch
        try:
            game.mouse.wait_until_free(0, 0)
        except Exception as exc:
            if getattr(exc, "refusal", None) == "pause":
                raise _End("Pause was pressed") from exc
            raise

    def wait_for_mouse(self) -> None:
        game = self.the_game()
        assert game.mouse is not None  # noqa: S101  it has just refused a loan
        if not self.told_mouse:
            self.told_mouse = True
            self.say(
                "The mouse is in use. The run goes on once it has not moved for "
                f"{MOUSE_REST} s. Press Pause to end it."
            )
        try:
            free = game.mouse.wait_until_free(MOUSE_LIMIT, MOUSE_REST, stop=self.gone)
        except Exception as exc:
            if getattr(exc, "refusal", None) == "pause":
                raise _End("Pause was pressed") from exc
            raise
        if not free and not self.gone():
            raise _End(f"the mouse was in use for {format_duration(MOUSE_LIMIT)}")

    def click(self, game: Game, place: tuple[int, int]) -> None:
        self.with_mouse(lambda: event_windows.click(game, place))

    # --- one event ---
    def clear_screen(self, result: EventResult) -> None:
        """Make sure that nothing on the screen can be taken for a window of the event."""
        game = self.the_game()

        def look() -> EventWindow:
            return event_windows.wait_for(game, lambda seen: not seen.lines, 2, self.background)

        before = look()
        if before.lines and not before:  # a tooltip, if the pointer was moved over the map
            self.with_mouse(self.rest_pointer)
            before = look()
        if self.empty is None and not before:
            self.empty = before.image
        if not before.lines:
            return
        words = " / ".join(before.texts[:3])
        why = f"Text was already in the middle of the screen before this event: {words}."
        self.keep_other(result, why, before)
        if before or event_windows.covers_screen(self.empty, before.image):
            raise _ScreenNotEmpty(f"text was already in the middle of the screen: {words}")
        self.background += before.lines  # written on the map, or a tooltip

    def keep_other(self, result: EventResult, why: str, seen: EventWindow) -> None:
        image = self.keep_image(result, seen, f"other{len(result.other_screens) + 1}")
        result.other_screens.append(OtherScreen(why, image))

    def fire(self, result: EventResult) -> bool:
        """Fire one event and close its windows. Return whether the screen is empty again."""
        game, event = self.the_game(), result.event
        self.clear_screen(result)
        first_error = len(game.errors())
        game.debug_log.read()
        first_line = len(game.debug_log.lines)
        game.run(f"event {event.id}")
        window = event_windows.wait_for(game, bool, _WINDOW_WAIT, self.background)
        if not window:  # it can come late on a slow computer
            self.flush()
            window = event_windows.read_window(game, self.background)
        if window:  # the first reading is kept when the next ones miss a line
            settled = event_windows.read_settled(game, self.background)
            window = window if settled.lines and not settled else settled
        empty = self.follow(result, window)
        self.flush()
        game.debug_log.read()
        result.reply = _reply(game.debug_log.lines[first_line:], event.id)
        lines = game.errors()[first_error:]
        result.errors = _errors(lines, self.known)
        self.conclude(result)
        return empty

    def follow(self, result: EventResult, window: EventWindow) -> bool:
        """Capture and close ``window`` and those that its options open.

        Return whether no window is left. A tooltip of the map can stay: it is too small to be
        a window that was not recognised.
        """
        game, seen = self.the_game(), []
        while window:
            shown = WindowResult(from_click=bool(seen))
            shown.image = self.keep_image(result, window, str(len(result.windows) + 1))
            result.windows.append(shown)
            if window.shows_error_text and _MISSING_NAME not in result.notes:
                result.notes.append(_MISSING_NAME)
            if window.is_death_screen:
                shown.problem = "the played character died"
                return False
            if len(result.windows) >= MAX_WINDOWS:
                shown.problem = f"{MAX_WINDOWS} windows opened one after the other"
                return False
            closing = event_windows.close_window(game, window, seen, self.click, self.background)
            if closing.problem is not None:
                shown.problem = closing.problem
                return False
            shown.closed = True
            seen.append(window)
            window = closing.after
            if window.lines:
                window = event_windows.read_settled(game, self.background)
        large = event_windows.covers_screen(self.empty, window.image)
        if large and not window.lines:  # a window that is leaving, or one without text
            window = event_windows.read_settled(game, self.background)
            large = event_windows.covers_screen(self.empty, window.image)
        if window.lines:
            words = " / ".join(window.texts[:3])
            why = f"Text appeared, but it does not look like an event window: {words}."
            self.keep_other(result, why, window)
            self.background += window.lines
        elif large:
            why = "Something large appeared, but no text was read in it."
            self.keep_other(result, why, window)
        return not large

    def keep_image(self, result: EventResult, window: EventWindow, suffix: str) -> str | None:
        if not self.results.captures:
            return None
        game = self.the_game()
        name = re.sub(r"\W", "_", result.event.id, flags=re.ASCII)[:80]
        place = self.results.events.index(result) + 1
        file = f"captures/{self.files.number:03d}_{place:04d}_{name}_{suffix}.jpg"
        path = self.files.folder / file
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            window.image.save(path, quality=85)
        except OSError as exc:
            result.notes.append(f"The image was not written: {exc.strerror or exc}.")
            return None
        game._record_output(path, "capture")
        return file

    def conclude(self, result: EventResult) -> None:
        """Say what is known of the event, and nothing more."""
        event = result.event
        if result.reply is not None and "not a valid ID" in result.reply:
            result.state, result.reason = NOT_FIRED, "The game does not know this event."
            return
        if result.reply is None and not result.windows and not result.errors:
            result.state = NOT_FIRED
            result.reason = "The game did not answer: nothing shows that this event was fired."
            return
        result.state = FIRED
        if event.hidden and result.windows:
            result.notes.insert(
                0, "This event is hidden: the window was opened by another event that it fired."
            )
        if not event.hidden and not result.windows:
            no_option = any("has no valid options" in text for text, _ in result.errors)
            result.notes.append(
                "No window was seen: the game says that none of its options can be chosen."
                if no_option
                else "No window was seen, although this event is not hidden."
            )
        if event.scope != DEFAULT_SCOPE:
            result.notes.append(
                f"This event expects a scope of type {event.scope}, but the console fires it for "
                "the played character."
            )

    def try_one(self, result: EventResult) -> bool:
        """Try one event, twice if needed. Return whether it could be tried."""
        for last in (False, True):
            if self.gone() or self.since_save >= SAVE_EVERY:
                self.fresh_save()
            result.windows, result.notes, result.errors, result.reply = [], [], [], None
            started = time.monotonic()
            try:
                empty = self.fire(result)
            except (_End, KeyboardInterrupt):
                self.unfinished(result, "The run was stopped during this event.")
                raise
            except Exception as exc:  # noqa: BLE001 - one event must not end the run
                self.since_save = SAVE_EVERY  # nothing is known of the game any more
                if self.gone():
                    self.unfinished(result, "The game closed while this event was tried.")
                    return False
                if last:
                    self.unfinished(result, f"This event could not be tried: {exc}")
                    return False
                continue
            finally:
                result.seconds = time.monotonic() - started
            self.since_save = self.since_save + 1 if empty else SAVE_EVERY
            return True
        raise AssertionError("not reached")  # pragma: no cover

    @staticmethod
    def unfinished(result: EventResult, reason: str) -> None:
        result.state = FIRED if result.windows else NOT_FIRED
        result.reason = reason

    def all_events(self) -> None:
        failures = 0
        todo = [result for result in self.results.events if result.state == NOT_REACHED]
        for number, result in enumerate(todo, 1):
            self.heed_pause()
            failures = 0 if self.try_one(result) else failures + 1
            self.write()
            self.say(f"[{number}/{len(todo)}] {result.event.id}: {_describe(result)}")
            if failures >= MAX_FAILURES:
                raise _End(f"{failures} events in a row could not be tried. {result.reason}")

    def write(self) -> None:
        self.results.seconds = time.monotonic() - self.began
        self.files.write(self.results)


_MISSING_NAME = (
    "The text of a window shows ERROR:[...]. A character that the caller of the event gives is "
    "often missing when the event is fired on its own: this is not always a mistake of the mod."
)


def _describe(result: EventResult) -> str:
    if result.state == NOT_FIRED:
        return f"not fired. {result.reason}"
    count = len(result.windows)
    words = [f"{count} window{'' if count == 1 else 's'}"]
    if any(not window.closed for window in result.windows):
        words.append("not closed")
    if result.errors:
        words.append(f"to check, {sum(times for _, times in result.errors)} error(s) written")
    return ", ".join(words) + (f". {result.reason}" if result.reason else "")


def _errors(lines: Sequence[str], known: set[str] | frozenset[str] = frozenset()) -> list:
    """Different errors of ``lines``, each with its number, without those already ``known``."""
    groups = [group for group in group_errors(lines) if group.signature not in known]
    return [(without_time(group.example), group.count) for group in groups[:_ERRORS_KEPT]]


def _reply(lines: Sequence[str], identifier: str) -> str | None:
    """What the console answered to ``event <identifier>``, or None."""
    sent = re.compile(rf"Running console command: event {re.escape(identifier)}\s*$")
    answering = False
    for line in lines:
        if "Running console command: " in line:
            answering = sent.search(line) is not None
        elif answering and identifier in line and (found := re.search(r"\]: (.*)$", line)):
            text = found[1].removeprefix("console_success: ").strip()
            if text.startswith((f"Fired Event: {identifier}", f"Event {identifier} not a valid")):
                return text
    return None


# --- what is fired ----------------------------------------------------------------------
def choose_events(found: ModEvents, only: Sequence[str]) -> list[ModEvent]:
    """The events to fire, each identifier once, limited to the names of ``only``."""
    events = list({event.id: event for event in reversed(found.events)}.values())[::-1]
    if not only:
        return events
    return [event for event in events if event.id in only or event.id.partition(".")[0] in only]


def _results_of(events: list[ModEvent], found: ModEvents, folder: Path) -> list[EventResult]:
    titles, places = read_titles(folder, events), found.duplicates()
    results = []
    for event in events:
        result = EventResult(event, titles.get(event.id))
        if not event.usable:
            result.state = NOT_FIRED
            result.reason = "An identifier must be a namespace, a dot, and a number."
        if event.id in places:
            where = ", ".join(f"{one.file}:{one.line}" for one in places[event.id])
            result.file_note = f"This event is defined more than once: {where}."
        results.append(result)
    return results


def try_events(
    mod: str,
    save: str,
    *,
    only: Sequence[str] = (),
    always_load: Sequence[str] = (),
    captures: bool = True,
    output: str | Path = DEFAULT_OUTPUT,
    options: Sequence[str] = (),
    user_dir: str | Path | None = None,
    console_scancode: int = DEFAULT_CONSOLE_SCANCODE,
    wait: float = DEFAULT_WAIT,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    """Fire every event of ``mod`` once and write what happened in ``output``.

    Returns ``0`` when the run went to its end, whatever the errors written by the game, ``1``
    when it stopped before, ``2`` when something was refused and nothing was launched, ``3``
    when the game was still in use after ``wait`` seconds, or ``130`` after Ctrl+C. The game is
    closed and the player files are restored in every case.
    """
    from .game import (
        Game,
        GameBusy,
        PilotError,
        _check_start,
        detect_ocr_language,
        find_exe,
        game_turn,
        launch_user_dir,
        refuse_leftovers,
    )

    out = sys.stdout if out is None else out
    err = sys.stderr if err is None else err

    def say(line: str) -> None:
        out.write(f"{line}\n")
        out.flush()

    def refuse(reason: object) -> int:
        err.write(f"error: {reason}\nThe game was not launched.\n")
        return EXIT_REFUSED

    if missing := missing_screen_modules():
        return refuse(
            f"try-events finds and closes the windows with {', '.join(missing)}: {SCREEN_INSTALL}"
        )
    root = Path(output).resolve()
    try:
        user_folder, _ = launch_user_dir(user_dir, options)
        descriptor = normalize_descriptor(mod)
        mods = tuple(dict.fromkeys([*map(normalize_descriptor, always_load), descriptor]))
        folders = {name: mod_dir(user_folder, name) for name in mods}
        folder = folders[descriptor]
        found = read_events(folder)
        find_exe()
        refuse_leftovers(user_folder)
        _check_start(save, root, user_folder)
    except (PilotError, ModDescriptorError, ValueError, OSError) as exc:
        return refuse(exc)
    if any(one.resolve() in (root, *root.parents) for one in folders.values()):
        return refuse("the output folder is inside a mod: nothing is written there")
    if detect_ocr_language(user_folder) != "en":
        return refuse(
            "try-events reloads the save through the menus, which needs the game in English"
        )
    events = choose_events(found, only)
    for name in only:
        if not any(name in (event.id, event.id.partition(".")[0]) for event in found.events):
            return refuse(f"--only {name}: no event of the mod has this identifier or namespace")
    results = Results(
        mod=descriptor,
        save=Path(save).name,
        game_version=None,
        started_at=datetime.now().astimezone(),
        captures=captures,
        events=_results_of(events, found, folder),
        file_problems=[f"{problem.file}: {problem.message}" for problem in found.problems],
    )
    for problem in results.file_problems:
        err.write(f"warning: {problem}; its events may be missing\n")
    todo = results.count(NOT_REACHED)
    if not todo:
        return refuse("no event to fire in the mod")
    say(
        f"{todo} event{'' if todo == 1 else 's'} to fire: about "
        f"{format_duration(todo * _SECONDS_PER_EVENT)} once the game is loaded "
        f"({_SECONDS_PER_EVENT} s per event, measured on one mod and one computer)."
    )
    say(
        "The mouse is borrowed for a moment to close each window: leave the computer alone. "
        "Press Pause or Ctrl+C to stop; the results are kept."
    )
    try:
        # Until the end: the game may have to be launched again.
        turn = game_turn(
            f"puppetking try-events (save {results.save})",
            wait=wait,
            user_dir=user_dir,
            options=options,
        )
    except GameBusy as exc:
        err.write(f"{exc}\n")
        return EXIT_BUSY
    except PilotError as exc:
        return refuse(exc)
    except KeyboardInterrupt:
        say("Interrupted while waiting: the game was not launched.")
        return EXIT_INTERRUPTED

    def launch() -> Game:
        return Game.launch(
            save,
            output=root,
            mods=mods,
            options=tuple(options),
            user_dir=user_dir,
            console_scancode=console_scancode,
        )

    files = _Files(root, say)
    run = _Run(results, files, launch=launch, folder=folder, say=say)
    interrupted = False
    try:
        try:
            run.open()
            run.all_events()
            results.complete = True
        except _End as exc:
            results.stopped = f"The run stopped: {exc}."
        except KeyboardInterrupt:
            interrupted = True
            results.stopped = "The run was stopped with Ctrl+C."
        except Exception as exc:  # noqa: BLE001 - the results so far are worth more
            results.stopped = f"The run stopped on an error: {exc}"
        finally:
            run.close()
    finally:
        turn.release()
    if results.stopped:
        say(results.stopped)
    if results.count(NOT_REACHED) < todo:
        run.write()
        say(_summary(results))
        say(f"Results: {files.main}")
    if interrupted:
        return EXIT_INTERRUPTED
    return 0 if results.complete and not run.close_failed else EXIT_STOPPED


def _summary(results: Results) -> str:
    windows = sum(len(result.windows) for result in results.events)
    words = [
        f"{results.count(FIRED)} of {len(results.events)} events fired",
        f"{windows} window{'' if windows == 1 else 's'}",
        f"{sum(result.to_check for result in results.events)} to check",
    ]
    if count := results.count(NOT_FIRED):
        words.append(f"{count} not fired")
    if count := results.count(NOT_REACHED):
        words.append(f"{count} not reached")
    return ", ".join(words) + "."


def add_command(subparsers: argparse._SubParsersAction) -> argparse.ArgumentParser:
    """Add ``try-events`` to the main parser, and return its own parser."""
    parser = subparsers.add_parser(
        "try-events",
        help="Fire every event of a mod in the game and keep an image of each window",
        description=(
            "Launch the game, fire each event of a mod once, keep an image of each window that "
            "opens, and close it. It does not say whether an event is good or broken: an event "
            "fired on its own misses what its caller would give. Borrows the mouse for a moment "
            "to close each window. Exit code: 0 when the run went to its end, 1 when it stopped "
            "before, 2 when refused, 3 when the game was still in use, 130 after Ctrl+C."
        ),
    )
    parser.add_argument(
        "--mod", required=True, metavar="mod/NAME.mod", help="mod whose events are fired"
    )
    parser.add_argument(
        "--save",
        required=True,
        metavar="NAME",
        help="throwaway save to load, without .ck3, with a played character",
    )
    parser.add_argument(
        "--only",
        action="append",
        default=[],
        metavar="NAME",
        help="only this event, or the events of this namespace (repeat for several)",
    )
    parser.add_argument(
        "--always-load",
        action="append",
        default=[],
        metavar="mod/NAME.mod",
        help="other mod to load, that this one needs (repeat for several)",
    )
    parser.add_argument("--no-captures", action="store_true", help="keep no image of the windows")
    parser.add_argument(
        "--output",
        default=DEFAULT_OUTPUT,
        metavar="FOLDER",
        help=f"folder for the images and the results (default: {DEFAULT_OUTPUT})",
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
    return try_events(
        args.mod,
        args.save,
        only=args.only,
        always_load=args.always_load,
        captures=not args.no_captures,
        output=args.output,
        options=args.option,
        user_dir=args.user_dir,
        console_scancode=args.console_scancode,
        wait=args.wait,
    )
