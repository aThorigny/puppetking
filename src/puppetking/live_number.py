"""Read a number from the running game, and make sure it is the right one.

The game can only write a number through a global variable, as text made for a
player to read. In English it wrote ``-1234.5`` and ``1234567`` [T]; other languages are
not measured [?]: ``1,234`` could be read in two ways, and digits could be missing. So each
question writes three things, which must agree: the number, the same number times
1000, and whether it is below zero.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from decimal import Decimal

from .live_script import AnswerError, Writer, clean_scope, tokenize

_NUMBER_RE = re.compile(r"([+\-\u2212]?)\s*(\d+(?:[.,' \u00a0\u202f\u2019]\d+)*)")
_LIMIT = Decimal(2) ** 63
_FACTOR = 1000


class Value:
    """What is this numeric trigger or script value worth in this scope?"""

    def __init__(self, text: str, scope: str | None = None) -> None:
        tokens = tokenize(text)
        whole_block = bool(tokens) and tokens[0][0] == "open" and _closes_at_the_end(tokens)
        single_word = (
            len(tokens) == 1 and tokens[0][0] == "word" and tokens[0][1] not in ("yes", "no")
        )
        if not (whole_block or single_word):
            raise ValueError(
                f"not a value: {text!r} (expected one name such as 'gold', "
                "or a block such as '{ value = gold multiply = 2 }')"
            )
        self.text = " ".join(value for _, value in tokens)
        self.scope = clean_scope(scope)

    @property
    def label(self) -> str:
        return self.text if self.scope is None else f"{self.text} [{self.scope}]"

    def body(self, writer: Writer) -> list[str]:
        name = writer.variable
        shown = f"[GetGlobalVariable('{name}').GetValue]"
        return [
            f"set_global_variable = {{ name = {name} value = {self.text} }}",
            "if = {",
            f"\tlimit = {{ has_global_variable = {name} }}",
            f"\tif = {{ limit = {{ global_var:{name} < 0 }} {writer.say('sign=negative')} }}",
            f"\telse_if = {{ limit = {{ global_var:{name} >= 0 }} {writer.say('sign=positive')} }}",
            f"\t{writer.say(f'number={shown}')}",
            f"\tchange_global_variable = {{ name = {name} multiply = {_FACTOR} }}",
            f"\t{writer.say(f'times={shown}')}",
            f"\tremove_global_variable = {name}",
            "}",
            f"else = {{ {writer.say('unset=yes')} }}",
        ]

    def read(self, answer: dict[str, str]) -> float:
        if "unset" in answer:
            raise AnswerError("the game found no value")
        if not {"number", "times", "sign"} <= answer.keys():
            raise AnswerError("the game wrote no complete answer")
        return parse_number(answer["number"], answer["times"], answer["sign"] == "negative")


def _closes_at_the_end(tokens: list[tuple[str, str]]) -> bool:
    depth = 0
    for i, (kind, _) in enumerate(tokens):
        depth += (kind == "open") - (kind == "close")
        if depth == 0:
            return i == len(tokens) - 1
    return False


def _readings(text: str) -> Iterator[tuple[Decimal, Decimal]]:
    """Yield every way to read ``text`` as a number, with the size of its last digit."""
    match = _NUMBER_RE.fullmatch(text.strip())
    if match is None:
        raise AnswerError(f"unreadable number: {text!r}")
    sign = -1 if match.group(1) in ("-", "\u2212") else 1
    digits = match.group(2)
    groups = re.split(r"\D", digits)
    marks = re.findall(r"\D", digits)

    def grouped(parts: list[str], separators: list[str]) -> bool:
        return not separators or (
            len(set(separators)) == 1
            and 1 <= len(parts[0]) <= 3
            and all(len(part) == 3 for part in parts[1:])
        )

    if grouped(groups, marks):
        yield sign * Decimal("".join(groups)), Decimal(1)
    if marks and marks[-1] in ".," and marks[-1] not in marks[:-1]:
        if grouped(groups[:-1], marks[:-1]):
            last = Decimal(1).scaleb(-len(groups[-1]))
            yield sign * Decimal("".join(groups[:-1]) + "." + groups[-1]), last


def parse_number(number: str, times: str, negative: bool) -> float:
    """Return the only number that fits both texts and the sign.

    ``number`` may be rounded or cut by the game; ``times`` is 1000 times the same
    number and gives three more digits. Raises :class:`AnswerError` if no reading, or
    more than one, fits.
    """
    fits: set[Decimal] = set()
    for value, digit in _readings(number):
        for big, big_digit in _readings(times):
            if abs(value * _FACTOR - big) >= digit * _FACTOR + big_digit:
                continue
            exact = big / _FACTOR if big_digit / _FACTOR < digit else value
            if exact and (exact < 0) != negative:
                continue
            if not exact and negative:
                continue
            fits.add(exact)
    if len(fits) != 1:
        raise AnswerError(
            f"unreadable number: the game wrote {number!r}, then {times!r} for {_FACTOR} times "
            f"the same number, {'below zero' if negative else 'zero or more'}"
        )
    (result,) = fits
    if abs(result) >= _LIMIT:
        raise AnswerError(f"number too large to be trusted: {number!r}")
    return float(result)
