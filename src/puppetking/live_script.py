"""Build the effect file behind a live question, and read the game's answer.

A question becomes a small file for the console command ``run <file>``. The file
only evaluates conditions and writes marked lines to ``error.log``, which the game
fills at once, even when it is paused or when ``debug.log`` is silent [T]::

    PUPPETKING|<token>|<question number>|<word>=<value>

This module is pure Python: it neither starts the game nor touches a file. Sending
the file and waiting for the answer is the job of ``live_query``.

A missing or doubtful answer always raises :class:`AnswerError`. It is never turned
into ``False``.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

MARK = "PUPPETKING"
END = "end=yes"
FILE_PREFIX = "puppetking_q_"
_FILE_RE = re.compile(re.escape(FILE_PREFIX) + r"([0-9a-f]+)")
_MARK_RE = re.compile(re.escape(MARK) + r"\|([0-9a-f]+)\|")
# "[14:56:43][E][jomini_effect_impl.cpp:444]: file: run/<file> line: 9: <text>" [T]
_SAID_RE = re.compile(
    r"\[\d+:\d+:\d+\]\[E\]\[[^\]]*\]: "
    rf"(?:file: run/{re.escape(FILE_PREFIX)}(?P<file>[0-9a-f]+)\.txt line: \d+: )?"
    rf"{re.escape(MARK)}\|(?P<token>[0-9a-f]+)\|(?P<text>.*)"
)
_ERROR_LINE_RE = re.compile(r"\bline:?\s*(\d+)")

# A comment always runs to the end of its line, so that no word of it is read as script.
_TOKEN_RE = re.compile(
    r"""(?:\s|\#[^\r\n]*(?![^\r\n]))*
    (?:
        (?P<string>"[^"\\\r\n]*")
      | (?P<open>\{)
      | (?P<close>\})
      | (?P<op><=|>=|!=|\?=|==|=|<|>)
      | (?P<word>[^\s"{}<>=!?\#]+)
      | (?P<bad>[^\s\#])
    )""",
    re.VERBOSE,
)
_SCOPE_RE = re.compile(r"[A-Za-z_]\w*(?::[\w\-]+)?(?:\.[A-Za-z_]\w*(?::[\w\-]+)?)*", re.ASCII)
_ITERATOR_RE = re.compile(r"(?:any|every|random|ordered)_")
_IF_SEQUENCE = ("trigger_if", "trigger_else_if", "trigger_else")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u2028\u2029]")


class AnswerError(ValueError):
    """The game's answer to one question is missing, incomplete, or contradictory."""


# --- Text written by the user -------------------------------------------------


def tokenize(text: str) -> list[tuple[str, str]]:
    """Split Paradox script into ``(kind, text)`` tokens, without its comments.

    Raises ``ValueError`` for unbalanced braces or quotes, and for ``@constants``
    and ``$PARAMETERS$``, which only have a meaning inside the file they come from.
    """
    if not isinstance(text, str):
        raise TypeError(f"expected script text, got {type(text).__name__}")
    if (control := _CONTROL_RE.search(text)) is not None:
        # The game may read some of them as the end of the file, or of a line.
        raise ValueError(f"control character {control.group()!r} in {text!r}")
    tokens: list[tuple[str, str]] = []
    depth = 0
    pos = 0
    while (match := _TOKEN_RE.match(text, pos)) is not None:
        pos = match.end()
        kind = match.lastgroup or "bad"
        value = match.group(kind)
        if kind == "bad":
            what = "a quote is never closed" if value == '"' else f"unexpected {value!r}"
            raise ValueError(f"{what} in {text!r}")
        if kind == "word" and ("@" in value or "$" in value):
            raise ValueError(
                f"{value!r} only has a meaning in the file it comes from: "
                f"replace it with its value in {text!r}"
            )
        depth += (kind == "open") - (kind == "close")
        if depth < 0:
            raise ValueError(f"'}}' without a matching '{{' in {text!r}")
        tokens.append((kind, value))
    if depth:
        raise ValueError(f"{depth} '{{' never closed in {text!r}")
    return tokens


def _block_end(tokens: Sequence[tuple[str, str]], start: int) -> int:
    """Return the index after the block opened at ``start`` (braces are balanced)."""
    depth = 0
    for i in range(start, len(tokens)):
        kind = tokens[i][0]
        depth += (kind == "open") - (kind == "close")
        if depth == 0:
            return i + 1
    raise AssertionError("unbalanced block")  # tokenize() refuses it


def split_triggers(text: str) -> list[str]:
    """Split ``text`` into its top-level triggers, each on one line, without comments.

    ``trigger_if`` keeps the ``trigger_else_if`` and ``trigger_else`` that follow it.
    Raises ``ValueError`` when ``text`` is not a list of ``trigger = value`` entries.
    """
    tokens = tokenize(text)
    if not tokens:
        raise ValueError("expected a condition, got an empty text")
    parts: list[tuple[str, str]] = []
    i = 0
    while i < len(tokens):
        kind, key = tokens[i]
        well_formed = (
            kind in ("word", "string")
            and i + 2 < len(tokens)
            and tokens[i + 1][0] == "op"
            and tokens[i + 2][0] in ("word", "string", "open")
        )
        if not well_formed:
            raise ValueError(
                f"not a condition: {text!r} (expected 'trigger = value', "
                f"such as 'gold >= 100', near {key!r})"
            )
        end = _block_end(tokens, i + 2) if tokens[i + 2][0] == "open" else i + 3
        parts.append((key, " ".join(value for _, value in tokens[i:end])))
        i = end
    triggers: list[str] = []
    for i, (key, part) in enumerate(parts):
        if key in _IF_SEQUENCE[1:]:
            if i == 0 or parts[i - 1][0] not in _IF_SEQUENCE[:2]:
                raise ValueError(f"{key!r} without a 'trigger_if' before it in {text!r}")
            triggers[-1] += " " + part
        else:
            triggers.append(part)
    return triggers


def clean_scope(scope: str | None) -> str | None:
    """Return ``scope`` as written in the file, or ``None`` for the played character.

    A path that starts with a plain word, such as ``primary_title``, starts from the
    played character (``root.primary_title``). This also means that the name of an
    effect given by mistake can never run as an effect.
    """
    if scope is None:
        return None
    if not isinstance(scope, str):
        raise TypeError(f"scope must be a string, got {type(scope).__name__}")
    text = scope.strip()
    if not _SCOPE_RE.fullmatch(text):
        raise ValueError(
            f"invalid scope {scope!r}: expected a path such as 'title:k_poland.holder'"
        )
    if text in ("root", "this"):
        return None
    for part in text.split("."):
        if _ITERATOR_RE.match(part):
            raise ValueError(
                f"invalid scope {scope!r}: {part!r} can match several targets; "
                "use an 'any_...' trigger inside the condition instead"
            )
    first = text.split(".")[0]
    return text if ":" in first or first in ("root", "this") else f"root.{text}"


# --- Questions ----------------------------------------------------------------


@dataclass(frozen=True)
class Writer:
    """Gives a question its marked lines and a variable name of its own."""

    token: str
    number: int

    def say(self, text: str) -> str:
        return f'error_log = "{MARK}|{self.token}|{self.number}|{text}"'

    @property
    def variable(self) -> str:
        return f"puppetking_{self.token}_{self.number}"


class Condition:
    """Is this list of triggers true in this scope?

    The game drops a trigger it does not understand [T]. So each trigger is asked
    twice, after the triggers before it: once after ``always = yes``, once inside
    ``OR = { always = no ... }``. Once it is dropped, the first is true and the second
    false, whatever an empty block is worth: two different answers mean that it was
    dropped. The triggers before it stay in front, so that a guard such as
    ``exists = liege`` still protects ``liege = { ... }``.
    """

    def __init__(self, text: str, scope: str | None = None) -> None:
        self._triggers = tuple(split_triggers(text))
        self.text = " ".join(self._triggers)
        self.scope = clean_scope(scope)

    @property
    def label(self) -> str:
        return self.text if self.scope is None else f"{self.text} [{self.scope}]"

    def _steps(self) -> list[tuple[int, str, str]]:
        """Return ``(number, triggers up to it, the same with it inside the OR)``."""
        steps = []
        for number, trigger in enumerate(self._triggers, start=1):
            # A trigger_if without a match counts as true, which changes its meaning in OR.
            if trigger.startswith("trigger_if "):
                continue
            before = self._triggers[: number - 1]
            plain = " ".join(("always = yes", *before, trigger))
            checked = " ".join((*before, f"OR = {{ always = no {trigger} }}"))
            steps.append((number, plain, checked))
        return steps

    def _word(self, number: int) -> str:
        return "is" if number == len(self._triggers) else f"upto{number}"

    def body(self, writer: Writer) -> list[str]:
        def ask(limit: str, word: str) -> list[str]:
            return [
                f"if = {{ limit = {{ {limit} }} {writer.say(f'{word}=yes')} }}",
                f"else = {{ {writer.say(f'{word}=no')} }}",
            ]

        lines = ask(f"always = yes {self.text}", "is")
        for number, plain, checked in self._steps():
            if number != len(self._triggers):  # the last one is the whole text
                lines += ask(plain, self._word(number))
            lines += ask(checked, f"check{number}")
        return lines

    def read(self, answer: dict[str, str]) -> bool:
        result = answer.get("is")
        if result not in ("yes", "no"):
            raise AnswerError("the game wrote no answer")
        for number, _, _ in self._steps():
            own = answer.get(self._word(number))
            if own not in ("yes", "no"):
                raise AnswerError(f"the game wrote no answer for {self._triggers[number - 1]!r}")
            if answer.get(f"check{number}") != own:
                raise AnswerError(
                    f"the game gave two different answers to {self._triggers[number - 1]!r}: "
                    "it probably does not understand it"
                )
        return result == "yes"


_PLAYER_WORD_RE = re.compile(r"\b(?:root|prev)\b", re.IGNORECASE)


def _about_player(question) -> bool:
    """Does the answer depend on ``root``, which only the played character may be?

    ``prev`` is refused too: right inside the scope of a question, it is ``root``.
    """
    first = (question.scope or "root").split(".")[0]
    return first in ("root", "this") or _PLAYER_WORD_RE.search(question.text) is not None


# --- The file -----------------------------------------------------------------


@dataclass(frozen=True)
class Script:
    """Text of one question file, and which of its lines belong to which question."""

    token: str
    text: str
    spans: tuple[range, ...]
    player_lines: range
    questions: tuple = field(repr=False)

    @property
    def filename(self) -> str:
        return f"{FILE_PREFIX}{self.token}.txt"


def build(token: str, questions: Iterable) -> Script:
    """Write the file that asks ``questions``, numbered from 1.

    Line numbers matter: they link a line of ``error.log`` to its question.
    """
    items = tuple(questions)
    if not items:
        raise ValueError("no question to ask")
    frame = Writer(token, 0)
    lines = [
        "# Question asked by Puppet King. Safe to delete once the game is closed.",
        frame.say("start=yes"),
        "if = {",
        # In observe mode, "this" is a character led by the AI [T], so ask for more.
        "\tlimit = { exists = this is_alive = yes is_ai = no }",
        f"\t{frame.say('player=yes')}",
        "}",
    ]
    player_lines = range(3, len(lines) + 1)
    # The game says "near line": a mistake can be reported on a line next to its own.
    # The two lines between questions belong to both, so that an error is never
    # given to the wrong question alone, nor taken for an error of the frame.
    lines += ["#", "#"]
    spans = []
    for number, question in enumerate(items, start=1):
        writer = Writer(token, number)
        first = len(lines) + 1 - 2
        body = question.body(writer)
        if question.scope is None:
            lines += body
        else:
            lines += [
                "if = {",
                f"\tlimit = {{ exists = {question.scope} }}",
                f"\t{question.scope} = {{",
                f"\t\t{writer.say('scope=yes')}",
                *(f"\t\t{line}" for line in body),
                "\t}",
                "}",
                f"else = {{ {writer.say('scope=no')} }}",
            ]
        lines += ["#", "#"]
        spans.append(range(first, len(lines) + 1))
    # Twice: CK3 can hold back the last line of a log until it writes another one.
    lines += [frame.say(END), frame.say(END)]
    return Script(token, "\n".join(lines) + "\n", tuple(spans), player_lines, items)


# --- The answer ---------------------------------------------------------------


def split_entries(lines: Sequence[str]) -> list[range]:
    """Group ``error.log`` lines into entries: one starts at each ``[hh:mm:ss]``."""
    starts = [i for i, line in enumerate(lines) if i == 0 or re.match(r"\[\d+:\d+:\d+\]", line)]
    return [
        range(start, end)
        for start, end in zip(starts, [*starts[1:], len(lines)], strict=False)
    ]


def token_in(entry: str) -> str | None:
    """Return the token of the question file or mark named by a log entry, if any."""
    match = _FILE_RE.search(entry) or _MARK_RE.search(entry)
    return match.group(1) if match else None


def is_marked(line: str) -> bool:
    """Is this line of either log one that a question wrote? Errors of the game are not."""
    return _MARK_RE.search(line) is not None


def said(token: str, entry: str) -> str | None:
    """Return ``<question number>|<word>=<value>`` if ``entry`` is a line written by the file.

    Anything else that names the file or its marks is an error reported by the game, even
    when it quotes a marked line.
    """
    match = _SAID_RE.fullmatch(entry.rstrip())
    if match is None or match["token"] != token or match["file"] not in (None, token):
        return None
    return match["text"]


def has_ended(token: str, entries: Iterable[str]) -> bool:
    """Was the last line of the file written?"""
    return any(said(token, entry) == f"0|{END}" for entry in entries)


def answers(script: Script, entries: Iterable[str]) -> list[dict[str, str]]:
    """Return the words written for each question; index 0 is the frame of the file.

    Raises :class:`AnswerError` if a marked line cannot be read or comes twice. Only the
    last line of the file is written twice.
    """
    found: list[dict[str, str]] = [{} for _ in range(len(script.questions) + 1)]
    ends = 0
    for entry in entries:
        text = said(script.token, entry)
        if text is None:
            continue
        number, _, rest = text.partition("|")
        word, equals, value = rest.partition("=")
        if re.fullmatch("[0-9]+", number) is None or int(number) >= len(found) or not equals:
            raise AnswerError(f"unreadable line in error.log: {entry!r}")
        words = found[int(number)]
        ends += text == f"0|{END}"
        if word in words and not (text == f"0|{END}" and ends == 2):
            raise AnswerError(f"the game answered twice: {entry!r}")
        words[word] = value
    return found


def game_errors(script: Script, entries: Iterable[str]) -> dict[int, list[str]]:
    """Sort the ``error.log`` entries about ``script`` by question number.

    The answers are left out. Entries that cannot be linked to a question are under ``0``.
    """
    result: dict[int, list[str]] = {}
    for entry in entries:
        if said(script.token, entry) is not None:
            continue
        numbers = {int(n) for n in _ERROR_LINE_RE.findall(entry)}
        if numbers and all(n in script.player_lines for n in numbers):
            continue  # no played character: told by the missing "player" word
        hit = [q for q, span in enumerate(script.spans, start=1) if any(n in span for n in numbers)]
        for question in hit or [0]:
            result.setdefault(question, []).append(" ".join(entry.split()))
    return result


def read(script: Script, entries: Sequence[str]) -> list[object]:
    """Return one result per question: its value, or an :class:`AnswerError`.

    ``entries`` are the ``error.log`` entries that name the file or its marks.
    """
    errors = game_errors(script, entries)
    if 0 in errors:
        raise AnswerError(f"game error: {errors[0][0]}")
    words = answers(script, entries)
    if words[0].get("start") != "yes" or words[0].get("end") != "yes":
        raise AnswerError("the game did not write the first and last lines of the file")
    results: list[object] = []
    for number, question in enumerate(script.questions, start=1):
        try:
            if question.scope is not None and words[number].get("scope") == "no":
                detail = f" (game error: {errors[number][0]})" if number in errors else ""
                raise AnswerError(f"scope not found in the game: {question.scope}{detail}")
            if number in errors:
                raise AnswerError(f"game error: {errors[number][0]}")
            if "player" not in words[0] and _about_player(question):
                raise AnswerError(
                    "the game has no played character (observe mode?): "
                    "give a scope, such as 'title:k_poland.holder', and do not use root or prev"
                )
            if question.scope is not None and "scope" not in words[number]:
                raise AnswerError(f"the game never reached the scope {question.scope}")
            results.append(question.read(words[number]))
        except AnswerError as exc:
            results.append(exc)
    return results
