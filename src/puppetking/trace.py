"""Steps of each test, collected while the game runs, for the test reports.

A :class:`StepCollector` listens to a :class:`~puppetking.Game` and builds one
:class:`TraceStep` per ``reload``, ``run``, ``response``, ``advance``, ``wait`` or
``save`` called by a test. Collecting only reads what the game already wrote: nothing
more is sent to it, and an error while collecting never reaches the test.

This module imports neither pytest nor any Windows-only module.
"""

from __future__ import annotations

import re
import time
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .capture_files import CaptureFiles
from .live_script import is_marked

KINDS = ("reload", "run", "response", "advance", "wait", "save")
PHASES = ("setup", "body", "teardown")
MAX_GAME_ERRORS = 50
MAX_LOG_LINES = 20
_MAX_ERROR_CHARS = 2000
_MAX_GAPS = 1500  # commands without a line plus lines without a command
_SENT_RE = re.compile(r"Running console command: (.*)$")
_REPLY_RE = re.compile(r"\]: (console_\w+: ?.*)$")
_SUCCESS = "console_success:"
_RELOAD_START = "Setting idler 'Load Save'"
_PROBE_MARK = "PUPPETKING_DATE|"  # error_log_probe.MARK, from a module that needs Windows

# Rules for the captures of --ck3-trace. None of them is measured yet [?].
#: Seconds left for the screen to settle before the capture that follows each kind of step.
SETTLE_SECONDS = {"reload": 0.3, "run": 0.3, "advance": 0.3, "wait": 0.3}
#: After an advance of this many days or fewer, or a tick_day sent with run, days can still
#: be passing [T]: the next step takes its own "before" image.
SHORT_ADVANCE_DAYS = 10
MAX_CAPTURE_ERRORS = 3
_TICK_RE = re.compile(r"\s*tick_day\b", re.IGNORECASE)


@dataclass
class TraceCommand:
    """A console command confirmed during a step. ``probe``: sent by Puppet King itself.

    ``reply_status`` is ``"found"`` (``reply`` is the console reply, maybe empty),
    ``"missing"`` (it never appeared in ``debug.log``) or ``"unknown"`` (not looked for).
    """

    text: str
    probe: bool = False
    reply: str | None = None
    reply_status: str = "unknown"


@dataclass
class TraceStep:
    """One action of a test on the game. Texts have their folder paths cleaned.

    ``number`` starts at 1 in each test, in the order the steps started. An action
    called by another one (the commands of ``advance``, ``wait`` or ``save``) belongs to
    the outer step. ``steps`` holds the names of the ``game.step(...)`` blocks around
    it, outermost first. ``usual`` is its usual duration in seconds, when known. Dates
    are those tracked by Puppet King, ``None`` when unknown. ``game_errors`` are the
    lines that appeared in ``error.log`` during the step: the game writes them late, so
    a line can belong to the step before. ``log`` holds the first lines that ``debug.log``
    got from its commands or its reload. ``image_before`` and ``image_after`` are the same
    file when the screen was not captured again.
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
    log: list[str] = field(default_factory=list)
    log_left_out: int = 0
    game_errors: list[str] = field(default_factory=list)
    game_errors_left_out: int = 0
    saved_file: Path | None = None
    saved_bytes: int | None = None
    image_before: Path | None = None
    image_after: Path | None = None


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


def _plain_reply(line: str) -> str:
    """The reply as ``Game.response`` returns it: without ``console_success:``."""
    return line.removeprefix(_SUCCESS).removeprefix(" ")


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


def align(sent: Sequence[str], seen: Sequence[str]) -> list[int | None]:
    """Pair two lists in order and by text; return, for each ``sent``, its index in ``seen``.

    Longest common subsequence (Myers' algorithm), matching as early as possible: an item
    present on one side only is skipped and never shifts the pairs that follow. Raises
    ``ValueError`` when the lists differ by more than ``_MAX_GAPS`` items.
    """
    n, m = len(sent), len(seen)
    furthest = {1: 0}  # diagonal x - y -> furthest x
    history: list[dict[int, int]] = []
    for gaps in range(n + m + 1):
        if gaps > _MAX_GAPS:
            raise ValueError("debug.log and the commands sent are too different")
        history.append(dict(furthest))
        for k in range(-gaps, gaps + 1, 2):
            down = k == -gaps or (k != gaps and furthest[k - 1] < furthest[k + 1])
            x = furthest[k + 1] if down else furthest[k - 1] + 1
            y = x - k
            while x < n and y < m and sent[x] == seen[y]:
                x, y = x + 1, y + 1
            furthest[k] = x
            if x >= n and y >= m:
                return _backtrack(history, n, m)
    raise AssertionError("unreachable")  # n + m gaps always reach the end


def _backtrack(history: list[dict[int, int]], n: int, m: int) -> list[int | None]:
    pairs: list[int | None] = [None] * n
    x, y = n, m
    for gaps in range(len(history) - 1, -1, -1):
        furthest = history[gaps]
        k = x - y
        down = k == -gaps or (k != gaps and furthest[k - 1] < furthest[k + 1])
        start_x = furthest[k + 1] if down else furthest[k - 1] + 1
        while x > max(start_x, 0) and y > 0:
            x, y = x - 1, y - 1
            pairs[x] = y
        if gaps == 0:
            break
        x, y = (start_x, start_x - k - 1) if down else (start_x - 1, start_x - k)
    return pairs


@dataclass
class LogSilence:
    """A time when ``debug.log`` was silent, by the actions it covers.

    ``start`` is the first action without its lines and ``end`` the last one, or ``None``
    when ``debug.log`` was never written again.
    """

    start: LogPlace
    end: LogPlace | None = None


@dataclass
class LogPlace:
    """An action of the run: a numbered step of a test, or a named step of a scenario."""

    label: str
    test: str | None = None
    step: int | None = None


def read_commands(game: Any) -> tuple[list[tuple[int, str]], list[int | None]]:
    """Find the commands of ``game`` in ``debug.log``.

    Returns the index and text of each command line, and for each entry of ``history``,
    its place in that list or ``None``.
    """
    lines = game.debug_log.lines
    marks = [
        (i, m.group(1).rstrip()) for i, line in enumerate(lines) if (m := _SENT_RE.search(line))
    ]
    return marks, align([entry.command.strip() for entry in game.history], [t for _, t in marks])


def find_silences(
    game: Any, marks: Sequence[tuple[int, str]], pairs: Sequence[int | None]
) -> list[tuple[int, int | None]]:
    """Return the first and last command of ``history`` lost by each silence of ``debug.log``.

    The last one is ``None`` when the log never came back. ``history`` only holds commands
    that the game confirmed. A missing line is not enough: the paused game holds some back
    until the next command, and they are lost when it is closed. So the end of the run
    counts only if two more commands followed, or if ``game`` noticed the silence.
    """
    lines = game.debug_log.lines
    places = [index for index, _ in marks]
    silent_from = getattr(game, "_silent_from", None)
    noticed = silent_from is not None and (not places or places[-1] < silent_from)
    found: list[tuple[int, int | None]] = []
    end = 0
    while end < len(pairs):
        first = end
        while end < len(pairs) and pairs[end] is None:
            end += 1
        if first == end:
            end += 1
            continue
        came_back = end < len(pairs)
        before = pairs[first - 1] if first else -1
        after = pairs[end] if came_back else len(marks)
        # A command line in between is not ours, or the game wrote ours in another way.
        if after != before + 1 or not (came_back or noticed or end - first > 2):
            continue
        if first:
            own = lines[places[before] + 1 : places[after] if came_back else len(lines)]
            if not any(_REPLY_RE.search(line) for line in own):
                first -= 1  # the silence began between this command and its reply
        found.append((first, end - 1 if came_back else None))
    return found


class StepCamera:
    """Capture the screen at the start of each test and after its steps.

    The image after a step is also the image before the next one, unless something could
    have changed the screen in between (see :meth:`before`). Never raises on a failed
    capture: after ``MAX_CAPTURE_ERRORS`` in a row, captures stop and :attr:`note` says so.
    """

    def __init__(self, files: CaptureFiles) -> None:
        self.files = files
        self.note: str | None = None
        self.start: dict[str, Path] = {}
        self.taken: dict[str, list[Path]] = {}
        self.deleted: set[str] = set()
        self._game: Any = None
        self._test: str | None = None
        self._current: Path | None = None
        self._stale = True
        self._inputs = 0
        self._errors = 0
        self._stopped = False

    def attach(self, game: Any) -> None:
        self._game = game

    def begin(self, test: str) -> None:
        """Capture the start of ``test``."""
        self._test = test
        self._current = self._take("000_start.webp")
        if self._current is not None:
            self.start[test] = self._current
        self._settled(stale=False)

    def idle(self) -> None:
        """Take no image until the next :meth:`begin`, for a test that is not captured."""
        self._test = None
        self._current = None
        self._stale = True

    def before(self, step: TraceStep) -> None:
        """Set the image before ``step``, taking a new one when the last one is outdated.

        That is after a shortcut or a mouse loan, after days that can still be passing, or
        when there is no image yet.
        """
        if self._stale or self._current is None or self._inputs != self._inputs_sent():
            self._current = self._take(f"{step.number:03d}_before.webp")
            self._settled(stale=False)
        step.image_before = self._current

    def after(self, step: TraceStep) -> None:
        """Set the image after ``step``; a save or a reply does not change the screen."""
        if step.kind in SETTLE_SECONDS:
            self._current = self._take(
                f"{step.number:03d}_after.webp", settle=SETTLE_SECONDS[step.kind]
            )
            self._settled(
                stale=(step.kind == "advance" and (step.days or 0) <= SHORT_ADVANCE_DAYS)
                or (step.kind == "run" and _TICK_RE.match(step.label) is not None)
            )
        step.image_after = self._current

    def discard(self, test: str, steps: list[TraceStep]) -> None:
        """Delete the images of ``test`` and the references to them."""
        paths = self.taken.pop(test, [])
        if not paths:
            return
        if test == self._test:  # never chain a later step to a deleted image
            self.idle()
        self.files.delete(paths)
        self.deleted.add(test)
        self.start.pop(test, None)
        for step in steps:
            step.image_before = step.image_after = None

    def status(self, test: str) -> str:
        """``"kept"``, ``"deleted"`` or ``"none"``."""
        if self.taken.get(test):
            return "kept"
        return "deleted" if test in self.deleted else "none"

    def _inputs_sent(self) -> int:
        """Shortcuts and mouse loans so far: they change the screen outside of any step."""
        return getattr(self._game, "_shortcuts_sent", 0) + getattr(
            getattr(self._game, "mouse", None), "loan_changes", 0
        )

    def _settled(self, *, stale: bool) -> None:
        self._stale = stale
        self._inputs = self._inputs_sent()

    def _take(self, name: str, settle: float = 0.0) -> Path | None:
        if self._stopped or self._test is None or self._game is None:
            return None
        if self._game.process.poll() is not None:
            return None
        started = time.monotonic()
        try:
            if settle:
                time.sleep(settle)
            screen = self._game.screen
            if screen is None:
                raise RuntimeError("the game window was not found")
            image = screen.capture()
            path = self.files.write(image, self.files.name_for(self._test), name)
        except Exception as exc:  # noqa: BLE001 - a capture must never break a test
            self._errors += 1
            if self._errors >= MAX_CAPTURE_ERRORS:
                self._stopped = True
                self.note = (
                    f"captures stopped after {MAX_CAPTURE_ERRORS} errors in a row: "
                    f"{type(exc).__name__}: {exc}"
                )
            return None
        finally:
            # named steps leave this time out of their duration
            spent = time.monotonic() - started
            self._game._untimed_seconds = getattr(self._game, "_untimed_seconds", 0.0) + spent
        self._errors = 0
        self.taken.setdefault(self._test, []).append(path)
        return path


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
        self.camera: StepCamera | None = None
        self._game: Any = None
        self._test: str | None = None
        self._phase = "body"
        self._step: TraceStep | None = None
        self._history_start = 0
        self._errors_seen = 0
        self._last_error: BaseException | None = None
        self._ranges: list[tuple[TraceStep, int, int]] = []  # step, its slice of history
        self._reloads: list[tuple[TraceStep, int, int]] = []  # step, its slice of debug.log
        #: Filled by :meth:`attach_log`; ``LogPlace.test`` is the name given to :meth:`enter`.
        self.silences: list[LogSilence] = []
        self._log_start = 0

    # --- called by the owner ---------------------------------------------------
    def attach(self, game: Any) -> None:
        """Start listening to ``game``."""
        self._game = game
        game._listeners.append(self)
        self.skip_game_errors()
        if self.camera is not None:
            self.camera.attach(game)
            if self._test is not None:  # the game was launched by this test
                self.camera.begin(self._test)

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

    def attach_log(self) -> None:
        """Give each step its console replies and ``debug.log`` lines.

        Call it once, after the game is closed: while the game is paused, some lines are
        held back until a later command. When it raises, the steps are left unchanged.
        """
        if self._game is None:
            return
        self._game.debug_log.read()
        lines = self._game.debug_log.lines
        if not lines:
            return
        marks, pairs = read_commands(self._game)
        starts = [i for i, line in enumerate(lines) if _RELOAD_START in line]
        cuts = sorted({*(i for i, _ in marks), *starts, len(lines)})
        following = dict(zip(cuts, cuts[1:], strict=False))
        silences = self._place_silences(find_silences(self._game, marks, pairs))

        replies: list[tuple[TraceCommand, str | None]] = []
        excerpts: dict[int, tuple[TraceStep, list[str]]] = {}
        for step, start, end in self._ranges:
            _, excerpt = excerpts.setdefault(id(step), (step, []))
            for command, pair in zip(step.commands, pairs[start:end], strict=True):
                found = None
                if pair is not None:
                    first = marks[pair][0]
                    own = lines[first + 1 : following[first]]
                    found = next((m.group(1) for x in own if (m := _REPLY_RE.search(x))), None)
                    # the game copies there the lines written to error.log [T]
                    excerpt += [x for x in own if _PROBE_MARK not in x and not is_marked(x)]
                replies.append((command, found))
        for step, start, end in self._reloads:
            for first in starts:
                if start <= first < end:
                    _, excerpt = excerpts.setdefault(id(step), (step, []))
                    excerpt[:0] = lines[first : following[first]]  # before its own date probe

        cleaned = [
            (step, _clean_lines(excerpt[:MAX_LOG_LINES], self.output_dir), len(excerpt))
            for step, excerpt in excerpts.values()
        ]
        texts = [
            None if found is None else _clean(_plain_reply(found), self.output_dir)
            for _, found in replies
        ]
        for (command, _), text in zip(replies, texts, strict=True):
            command.reply = text
            command.reply_status = "missing" if text is None else "found"
        for step, shown, total in cleaned:
            step.log = shown
            step.log_left_out = max(0, total - MAX_LOG_LINES)
        self.silences = silences

    def _place_silences(self, spans: list[tuple[int, int | None]]) -> list[LogSilence]:
        """Name the first and last steps of each silence. One that no step met is left out."""
        tests = {id(step): test for test, steps in self.tests.items() for step in steps}
        places = [
            (start, end, LogPlace(step.label or step.kind, tests[id(step)], step.number))
            for step, start, end in self._ranges
            if end > start
        ]
        found = []
        for first, last in spans:
            met = [p for start, end, p in places if end > first and (last is None or start <= last)]
            if met:
                found.append(LogSilence(met[0], None if last is None else met[-1]))
        return found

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
        if kind == "reload":
            self._log_start = self._log_length()
        if self.camera is not None:
            self.camera.before(step)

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
        self._ranges.append((step, self._history_start, len(self._game.history)))
        if step.kind == "reload":
            self._reloads.append((step, self._log_start, self._log_length()))
        if extra.get("reply") is not None:
            step.result = _clean(extra["reply"], self.output_dir)
        if step.kind == "save" and step.ok:
            step.saved_file = Path(self._game.output) / f"{extra['save']}.ck3"
            step.saved_bytes = extra.get("size_bytes")
        self._collect_errors(step)
        if self.camera is not None and not isinstance(error, (KeyboardInterrupt, SystemExit)):
            self.camera.after(step)

    # --- helpers ---------------------------------------------------------------
    def _named_steps(self, kind: str) -> tuple[str, ...]:
        path = tuple(self._game.current_step_path)
        if self._test in path:
            path = path[path.index(self._test) + 1 :]
        if kind == "reload" and path == ("reload",):  # opened by the plugin, not the test
            return ()
        return tuple(_clean(" ".join(name.split()), self.output_dir) for name in path)

    def _log_length(self) -> int:
        try:
            self._game.debug_log.read()
            return len(self._game.debug_log.lines)
        except Exception:  # noqa: BLE001 - reporting must never break a test
            return 0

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


__all__ = [
    "Failure",
    "LogPlace",
    "LogSilence",
    "StepCamera",
    "StepCollector",
    "TraceCommand",
    "TraceStep",
    "align",
    "find_silences",
    "read_commands",
]
