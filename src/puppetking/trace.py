"""Steps of each test, collected while the game runs, for the test reports.

A :class:`StepCollector` listens to a :class:`~puppetking.Game` and builds one
:class:`TraceStep` per ``reload``, ``run``, ``response``, ``advance``, ``wait`` or
``save`` called by a test. Collecting only reads what the game already wrote: nothing
more is sent to it, and an error while collecting never reaches the test.

This module imports neither pytest nor any Windows-only module.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

KINDS = ("reload", "run", "response", "advance", "wait", "save")
PHASES = ("setup", "body", "teardown")
MAX_GAME_ERRORS = 50
_MAX_ERROR_CHARS = 2000


@dataclass
class TraceCommand:
    """A console command confirmed during a step. ``probe``: sent by Puppet King itself."""

    text: str
    probe: bool = False


@dataclass
class TraceStep:
    """One action of a test on the game. Texts have their folder paths cleaned.

    ``number`` starts at 1 in each test, in the order the steps started. An action
    called by another one (the commands of ``advance``, ``wait`` or ``save``) belongs to
    the outer step. ``steps`` holds the names of the ``game.step(...)`` blocks around
    it, outermost first. ``usual`` is its usual duration in seconds, when known. Dates
    are those tracked by Puppet King, ``None`` when unknown. ``game_errors`` are the
    lines that appeared in ``error.log`` during the step: the game writes them late, so
    a line can belong to the step before.
    """

    number: int
    kind: str
    label: str
    phase: str = "body"
    duration: float | None = None
    usual: float | None = None
    slow: bool = False
    ok: bool = True
    error: str | None = None
    date_before: str | None = None
    date_after: str | None = None
    days: int | None = None
    steps: tuple[str, ...] = ()
    commands: list[TraceCommand] = field(default_factory=list)
    result: str | None = None
    game_errors: list[str] = field(default_factory=list)
    game_errors_left_out: int = 0
    saved_file: Path | None = None
    saved_bytes: int | None = None


@dataclass
class Failure:
    """Where a test failed: the last step started before the failure, if any."""

    phase: str
    step: int | None
    in_step: bool


def _clean(text: str, output_dir: Path) -> str:
    from . import report

    return report._sanitize(text, output_dir)


def _clean_lines(lines: list[str], output_dir: Path) -> list[str]:
    return _clean("\n".join(lines), output_dir).split("\n") if lines else []


def _chain(exc: BaseException | None) -> Iterator[BaseException]:
    """``exc``, its causes and contexts, and the members of exception groups."""
    seen: set[int] = set()
    todo = [exc]
    while todo:
        current = todo.pop()
        if current is None or id(current) in seen:
            continue
        seen.add(id(current))
        yield current
        todo += [current.__cause__, current.__context__]
        if isinstance(current, BaseExceptionGroup):
            todo += current.exceptions


class StepCollector:
    """Collect the steps of each test of a run.

    The owner says which test is running with :meth:`enter` and :meth:`leave`; actions
    sent in between are ignored (for example the failure save of the pytest plugin).
    ``Game`` calls :meth:`on_action_start` and :meth:`on_action_end` and swallows their
    exceptions.
    """

    def __init__(self, output_dir: Path) -> None:
        self.output_dir = Path(output_dir)
        self.tests: dict[str, list[TraceStep]] = {}
        self.failures: dict[str, Failure] = {}
        self._game: Any = None
        self._test: str | None = None
        self._phase = "body"
        self._step: TraceStep | None = None
        self._history_start = 0
        self._errors_seen = 0
        self._last_error: BaseException | None = None

    # --- called by the owner ---------------------------------------------------
    def attach(self, game: Any) -> None:
        """Start listening to ``game``."""
        self._game = game
        game._listeners.append(self)
        self.skip_game_errors()

    def enter(self, test: str, phase: str) -> None:
        """Steps sent from now on belong to ``phase`` of ``test``."""
        self._test = test
        self._phase = phase
        self._last_error = None

    def leave(self) -> None:
        """Steps sent from now on belong to no test."""
        self._test = None
        self._step = None

    def skip_game_errors(self) -> None:
        """Leave the ``error.log`` lines written so far out of the next step."""
        self._errors_seen = len(self._read_errors())

    def failed(
        self, test: str, phase: str, exc: BaseException | None, in_step: bool = False
    ) -> None:
        """Note where ``test`` failed. Only its first failure counts.

        The last step caused the failure when its own error is ``exc`` or one of its
        causes, or when ``in_step`` says so.
        """
        if test in self.failures:
            return
        steps = self.tests.get(test)
        last = steps[-1] if steps else None
        caused = last is not None and not last.ok
        if caused and not in_step:
            caused = self._last_error is not None and any(
                error is self._last_error for error in _chain(exc)
            )
        self.failures[test] = Failure(phase, last.number if last else None, caused)

    # --- called by Game --------------------------------------------------------
    def on_action_start(self, kind: str, label: str) -> None:
        self._step = None
        self._last_error = None
        if self._test is None or kind not in KINDS:
            return
        from .timing import clean_label

        steps = self.tests.setdefault(self._test, [])
        step = TraceStep(
            number=len(steps) + 1,
            kind=kind,
            label=clean_label(label, self.output_dir),
            phase=self._phase,
        )
        steps.append(step)
        self._step = step
        self._history_start = len(self._game.history)
        step.steps = self._named_steps(kind)
        step.date_before = self._game.date

    def on_action_end(
        self, record: Any, error: BaseException | None, extra: dict[str, Any]
    ) -> None:
        step = self._step
        self._step = None
        if step is None:
            return
        step.ok = error is None
        self._last_error = error
        if error is not None:
            text = _clean(f"{type(error).__name__}: {error}", self.output_dir)
            step.error = text[:_MAX_ERROR_CHARS]
        if record is not None:
            step.duration = record.seconds
            step.slow = bool(record.slow)
        step.date_after = self._game.date
        step.days = extra.get("days")
        step.usual = getattr(getattr(self._game, "_series", None), "_last_expected", None)
        step.commands = [
            TraceCommand(
                _clean(entry.command, self.output_dir), bool(getattr(entry, "probe", False))
            )
            for entry in self._game.history[self._history_start :]
        ]
        if extra.get("reply") is not None:
            step.result = _clean(extra["reply"], self.output_dir)
        if step.kind == "save" and step.ok:
            step.saved_file = Path(self._game.output) / f"{extra['save']}.ck3"
            step.saved_bytes = extra.get("size_bytes")
        self._collect_errors(step)

    # --- helpers ---------------------------------------------------------------
    def _named_steps(self, kind: str) -> tuple[str, ...]:
        path = tuple(self._game.current_step_path)
        if self._test in path:
            path = path[path.index(self._test) + 1 :]
        if kind == "reload" and path == ("reload",):  # opened by the plugin, not the test
            return ()
        return tuple(_clean(" ".join(name.split()), self.output_dir) for name in path)

    def _read_errors(self) -> list[str]:
        try:
            return [line for line in self._game.errors() if line.strip()]
        except Exception:  # noqa: BLE001 - reporting must never break a test
            return []

    def _collect_errors(self, step: TraceStep) -> None:
        lines = self._read_errors()
        new = lines[self._errors_seen :] if len(lines) >= self._errors_seen else lines
        self._errors_seen = len(lines)
        step.game_errors = _clean_lines(new[:MAX_GAME_ERRORS], self.output_dir)
        step.game_errors_left_out = max(0, len(new) - MAX_GAME_ERRORS)


__all__ = ["Failure", "StepCollector", "TraceCommand", "TraceStep"]
