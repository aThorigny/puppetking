"""Ask the running game a question, without writing a save.

Each question is a temporary effect file in ``<CK3 user directory>/run``, written by
``live_script`` and run from the console. The answer is read from ``debug.log``, and
``error.log`` is checked before it is trusted. Use it through ``Game.is_true``,
``Game.value``, ``Game.values`` and ``Game.explain``.
"""

from __future__ import annotations

import secrets
import time
from collections.abc import Mapping, Sequence
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING

from . import live_script
from .debug_log import LogTimeout
from .game import _PROBE_LINE_WAIT, _RESPONSE_PROBE_AFTER, PilotError

if TYPE_CHECKING:
    from .game import Game

# Seconds left to error.log after the last line of debug.log [?].
_ERROR_LOG_WAIT = 5.0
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
        start = min(self._scan_from, len(log.lines))
        new = log.lines[start:]
        kept: list[str] = []
        for span in live_script.split_entries(new):
            lines = new[span.start : span.stop]
            token = live_script.token_in("\n".join(lines))
            if token is None:
                kept += lines
            elif token in self._entries:
                self._entries[token].append("\n".join(lines))
            elif token in self._answered and live_script.MARK not in "\n".join(lines):
                self._late.append(" ".join(" ".join(lines).split()))
        log.lines[start:] = kept

    def _refuse_late_errors(self) -> None:
        if self._late:
            late, self._late = self._late, []
            raise LiveQueryError(
                "the game reported an error about an earlier question after it was "
                f"answered, so that answer cannot be trusted: {late[0]}"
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
                lines = self._send(script, timeout)
                self._wait_for_errors(script)
                results = live_script.read(script, lines, self._entries[script.token])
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
        """Run the file and return the ``debug.log`` lines written since."""
        game, log = self._game, self._game.debug_log
        log.read()
        start = len(log.lines)
        deadline = time.monotonic() + timeout
        line_wait = game._probe_line_wait()
        game._run(f"run {script.filename}", _COMMAND_TIMEOUT, probe=True)

        def wait(seconds: float) -> None:
            log.wait_for(
                script.end_pattern, max(seconds, 0.01), start=start, check_alive=game._ensure_alive
            )

        try:
            wait(min(_RESPONSE_PROBE_AFTER, deadline - time.monotonic()))
        except LogTimeout:
            # The paused game holds these lines back until another command [T].
            probe = game._send_probe(_COMMAND_TIMEOUT, avoid="")
            confirmed = time.monotonic()
            left = deadline - confirmed
            try:
                wait(min(left, line_wait) if line_wait == _PROBE_LINE_WAIT else left)
            except LogTimeout:
                waited = time.monotonic() - confirmed
                if waited >= line_wait and not game._was_logged(probe, start):
                    game._note_silence()
                    game._missed_probe = (probe, start)
                    raise LiveQueryError(
                        f"{_labels(script.questions)}: debug.log is silent, so the answer could "
                        "not be read; launch the game again to ask questions"
                    ) from None
                raise LiveQueryError(self._no_end(script, log.lines[start:], timeout)) from None
        return log.lines[start:]

    def _no_end(self, script: live_script.Script, lines: list[str], timeout: float) -> str:
        started = any(f"{live_script.MARK}|{script.token}|" in line for line in lines)
        what = "stopped before the end of" if started else "did not run"
        reply = next((line for line in reversed(lines) if "console_" in line), None)
        self._sweep()
        errors = self._entries[script.token]
        details = [f"last console reply: {reply.split(']: ')[-1]!r}"] if reply else []
        details += [f"game error: {' '.join(errors[0].split())}"] if errors else []
        if not started:
            details.append("the game may be waiting on event windows")
        return (
            f"{_labels(script.questions)}: the game {what} the question file "
            f"within {timeout:.0f} s ({'; '.join(details) or 'no game error'})"
        )

    def _wait_for_errors(self, script: live_script.Script) -> None:
        """Wait for our mark in ``error.log``: errors about the questions come before it."""
        deadline = time.monotonic() + _ERROR_LOG_WAIT
        while True:
            self._sweep()
            if any(script.error_mark in entry for entry in self._entries[script.token]):
                return
            self._game._ensure_alive()
            if time.monotonic() >= deadline:
                raise live_script.AnswerError(
                    f"error.log was not up to date after {_ERROR_LOG_WAIT:.0f} s, "
                    "so a mistake in the question could go unseen"
                )
            time.sleep(0.2)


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
