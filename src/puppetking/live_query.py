"""Ask the running game a question, without writing a save.

Each question is a temporary effect file in ``<CK3 user directory>/run``, written by
``live_script`` and run from the console. The answer and the mistakes found by the game
are both read from ``error.log``: ``debug.log`` holds lines back while the game is
paused, and can go silent [T]. Use it through ``Game.is_true``, ``Game.value``,
``Game.values`` and ``Game.explain``.
"""

from __future__ import annotations

import secrets
import time
from collections.abc import Mapping, Sequence
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING

from . import live_script
from .game import PilotError

if TYPE_CHECKING:
    from .game import Game

# Seconds left to a mistake reported just after the last line of the file. None was ever
# seen there [?]: one that comes later is raised by the next question.
_AFTER_END = 0.5
_COMMAND_TIMEOUT = 15.0


class LiveQueryError(PilotError):
    """The running game gave no answer, or an answer that cannot be trusted."""


class LiveQueries:
    """Questions asked to one running game, and the files they leave to clean up."""

    def __init__(self, game: Game) -> None:
        self._game = game
        self._run_dir = game.guardian.user_dir / "run"
        self._created_dir = False
        self._files: set[Path] = set()
        self._scan_from = 0  # error.log lines before this one are already sorted
        self._entries: dict[str, list[str]] = {}  # errors of the question being asked
        self._answered: set[str] = set()
        self._late: list[str] = []

    # --- error.log ---
    def errors(self) -> list[str]:
        """Return the ``error.log`` lines that no question caused."""
        self._sweep()
        log = self._game.error_log
        lines = list(log.lines) if log is not None else []
        self._scan_from = len(lines)
        return lines

    def _sweep(self) -> None:
        """Move the ``error.log`` entries caused by questions out of the game's errors.

        Lines already returned by :meth:`errors` never move: callers count them.
        """
        log = self._game.error_log
        if log is None:
            return
        log.read()
        if len(log.lines) < self._scan_from:  # the file was emptied: all its lines are new
            self._scan_from = 0
        start = self._scan_from
        new = log.lines[start:]
        kept: list[str] = []
        for span in live_script.split_entries(new):
            lines = new[span.start : span.stop]
            token = live_script.token_in("\n".join(lines))
            if token is None:
                kept += lines
            elif token in self._entries:
                self._entries[token].append("\n".join(lines))
            elif token in self._answered and not live_script.has_ended(token, ["\n".join(lines)]):
                self._late.append(" ".join(" ".join(lines).split()))
        log.lines[start:] = kept

    def _refuse_late_errors(self) -> None:
        if self._late:
            late, self._late = self._late, []
            raise LiveQueryError(
                "the game wrote about an earlier question after it was answered, "
                f"so that answer cannot be trusted: {late[0]}"
            )

    # --- files ---
    def _write(self, questions: Sequence) -> tuple[live_script.Script, Path]:
        try:
            if not self._run_dir.is_dir():
                self._run_dir.mkdir()
                self._created_dir = True
            while True:
                script = live_script.build(secrets.token_hex(4), questions)
                path = self._run_dir / script.filename
                try:
                    file = path.open("xb")  # never replaces a file of the player
                except FileExistsError:
                    continue
                self._files.add(path)
                with file:
                    file.write(script.text.encode("utf-8-sig"))
                return script, path
        except OSError as exc:
            raise LiveQueryError(f"could not write a question in {self._run_dir}: {exc}") from exc

    def _remove_files(self) -> None:
        for path in list(self._files):
            with suppress(OSError):  # still open in the game: tried again later
                path.unlink(missing_ok=True)
                self._files.discard(path)

    def close(self) -> None:
        """Remove the files that are left, and the ``run`` folder if a question made it."""
        self._remove_files()
        if self._files:
            names = ", ".join(sorted(path.name for path in self._files))
            self._game._log(f"live query: could not remove {names} from the run folder")
        if self._created_dir:
            with suppress(OSError):  # not empty: it is used by something else now
                self._run_dir.rmdir()

    # --- asking ---
    def ask(self, questions: Sequence, timeout: float) -> list[object]:
        """Ask all ``questions`` in one file; return a value or an ``AnswerError`` for each."""
        game = self._game
        if game.error_log is None:
            raise LiveQueryError("live questions need a game started by Game.launch")
        game._ensure_alive()
        self.errors()
        self._refuse_late_errors()
        script, _ = self._write(questions)
        self._entries = {script.token: []}
        for number, question in enumerate(questions, start=1):
            game._log(f"live query {script.token} {number}: {question.label}")
        try:
            try:
                results = live_script.read(script, self._send(script, timeout))
            finally:
                self._entries = {}
                self._remove_files()
        except live_script.AnswerError as exc:
            game._log(f"live query {script.token}: {exc}")
            raise LiveQueryError(f"{_labels(questions)}: {exc}") from exc
        except LiveQueryError as exc:
            game._log(f"live query {script.token}: {exc}")
            raise
        self._answered.add(script.token)
        for number, result in enumerate(results, start=1):
            game._log(f"live query {script.token} {number}: -> {result}")
        return results

    def _send(self, script: live_script.Script, timeout: float) -> list[str]:
        """Run the file and return the ``error.log`` entries about it."""
        game, entries = self._game, self._entries[script.token]
        deadline = time.monotonic() + timeout
        game._run(f"run {script.filename}", _COMMAND_TIMEOUT, probe=True)
        while True:
            now = time.monotonic()  # before reading, so that a late line is not missed
            self._sweep()
            if live_script.has_ended(script.token, entries):
                break
            game._ensure_alive()
            if now >= deadline:
                raise LiveQueryError(self._no_end(script, entries, timeout))
            time.sleep(0.2)
        time.sleep(_AFTER_END)
        self._sweep()
        return entries

    def _no_end(self, script: live_script.Script, entries: list[str], timeout: float) -> str:
        started = any(live_script.said(script.token, entry) is not None for entry in entries)
        what = "stopped before the end of" if started else "did not run"
        errors = [e for found in live_script.game_errors(script, entries).values() for e in found]
        details = [f"game error: {errors[0]}"] if errors else ["no game error"]
        if not started:
            details.append("the game may be waiting on event windows")
        return (
            f"{_labels(script.questions)}: the game {what} the question file "
            f"within {timeout:.0f} s, as read in error.log ({'; '.join(details)})"
        )


def _labels(questions: Sequence) -> str:
    first = questions[0].label
    more = len(questions) - 1
    return repr(first) if not more else f"{first!r} and {more} more"


def single(question: object, result: object) -> object:
    """Return ``result``, or raise it as a :class:`LiveQueryError` naming the question."""
    if isinstance(result, live_script.AnswerError):
        raise LiveQueryError(f"{question.label!r}: {result}") from result
    return result


def named(questions: Mapping[str, object], results: Sequence[object]) -> dict[str, object]:
    """Return the results by name, or raise one :class:`LiveQueryError` for all failures."""
    answers = dict(zip(questions, results, strict=True))
    failed = [
        f"{name} ({questions[name].label}): {result}"
        for name, result in answers.items()
        if isinstance(result, live_script.AnswerError)
    ]
    if failed:
        raise LiveQueryError("; ".join(failed))
    return answers
