"""End-to-end tests against the real game (issue #29).

Skipped unless ``--run-game`` is passed; never run in CI. Run them on a throwaway,
non-Ironman save with a played character only::

    python -m pytest tests/test_game_live.py --run-game --ck3-save NAME -v

The steps are those of ``python -m puppetking selfcheck``: ``puppetking.selfcheck.STEPS``
is the only list. A few longer checks, for the maintainers, come between them and the
closing of the game. Everything goes through the ``game`` fixture of the package's pytest
plugin, so the plugin is checked in the real game too: the game is launched once and the
tests run in file order, each one picking up the game where the previous one left it.

The reload step borrows the mouse and needs the screen extra and the game in English.

Everything lands in the ``--ck3-output`` folder: saves, ``pilot_log.txt``,
``captures/`` and ``live-facts-<timestamp>.json`` (the versions and timings to copy
into ``docs/measured-facts.md``).
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from puppetking import Game, save_date
from puppetking.dates import add_days, to_days
from puppetking.game import launch_user_dir
from puppetking.keys import user32
from puppetking.selfcheck import NOT_TRIED, PASSED, STEPS, TICK, SelfCheck, Step, versions

pytestmark = pytest.mark.game

# Sample effect file shipped in examples/run/ (#49): gives 100 gold to the played
# character. Copy it to <CK3 user directory>\run\ before the run.
RUN_FILE = "puppetking_sample.txt"


# --- helpers -------------------------------------------------------------------------


def _console_lines(game: Game, command: str) -> list[int]:
    """Indexes of the ``Running console command: <command>`` lines in ``debug.log``."""
    rx = re.compile(r"Running console command: " + re.escape(command) + r"\s*$")
    game.debug_log.read()
    return [i for i, line in enumerate(game.debug_log.lines) if rx.search(line)]


class Session:
    """The steps tried so far, plus what the module needs to check after the game closes."""

    def __init__(self, check: SelfCheck, foreground: int, facts: dict[str, Any]):
        self.check = check
        self.foreground = foreground
        self.facts = facts
        self.saves: list[Path] = []

    @property
    def game(self) -> Game:
        if self.check.game is None:
            pytest.skip("the game did not start")
        return self.check.game

    def attempt(self, step: Step) -> None:
        outcome = self.check.attempt(step)
        self.facts["steps"][step.key] = {
            "state": outcome.state,
            "detail": outcome.detail,
            "seconds": round(outcome.seconds, 1),
        }

    def timed(self, key: str, start: float) -> None:
        self.facts.setdefault("timings_s", {})[key] = round(time.monotonic() - start, 1)


@pytest.fixture(scope="module")
def session(
    request: pytest.FixtureRequest,
    ck3_save: str,
    ck3_output: Path,
    ck3_user_dir: Path | None,
    ck3_options: tuple[str, ...],
) -> Iterator[Session]:
    """Try the first step: note the player files, then launch the game through the plugin."""
    user_dir, _ = launch_user_dir(ck3_user_dir, ck3_options)
    facts: dict[str, Any] = {
        **versions(),
        "save": ck3_save,
        "started": time.strftime("%Y-%m-%d %H:%M:%S"),
        "steps": {},
    }
    check = SelfCheck(
        ck3_save,
        ck3_output,
        user_dir=user_dir,
        launch=lambda: request.getfixturevalue("game"),  # launched once for the whole run
    )
    sess = Session(check, user32.GetForegroundWindow(), facts)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    try:
        sess.attempt(STEPS[0])
        facts["foreground_after_launch"] = user32.GetForegroundWindow() == sess.foreground
        yield sess
    finally:
        check.ensure_closed()  # already done by the last tests when they ran
        check.output.mkdir(parents=True, exist_ok=True)
        (check.output / f"live-facts-{stamp}.json").write_text(
            json.dumps(facts, indent=2, default=str), encoding="utf-8"
        )


def _check_step(session: Session, step: Step) -> None:
    if step.key not in session.check.outcomes:
        session.attempt(step)
    outcome = session.check.outcomes[step.key]
    if outcome.state == NOT_TRIED:
        pytest.skip(outcome.detail)
    assert outcome.state == PASSED, outcome.detail


def _steps(*, closing: bool) -> list[Any]:
    return [pytest.param(step, id=step.key) for step in STEPS if step.closing is closing]


# --- tests, in the order they run ----------------------------------------------------


@pytest.mark.parametrize("step", _steps(closing=False))
def test_step(session: Session, step: Step) -> None:
    _check_step(session, step)


def test_focus_came_back_after_launch(session: Session) -> None:
    assert session.game
    assert session.facts["foreground_after_launch"], "the game kept the focus after launch"


def test_same_command_twice(session: Session) -> None:
    """A repeated command is confirmed through debug.log and runs again."""
    game = session.game
    before = len(_console_lines(game, TICK))
    for _ in range(2):
        game.advance(1)
        reply = game.response(TICK)
        assert reply == "Game ticked 1 days."
    sent = [entry[1] for entry in game.history if not entry.probe]  # skip separators and probes
    assert sent[-2:] == [TICK, TICK]
    assert len(_console_lines(game, TICK)) == before + 2


def test_long_advance_then_save(session: Session) -> None:
    game = session.game
    assert game.date is not None
    expected_long = add_days(game.date, 300)
    start = time.monotonic()
    game.advance(300)
    session.timed("advance_300_days", start)
    assert game.date == expected_long
    saved_long = game.save("pk_live_after_advance_300")
    session.saves.append(saved_long)
    assert saved_long.is_file()
    assert saved_long.parent == session.check.output
    written_long = save_date(saved_long)
    assert written_long is not None
    assert to_days(written_long) == to_days(expected_long)
    assert game.date == written_long

    expected_short = add_days(game.date, 10)
    game.advance(10)
    assert game.date == expected_short
    saved_short = game.save("pk_live_after_advance_10")
    session.saves.append(saved_short)
    assert saved_short.is_file()
    assert saved_short.parent == session.check.output
    written_short = save_date(saved_short)
    assert written_short is not None
    assert to_days(written_short) == to_days(expected_short)
    assert game.date == written_short


def test_run_file_effect(session: Session) -> None:
    """The sample run/ file from #49: its effect is checked by eye on two captures."""
    run_file = session.check.user_dir / "run" / RUN_FILE
    if not run_file.is_file():
        pytest.skip(f"copy examples/run/{RUN_FILE} to {run_file.parent} first")
    game = session.game
    screen = game.screen
    assert screen is not None
    captures = session.check.output / "captures"
    captures.mkdir(parents=True, exist_ok=True)
    screen.capture().save(captures / "before_run_file.png")
    session.saves.append(game.save("pk_live_before_run_file"))
    command = f"run {RUN_FILE}"
    game.run(command)
    reply = game.response(command)
    session.facts["reply_run_file"] = reply
    time.sleep(1)
    screen.capture().save(captures / "after_run_file.png")
    session.saves.append(game.save("pk_live_after_run_file"))
    assert game.process.poll() is None


@pytest.mark.parametrize("step", _steps(closing=True))
def test_closing_step(session: Session, step: Step) -> None:
    _check_step(session, step)


def test_saves_are_in_the_output_folder_only(session: Session) -> None:
    session.facts["foreground_after_close"] = user32.GetForegroundWindow() == session.foreground
    for saved in session.saves:
        assert saved.is_file()
        assert not (session.check.user_dir / "save games" / saved.name).exists()
