"""Run the steps and checks of a no-code scenario in a running game.

:func:`run_scenario` only calls the public actions of :class:`~puppetking.Game` and
reads the saves it collects. A failed check does not stop the scenario: a game run is
long, so every wrong value is reported at the end. A failed step does stop it, because
the next steps rely on it.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .debug_log import LogSilent
from .mods import ModDescriptorError, mod_dir, mod_errors
from .save import Save
from .save_errors import SaveError
from .save_views import find_character_block
from .scenario import PLAYER, SKILLS, Expectation, Scenario, Step
from .soft_check import SoftCheck, SoftCheckError

if TYPE_CHECKING:
    from .game import Game

__all__ = ["ScenarioFailed", "ScenarioResult", "StepResult", "run_scenario"]

_DECIMAL_NOISE = 1e-6  # the game writes 5 decimals
SCREEN_TIMEOUT = 10.0
_MAX_ACTUAL = 500
_MAX_LOG_LINES = 5
_SILENT = "could not be checked: debug.log is silent"


def game_files() -> Path | None:
    """The ``game`` folder of the installation, or ``None`` when it is not found."""
    with suppress(Exception):  # only makes the check stricter
        from .game import find_exe

        folder = find_exe().parent.parent / "game"
        return folder if folder.is_dir() else None
    return None


class ScenarioFailed(AssertionError):
    """Raised by :meth:`ScenarioResult.raise_if_failed`."""


class _Unreadable(Exception):
    """A value that a check needs could not be read; the message says why."""


class _NoReply(_Unreadable):
    """``debug.log`` is silent, so no console reply can be checked."""


@dataclass(frozen=True)
class StepResult:
    """Outcome of one step: ``passed``, ``failed`` (its checks), ``error`` or ``skipped``."""

    title: str
    line: int
    status: str
    seconds: float = 0.0
    message: str | None = None


@dataclass
class ScenarioResult:
    """What happened in a scenario. ``checks`` counts all its checks that ran."""

    scenario: Scenario
    steps: list[StepResult] = field(default_factory=list)
    saves: dict[str, Path] = field(default_factory=dict)
    checks: int = 0
    failure: str | None = None

    @property
    def ok(self) -> bool:
        return self.failure is None

    def raise_if_failed(self) -> None:
        """Raise :class:`ScenarioFailed` listing the failed step and checks, if any."""
        if self.failure is not None:
            raise ScenarioFailed(self.failure)


class _FileChecks(SoftCheck):
    """Soft checks whose failures point to a line of the scenario file."""

    def __init__(self, file_name: str) -> None:
        super().__init__()
        self._file_name = file_name
        self.line = 0

    def _check(
        self,
        method: str,
        label: str | None,
        expected_text: str,
        actual: object,
        predicate: Callable[[], object],
    ) -> bool:
        ok = super()._check(method, label, expected_text, actual, predicate)
        if not ok:
            failure = replace(self._failures[-1], file=self._file_name, line=self.line)
            self._failures[-1] = failure
        return ok

    def unreadable(self, label: str, reason: str, expected: str = "expected a value") -> None:
        """Record a check that failed because its value could not be read."""
        self._check("unreadable", label, expected, None, lambda: False)
        self._failures[-1] = replace(self._failures[-1], actual=_shorten(reason))


def _shorten(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= _MAX_ACTUAL else text[: _MAX_ACTUAL - 1] + "…"


def _explain(exc: Exception) -> str:
    return str(exc) or type(exc).__name__


# --- actions -----------------------------------------------------------------
class _Run:
    def __init__(
        self,
        game: Game,
        scenario: Scenario,
        save_prefix: str,
        earlier_errors: Sequence[str] | None = None,
    ) -> None:
        self.game = game
        self.scenario = scenario
        self.save_prefix = save_prefix
        self.checks = _FileChecks(scenario.path.name)
        self.result = ScenarioResult(scenario)
        self.errors_before = len(game.errors())
        self.earlier_errors = earlier_errors
        self.mod_errors_reported: list[str] = []  # by the last no_mod_errors check
        self.reply: str | None = None

    def act(self, step: Step) -> None:
        game = self.game
        wait = {} if step.timeout is None else {"timeout": step.timeout}
        if step.action == "run":
            game.run(step.value, **wait)
        elif step.action == "advance":
            game.advance(step.value, **wait)
        elif step.action == "advance_to":
            game.advance_to(step.value, **wait)
        elif step.action == "wait_for_text":
            game.expect_text(step.value, within_days=step.within_days, step_days=step.every_days)
        elif step.action == "save":
            path = game.save(f"{self.save_prefix}{step.value}", **wait)
            self.result.saves[step.value] = Path(path)
        elif step.action == "shortcut":
            game.shortcut(step.value)
        elif step.action == "reload":
            game.reload(**wait)

    # --- checks --------------------------------------------------------------
    def check(self, step: Step) -> None:
        saves: dict[str, Save] = {}
        self.reply = None
        try:
            for item in step.expect:
                self.checks.line = item.line
                try:
                    self._check_one(step, item, saves)
                except _NoReply as exc:
                    self.checks.unreadable(item.label, _explain(exc), _SILENT)
                except (_Unreadable, SaveError, OSError) as exc:
                    self.checks.unreadable(item.label, _explain(exc))
        finally:
            for save in saves.values():
                save.__exit__(None, None, None)  # free the memory of the save

    def _check_one(self, step: Step, item: Expectation, saves: dict[str, Save]) -> None:
        if item.kind == "value":
            self._check_value(item, saves)
        elif item.kind in ("reply_contains", "reply_equals"):
            reply = self._reply(step)
            if item.kind == "reply_equals":
                self.checks.equal(reply, item.text, item.label)
            else:
                self.checks.contains(reply, item.text, item.label)
        elif item.kind == "screen_contains":
            self._check_screen(item)
        else:
            self._check_log(item)

    def _reply(self, step: Step) -> str:
        if self.reply is None:
            try:
                self.reply = self.game.response(step.value)
            except LogSilent as exc:
                raise _NoReply("no reply; launch the game again to read console replies") from exc
            except Exception as exc:
                raise _Unreadable(f"no reply ({_explain(exc)})") from exc
        return self.reply

    def _check_screen(self, item: Expectation) -> None:
        screen = self.game.screen
        if screen is None:
            raise _Unreadable("the game screen is not available")
        try:
            screen.wait_for_text(item.text, timeout=SCREEN_TIMEOUT)
        except Exception as exc:
            raise _Unreadable(_explain(exc)) from exc
        self.checks.true(True, item.label)

    def _check_log(self, item: Expectation) -> None:
        if getattr(self.game, "error_log", True) is None:
            raise _Unreadable("error.log is not followed in this game")
        lines = [line for line in self.game.errors() if line.strip()]
        if item.kind == "no_new_errors":
            lines = lines[self.errors_before :]
        else:
            user_dir = Path(self.game.guardian.user_dir)
            try:
                folders = [mod_dir(user_dir, mod) for mod in self.scenario.mods]
            except ModDescriptorError as exc:
                raise _Unreadable(str(exc)) from exc
            if self.earlier_errors is not None:
                lines = [*self.earlier_errors, *lines[self.errors_before :]]
            lines = self._not_reported(mod_errors(lines, folders, game_files()))
        if lines:
            shown = " | ".join(lines[:_MAX_LOG_LINES])
            what = "line(s)" if item.kind == "no_new_errors" else "error(s)"
            self.checks.unreadable(item.label, f"{len(lines)} {what} in error.log: {shown}")
            failure = self.checks._failures[-1]
            self.checks._failures[-1] = replace(failure, expected="expected none")
        else:
            self.checks.true(True, item.label)

    def _not_reported(self, errors: list[str]) -> list[str]:
        """Leave out the errors that an earlier check of this scenario already reported.

        ``error.log`` only grows, so an error is known by its place in the list as well as by
        its text: the same mistake made again later is a new error. If the start of the list is
        not the same any more, what changed is reported again rather than hidden.
        """
        before, self.mod_errors_reported = self.mod_errors_reported, errors
        return [
            error
            for place, error in enumerate(errors)
            if place >= len(before) or error != before[place]
        ]

    def _open(self, name: str, saves: dict[str, Save]) -> Save:
        if name not in saves:
            saves[name] = Save.open(self.result.saves[name])
        return saves[name]

    def _check_value(self, item: Expectation, saves: dict[str, Save]) -> None:
        save = self._open(item.in_save, saves)
        if item.comparison == "exists":
            found = save.has(*_full_path(save, item))
            self.checks.equal(found, item.expected, f"{item.label} exists")
            return
        actual = _read(save, item)
        if item.change_from is not None:
            actual = _change(_read(self._open(item.change_from, saves), item), actual)
        _same_kind(actual, item)
        if item.comparison == "between":
            self.checks.between(actual, *item.expected, item.label)
        elif item.comparison == "about":
            self.checks.approx(actual, item.expected, item.label, rel=0.0, abs=item.tolerance)
        elif item.comparison == "equals" and _both_numbers(actual, item.expected):
            if isinstance(actual, int) and isinstance(item.expected, int):
                self.checks.equal(actual, item.expected, item.label)
            else:
                # Sums of decimal values: 115.6 + 100 is not exactly 215.6. The margin is
                # fixed: one that grows with the number would accept a neighbouring id.
                self.checks.approx(
                    actual, item.expected, item.label, rel=0.0, abs=_DECIMAL_NOISE
                )
        else:
            compare = {
                "equals": self.checks.equal,
                "not_equals": self.checks.not_equal,
                "at_least": self.checks.at_least,
                "at_most": self.checks.at_most,
                "contains": self.checks.contains,
                "not_contains": self.checks.not_contains,
            }[item.comparison]
            compare(actual, item.expected, item.label)


def _kind(value: Any) -> str:
    if isinstance(value, bool):
        return "true or false"
    if isinstance(value, int | float):
        return "a number"
    if isinstance(value, str):
        return "a text"
    if isinstance(value, list | tuple):
        return "a list"
    return f"a {type(value).__name__}"


def _same_kind(actual: Any, item: Expectation) -> None:
    """Refuse to compare values of different kinds: ``not_equals`` would always pass.

    ``True == 1`` in Python, and a block is never equal to a number: a value of the
    wrong kind means the path or the expected value is wrong, not that the check passed.
    """
    if item.comparison in ("equals", "not_equals"):
        if _kind(actual) != _kind(item.expected):
            raise _Unreadable(
                f"the save holds {_kind(actual)} here ({_short_value(actual)}), "
                f"not {_kind(item.expected)}"
            )
    elif item.comparison in ("contains", "not_contains") and not isinstance(
        actual, str | list | tuple
    ):
        raise _Unreadable(
            f"the save holds {_kind(actual)} here ({_short_value(actual)}), not a list or a text"
        )


def _short_value(value: Any) -> str:
    return _shorten(repr(value))[:80]


def _both_numbers(a: Any, b: Any) -> bool:
    return all(isinstance(x, int | float) and not isinstance(x, bool) for x in (a, b))


def _change(before: Any, after: Any) -> Any:
    if not _both_numbers(before, after):
        raise _Unreadable(f"{before!r} then {after!r}: only numbers can be compared this way")
    # The game writes 5 decimals; hide the noise of the subtraction (99.99999999999999).
    return round(after - before, 9) if isinstance(after - before, float) else after - before


def _character_id(save: Save, character: Any) -> int:
    if character != PLAYER:
        return character
    player = save.player_id
    if player is None:
        raise _Unreadable("no played character in this save (observe mode?)")
    return player


def _full_path(save: Save, item: Expectation) -> tuple[str | int, ...]:
    """Path from the top of the save, for a ``path`` check."""
    if item.character is None:
        return item.path
    char_id = _character_id(save, item.character)
    section, _ = find_character_block(save, char_id)
    return (section, char_id, *item.path)


def _read(save: Save, item: Expectation) -> Any:
    if item.field is None:
        return save.raw(*_full_path(save, item))
    character = save.character(_character_id(save, item.character))
    if item.field in SKILLS:
        if item.field not in character.skills:
            raise _Unreadable(f"character {character.id} has no skills in this save")
        return character.skills[item.field]
    value = getattr(character, item.field)
    if value is None:
        if not character.alive:
            raise _Unreadable(f"character {character.id} is dead and has no {item.field}")
        raise _Unreadable(f"character {character.id} has no {item.field} in this save")
    return value


def _new_prefix(scenario: Scenario) -> str:
    """Saves of a scenario start with the name of its file, so that files do not mix."""
    stem = re.sub(r"[^A-Za-z0-9_-]+", "_", scenario.path.name.split(".")[0]).strip("_")
    return f"{stem[:60]}_" if stem else ""


def run_scenario(
    game: Game,
    scenario: Scenario,
    *,
    save_prefix: str | None = None,
    earlier_errors: Sequence[str] | None = None,
) -> ScenarioResult:
    """Run ``scenario`` in ``game``, which must be on the starting save.

    Saves are named ``<save_prefix><name>`` (default prefix: the name of the file).
    ``earlier_errors`` are the ``error.log`` entries that ``no_mod_errors`` looks at beside
    those of the scenario, instead of all those written since the launch: in a game that runs
    several versions of a mod, some of them are out of date.
    Returns a :class:`ScenarioResult`; only ``KeyboardInterrupt`` and the like propagate.
    """
    prefix = _new_prefix(scenario) if save_prefix is None else save_prefix
    run = _Run(game, scenario, prefix, earlier_errors)
    result = run.result
    stopped: str | None = None
    for step in scenario.steps:
        if stopped is not None:
            result.steps.append(StepResult(step.title, step.line, "skipped"))
            continue
        failed_before = len(run.checks.failures)
        started = time.monotonic()
        message = None
        status = "passed"
        try:
            with game.step(step.title):
                run.act(step)
                run.check(step)
        except Exception as exc:  # noqa: BLE001 - reported with the line of the step
            status, message = "error", _explain(exc)
            stopped = f"{step.title} failed ({scenario.path.name}:{step.line}): {message}"
        else:
            failures = run.checks.failures[failed_before:]
            if failures:
                status = "failed"
                message = "\n".join(failure.format().strip() for failure in failures)
        seconds = time.monotonic() - started
        result.steps.append(StepResult(step.title, step.line, status, seconds, message))
    result.checks = run.checks.total
    parts = [] if stopped is None else [stopped]
    try:
        run.checks.raise_if_failed()
    except SoftCheckError as exc:
        parts.append(str(exc))
    skipped = sum(step.status == "skipped" for step in result.steps)
    if skipped:
        parts.append(f"{skipped} step(s) not run")
    result.failure = "\n".join(parts) or None
    return result
