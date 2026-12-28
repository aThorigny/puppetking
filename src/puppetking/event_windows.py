"""Read the event window on the screen, and close it without knowing its options.

Measured facts (24 and 25 December 2026, CK3 1.21.2, English UI, 1366x768 window):
- No key closes an event window. A click on one of its options does.
- The options are centered left of the middle of the screen, and the last one is always at the
  same height. A letter has its option in the middle.
- Clicking by place, the lowest option first, captured and closed 20 windows out of 21 of a
  published mod. In the one left, the same menu was still there after five clicks.
- The places are the same in full screen at 1920x1080. All 88 windows had a line in the upper
  part and one at a place of the options. A name on the map did not.
- With the pointer on the date, the tooltip opens just above it, away from the windows.

Another window size or interface scale was not measured [?].
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .game import Game

__all__ = [
    "MAX_CLICKS",
    "Closing",
    "EventWindow",
    "click",
    "close_window",
    "covers_screen",
    "option_places",
    "read_settled",
    "read_window",
    "rest_place",
    "same_window",
    "wait_for",
]

Box = tuple[int, int, int, int]
Lines = tuple[tuple[str, Box], ...]

MAX_CLICKS = 3
"""Clicks tried in one window: a refused option leaves it as it was."""
_AFTER_CLICK = 1.5  # seconds for a window to leave the screen
_NEXT_WINDOW = 1.0  # seconds for another one to open once the screen is empty
_SETTLE = 0.6  # a window appears and leaves little by little
_POLL = 0.2
_MIDDLE = 0.45  # of the height: the title is above, the options are below
_TITLES = ((-0.4, 0.272), (-0.465, 0.32), (-0.097, 0.358))
"""Where the title, the first line below it, and the first line of a letter start: the left edge
from the middle of the screen, and the center from the top, in heights of the screen [T]."""
_COVERED = 0.25  # of the middle of the screen: 0.51 for a letter, 0.12 for a tooltip [T]
_DEATH = "You may continue playing as"  # shown after the death of the played character [T]


@dataclass(frozen=True)
class EventWindow:
    """What the middle of the screen shows. It is true when that looks like an event window.

    A name on the map or a tooltip gives ``lines`` too, but no window.
    """

    image: Any
    lines: Lines = ()

    def __bool__(self) -> bool:
        if self.is_death_screen:
            return True
        above = any(box[1] < _MIDDLE * self.image.size[1] for _, box in self.lines)
        return (above and bool(self.option_lines())) or self.has_title()

    def has_title(self) -> bool:
        """Whether a line starts where windows do: an option such as "..." is not always read."""
        if not self.lines:
            return False
        width, height = self.image.size
        return any(
            abs((x - width / 2) / height - left) < 0.015 and abs((y + h / 2) / height - top) < 0.015
            for _, (x, y, _, h) in self.lines
            for left, top in _TITLES
        )

    def option_lines(self) -> list[tuple[int, int]]:
        """Centers of the lines where the game puts options, from top to bottom."""
        if not self.lines:
            return []
        width, height = self.image.size
        found = []
        for _, (x, y, w, h) in self.lines:
            at = (round(x + w / 2), round(y + h / 2))
            near = min(abs(at[0] - place) for place in _option_columns(width, height))
            if at[1] > _MIDDLE * height and near < 0.025 * height:
                found.append(at)
        return found

    @property
    def texts(self) -> list[str]:
        return [text for text, _ in self.lines]

    @property
    def is_death_screen(self) -> bool:
        from .screen import text_matches

        return any(text_matches(text, _DEATH) for text in self.texts)

    @property
    def shows_error_text(self) -> bool:
        """Whether the game wrote ``ERROR:[...]`` instead of a name."""
        return any("ERROR:" in text.replace(" ", "") for text in self.texts)


@dataclass(frozen=True)
class Closing:
    """What the clicks gave. ``problem`` is ``None`` when the window left the screen."""

    problem: str | None = None
    after: EventWindow = field(default_factory=lambda: EventWindow(None))


def _option_columns(width: int, height: int) -> tuple[float, float]:
    """The center of the options, in most windows and in a letter."""
    return width / 2 - 0.242 * height, width / 2


def _middle(image: Any) -> Box:
    """Where the windows are read: left, top, right, and bottom."""
    width, height = image.size
    return (
        width // 2 - round(height * 0.52),
        round(height * 0.21),
        width // 2 + round(height * 0.52),
        round(height * 0.79),
    )


def covers_screen(empty: Any, image: Any) -> bool:
    """Whether something as large as a window is in ``image`` and was not in ``empty``.

    It does not depend on the text: a window that is not recognised is seen all the same, and a
    tooltip is too small. A map that scrolled also counts.
    """
    from PIL import Image, ImageChops

    if empty.size != image.size:
        return True
    small = [
        one.convert("RGB").crop(_middle(one)).resize((104, 58), Image.Resampling.BOX)
        for one in (empty, image)
    ]
    red, green, blue = ImageChops.difference(*small).split()
    largest = ImageChops.lighter(ImageChops.lighter(red, green), blue)
    return sum(largest.histogram()[21:]) > _COVERED * 104 * 58


def read_window(game: Game, background: Lines = ()) -> EventWindow:
    """Capture the game and read the middle of the screen, from top to bottom.

    ``background`` is what was already there, such as names on the map: it is left out.
    """
    from .screen import text_matches

    assert game.screen is not None  # noqa: S101  type narrowing, set in Game.launch
    image = game.screen.capture()
    height = image.size[1]
    zone = _middle(image)
    found = [(text.strip(), box) for text, box in game.screen.positions(zone=zone, image=image)]
    found = [(text, box) for text, box in found if sum(map(str.isalnum, text)) >= 3]

    def known(text: str, box: Box) -> bool:
        return any(
            abs(box[0] - old[0]) + abs(box[1] - old[1]) < 0.02 * height
            and (
                text_matches(text, words)  # a short name is not read twice in the same way
                or abs(box[2] - old[2]) + abs(box[3] - old[3]) < 0.01 * height
            )
            for words, old in background
        )

    found = [(text, box) for text, box in found if not known(text, box)]
    return EventWindow(image, tuple(sorted(found, key=lambda item: item[1][1])))


def wait_for(
    game: Game,
    wanted: Callable[[EventWindow], bool],
    seconds: float,
    background: Lines = (),
) -> EventWindow:
    """Read again until ``wanted(window)`` is true, and return the last window read.

    The last image is always taken after ``seconds``: reading one can take longer than that.
    """
    deadline = time.monotonic() + seconds
    while True:
        began = time.monotonic()
        window = read_window(game, background)
        if wanted(window) or began >= deadline:
            return window
        time.sleep(_POLL)


def read_settled(game: Game, background: Lines = ()) -> EventWindow:
    """Read the screen once a window that is appearing or leaving had time to finish.

    Text that does not look like a window is read twice more: one line can be missed once.
    """
    for _ in range(3):
        time.sleep(_SETTLE)
        window = read_window(game, background)
        if window or not window.lines:
            break
    return window


def same_window(before: EventWindow, after: EventWindow) -> bool:
    """Whether at least half of the lines of ``before`` can still be read in ``after``.

    The title is not enough: the next window of an event often has the same one.
    """
    from .screen import text_matches

    kept = sum(any(text_matches(new, old) for new in after.texts) for old in before.texts)
    return bool(before) and 2 * kept >= len(before.lines)


def option_places(window: EventWindow) -> list[tuple[int, int]]:
    """Where to click, the lowest option first.

    The two usual places come last: they serve when the text of the option was not read.
    """
    width, height = window.image.size
    left, middle = _option_columns(width, height)
    found = sorted(window.option_lines(), key=lambda at: -at[1])
    usual = [(round(left), round(0.725 * height)), (round(middle), round(0.685 * height))]
    return found + [
        at for at in usual if all(abs(at[0] - x) + abs(at[1] - y) > 0.03 * height for x, y in found)
    ]


def rest_place(game: Game) -> tuple[int, int]:
    """On the date, at the bottom right: where the pointer waits while the screen is read.

    Over the map, a tooltip can open where the windows are read. Out of the game, on another
    screen, the map scrolls by itself. Here the tooltip opens away from the windows.
    """
    from .mouse import client_size

    width, height = client_size(game.hwnd or 0)
    return round(width - 0.287 * height), round(0.978 * height)


def click(game: Game, place: tuple[int, int]) -> None:
    assert game.mouse is not None  # noqa: S101  type narrowing, set in Game.launch
    with game.mouse.borrow(
        "try-events: click an option", max_duration=3, park=rest_place(game), always_park=True
    ) as loan:
        loan.click(*place)


def _after_click(game: Game, window: EventWindow, background: Lines) -> tuple[bool, EventWindow]:
    """Whether ``window`` left the screen at some point, and what is on it now."""
    deadline = time.monotonic() + _AFTER_CLICK
    left = False
    while True:
        began = time.monotonic()
        now = read_window(game, background)
        if not same_window(window, now):  # not "not now": one line can be missed once
            if now:  # half of a window that is leaving reads like another one
                now = read_settled(game, background)
            if now:
                return True, now
            if not left:
                left, deadline = True, time.monotonic() + _NEXT_WINDOW
        elif left:
            return True, now
        if began >= deadline:
            return left, now
        time.sleep(_POLL)


def close_window(
    game: Game,
    window: EventWindow,
    earlier: Sequence[EventWindow] = (),
    click: Callable[[Game, tuple[int, int]], None] = click,
    background: Lines = (),
) -> Closing:
    """Click the options of ``window`` until it leaves the screen.

    ``earlier`` are the windows already closed for the same event: one of them coming back is a
    menu that would go round for ever. Stops then, and after ``MAX_CLICKS`` clicks.
    """
    clicks = 0
    for place in option_places(window)[:MAX_CLICKS]:
        click(game, place)
        clicks += 1
        left, now = _after_click(game, window, background)
        if left:
            if now and any(same_window(old, now) for old in (*earlier, window)):
                return Closing("it came back after a click", now)
            return Closing(None, now)
    return Closing(f"it was still there after {clicks} click{'' if clicks == 1 else 's'}", window)
