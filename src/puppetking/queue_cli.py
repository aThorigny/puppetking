"""The ``queue`` command: who has the game, who waits, and the reservation of the player."""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from collections.abc import Callable
from typing import TextIO

from . import game_queue
from .estimate import format_duration
from .restore_lock import LockBusy

EXIT_FAILED = 1
_POLL_SECONDS = 2.0


def _minutes(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        value = math.nan
    longest = game_queue.LONGEST_RESERVATION / 60
    if not 0 < value <= longest:
        raise argparse.ArgumentTypeError(f"expected minutes, up to {longest:.0f}, got {text!r}")
    return value


def add_command(subparsers: argparse._SubParsersAction) -> None:
    """Add ``queue`` to the main parser."""
    parser = subparsers.add_parser(
        "queue",
        help="Show which program has the game and which ones wait, or reserve it for you",
        description=(
            "Programs that use Puppet King on this computer take the game one after the other. "
            "Without an action, show who has it and who waits. Never launches or closes the game."
        ),
    )
    parser.add_argument("--json", action="store_true", help="show the queue as JSON")
    actions = parser.add_subparsers(dest="action", metavar="ACTION", title="actions")
    reserve = actions.add_parser(
        "reserve",
        help="keep the game for you: no program starts it until you release it",
        description=(
            "Keep the game for you. The program that has it now finishes, and no other one "
            "starts. Start the game as usual once it is free."
        ),
    )
    reserve.add_argument(
        "--minutes",
        type=_minutes,
        default=game_queue.DEFAULT_RESERVATION / 60,
        metavar="N",
        help="end the reservation after N minutes if you do not release it (default: %(default)g)",
    )
    reserve.add_argument("--wait", action="store_true", help="return only once the game is free")
    actions.add_parser("release", help="end your reservation")
    first = actions.add_parser("first", help="let a waiting program go next")
    first.add_argument("id", type=int, metavar="NUMBER", help="its number in the queue")


def queue_lines(queue: game_queue.Queue) -> list[str]:
    """Return the queue as text."""
    now = time.time()
    playing, reserved = queue.playing, queue.reserved
    if playing is not None:
        lines = [f"The game is {game_queue.describe(playing)}."]
        if playing.process is not None and playing.process.is_alive():
            lines[0] += f" (process {playing.process.pid})"
    elif queue.other_game:
        lines = [f"The game is {game_queue.OPENED_BY_PLAYER}."]
    elif reserved is not None:
        lines = ["No game is open."]
    else:
        lines = ["The game is free." if not queue.waiting else "No game is open."]
    if reserved is not None:
        lines.append(
            f"It is {game_queue.describe(reserved)}. "
            "To end it: python -m puppetking queue release"
        )
    if queue.waiting:
        lines.append("Waiting, in this order:")
    for entry in queue.waiting:
        usual = "" if entry.expected is None else (
            f", needs {'at least' if entry.at_least else 'about'} {format_duration(entry.expected)}"
        )
        silent = entry.is_silent(now)
        note = ", gives no sign of life: the next one passes it" if silent else ""
        lines.append(
            f"  {entry.id}: {entry.what}, for {format_duration(now - entry.since)}{usual}{note}"
        )
    return lines


def _wait_until_free(
    look: Callable[[], game_queue.Queue],
    being_put_back: Callable[[], str | None],
    say: Callable[[str], None],
) -> None:
    told = None
    while True:
        queue = look()
        playing = queue.playing
        free = playing is None and not queue.other_game
        files = being_put_back() if free else None
        if free and files is None:
            say("The game is yours.")
            return
        news = (None if playing is None else playing.id, files)
        if told != news:
            say(f"The game is {files}." if files else queue_lines(queue)[0])
            told = news
        time.sleep(_POLL_SECONDS)


def run_command(
    args: argparse.Namespace, out: TextIO | None = None, err: TextIO | None = None
) -> int:
    """Run the command; return ``0``, ``1`` when it failed, or ``130`` after Ctrl+C."""
    from .game import PilotError, being_put_back, is_another_game_running, is_game_running

    out = sys.stdout if out is None else out
    err = sys.stderr if err is None else err

    def say(line: str) -> None:
        out.write(f"{line}\n")
        out.flush()

    def look() -> game_queue.Queue:
        return game_queue.read(is_game_running, is_another_game_running)

    try:
        if args.action == "reserve":
            entry = game_queue.reserve(args.minutes * 60)
            say(f"The game is {game_queue.describe(entry)}: no program starts it before.")
            if args.wait:
                _wait_until_free(look, being_put_back, say)
            else:
                say(queue_lines(look())[0])
            say("To end it sooner: python -m puppetking queue release")
        elif args.action == "release":
            found = game_queue.release_reservation()
            say("Reservation ended." if found else "There was no reservation.")
        elif args.action == "first":
            entry = game_queue.move_first(args.id)
            if entry is None:
                err.write(f"No waiting program has the number {args.id}.\n")
                return EXIT_FAILED
            say(f"{entry.what} goes next.")
        elif args.json:
            say(json.dumps(look().to_dict(), indent=1))
        else:
            for line in queue_lines(look()):
                say(line)
    except KeyboardInterrupt:
        if args.action == "reserve":
            say("The reservation stays. To end it: python -m puppetking queue release")
        return 130
    except (PilotError, OSError, LockBusy) as exc:
        err.write(f"error: {exc}\n")
        return EXIT_FAILED
    return 0
