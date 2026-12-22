"""Say which condition of a trigger is false, and which one the game cannot read."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from .live_script import AnswerError, Condition, split_triggers


@dataclass(frozen=True)
class Answer:
    """One condition: ``result`` is ``None`` when the game gave no clear answer."""

    condition: str
    result: bool | None
    error: str | None = None

    def __str__(self) -> str:
        word = {True: "true ", False: "FALSE", None: "?    "}[self.result]
        return f"{word}  {self.condition}" + (f"  ({self.error})" if self.error else "")


class Explanation(Sequence):
    """Answers to each condition of a trigger, in order, and to the whole trigger.

    ``ok`` is the game's answer to the whole trigger, or ``None`` if it gave no clear
    one. ``if explanation:`` works, and raises ``ValueError`` when ``ok`` is ``None``.
    """

    def __init__(
        self, answers: Iterable[Answer], ok: bool | None, scope: str | None, error: str | None
    ) -> None:
        self._answers = tuple(answers)
        self.ok = ok
        self.scope = scope
        self.error = error

    def __len__(self) -> int:
        return len(self._answers)

    def __getitem__(self, index):
        return self._answers[index]

    def __bool__(self) -> bool:
        if self.ok is None:
            raise ValueError(f"no clear answer from the game: {self.error}\n{self}")
        return self.ok

    @property
    def blocking(self) -> list[str]:
        """The conditions that are false."""
        return [a.condition for a in self._answers if a.result is False]

    @property
    def unknown(self) -> list[str]:
        """The conditions without a clear answer; see ``error`` of each answer."""
        return [a.condition for a in self._answers if a.result is None]

    def __str__(self) -> str:
        whole = {True: "true", False: "FALSE", None: f"no clear answer ({self.error})"}[self.ok]
        where = self.scope or "the played character"
        return "\n".join([f"Whole trigger, for {where}: {whole}", *(f"  {a}" for a in self)])

    __repr__ = __str__


def questions(conditions: str | Iterable[str], scope: str | None) -> list[Condition]:
    """Return the whole trigger, then each condition alone.

    A text is split into its top-level triggers; a list is kept as it is given. A
    text pasted from an event with its ``trigger = { ... }`` around it works too.
    """
    if isinstance(conditions, str):
        parts = split_triggers(conditions)
        if len(parts) == 1 and parts[0].startswith("trigger = {"):
            parts = split_triggers(parts[0].removeprefix("trigger = {").removesuffix("}"))
    else:
        parts = [Condition(part).text for part in conditions]
        if not parts:
            raise ValueError("expected at least one condition")
    return [Condition(" ".join(parts), scope), *(Condition(part, scope) for part in parts)]


def explanation(asked: Sequence[Condition], results: Sequence[object]) -> Explanation:
    """Build the :class:`Explanation` from the answers to :func:`questions`."""
    whole, *each = results
    answers = [
        Answer(question.text, None, str(result))
        if isinstance(result, AnswerError)
        else Answer(question.text, result)
        for question, result in zip(asked[1:], each, strict=True)
    ]
    error = str(whole) if isinstance(whole, AnswerError) else None
    ok = None if error else whole
    alone = [a.result for a in answers]
    if ok is True and False in alone:
        ok, error = None, "the whole trigger is true, but one of its conditions is false"
    elif ok is False and all(alone):
        ok, error = None, "the whole trigger is false, but each of its conditions is true"
    return Explanation(answers, ok, asked[0].scope, error)
