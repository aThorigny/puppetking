"""A tiny stand-in for the game: it runs the question files written by ``live_script``.

It knows just enough effects and triggers for these files. Conditions are looked up
by their text in ``truth``, numbers in ``numbers``. Nothing here is measured in the
game: it checks our files, not the game.
"""

from __future__ import annotations

import re
from decimal import Decimal

from puppetking.paradox_text import Block, Op, parse

PLAYER = "root"


def script_text(value) -> str:
    """Write a parsed value back as script, with the spacing of ``split_triggers``."""
    if isinstance(value, Block):
        return "{ " + " ".join(entry_text(k, v) for k, v in value.items()) + " }"
    if isinstance(value, bool):
        return "yes" if value else "no"
    return str(value)


def entry_text(key, value) -> str:
    op, value = (value.op, value.value) if isinstance(value, Op) else ("=", value)
    return f"{key} {op} {script_text(value)}"


class FakeScriptEngine:
    def __init__(self) -> None:
        self.truth: dict[str, bool] = {}
        self.numbers: dict[str, Decimal] = {}
        self.missing_scopes: set[str] = set()
        self.dropped: set[str] = set()  # triggers the game does not understand
        self.report_dropped = True
        self.runtime_errors: dict[str, str] = {}
        self.has_player = True
        self.variables: dict[str, Decimal] = {}
        self.show = lambda number: format(number, "f")
        self.debug: list[str] = []
        self.errors: list[str] = []
        self.filename = ""
        self.lines: list[str] = []
        self._said: set[int] = set()  # lines of the file that already wrote something

    # --- running a file ---
    def run(self, filename: str, data: bytes) -> tuple[list[str], list[str]]:
        """Run one file; return the lines it adds to debug.log and to error.log."""
        assert data.startswith(b"\xef\xbb\xbf")
        text = data.decode("utf-8-sig")
        self.filename, self.lines = filename, text.splitlines()
        self.debug, self.errors = [], []
        self._said = set()
        for trigger in sorted(self.dropped if self.report_dropped else ()):
            self.errors += [
                f'[12:00:00][E][pdx_persistent_reader.cpp:1]: Error: "Unknown trigger: '
                f'{trigger}, near line: {n}" in file: "run/{filename}" near line: {n}'
                for n, line in enumerate(self.lines, start=1)
                if trigger in line
            ]
        self.debug += self.errors  # the game copies them into debug.log
        self._effects(parse(text.encode()), PLAYER)
        return self.debug, self.errors

    def _line_of(self, text: str) -> int:
        """Return the first line where ``text`` stands alone in its block, or just appears."""
        for wanted in (f"{{ {text} }}", f"{{ always = yes {text} }}", text):
            for number, line in enumerate(self.lines, start=1):
                if wanted in line:
                    return number
        return 0

    def _next_line_with(self, text: str) -> int:
        for number, line in enumerate(self.lines, start=1):
            if text in line and number not in self._said:
                self._said.add(number)
                return number
        raise AssertionError(f"no line left with {text}")

    def _effects(self, block: Block, scope: str) -> None:
        taken = False
        for key, value in block.items():
            if key in ("if", "else_if", "else"):
                if key == "if":
                    taken = False
                if taken:
                    continue
                if key == "else" or self._all(value["limit"], scope):
                    taken = True
                    self._effects(value, scope)
            elif key == "limit":
                continue
            elif key in ("debug_log", "error_log"):
                number = self._next_line_with(f'{key} = "{value}"')
                text = re.sub(
                    r"\[GetGlobalVariable\('(\w+)'\)\.GetValue\]",
                    lambda m: self.show(self.variables[m.group(1)]),
                    value,
                )
                text = f"file: run/{self.filename} line: {number}: {text}"  # [T]
                if key == "error_log":
                    line = f"[12:00:00][E][jomini_effect_impl.cpp:444]: {text}"
                    self.errors.append(line)
                    self.debug.append(line)  # the game copies it there [T]
                else:
                    self.debug.append(f"[12:00:00][D][jomini_effect_impl.cpp:444]: {text}")
            elif key == "set_global_variable":
                number = self.numbers.get(script_text(value["value"]))
                if number is not None:
                    self.variables[value["name"]] = Decimal(number)
            elif key == "change_global_variable":
                self.variables[value["name"]] *= value["multiply"]
            elif key == "remove_global_variable":
                del self.variables[value]
            elif isinstance(value, Block) and (":" in key or key.startswith("root.")):
                self._effects(value, key)
            else:
                raise AssertionError(f"unexpected effect {key}")

    # --- triggers ---
    def _all(self, block: Block, scope: str) -> bool:
        return all(self._trigger(k, v, scope) for k, v in self._known(block))

    def _known(self, block: Block):
        return [(k, v) for k, v in block.items() if entry_text(k, v) not in self.dropped]

    def _trigger(self, key, value, scope: str) -> bool:
        if key == "always":
            return value is True
        if key == "OR":
            return any(self._trigger(k, v, scope) for k, v in self._known(value))
        if key == "exists" and value == "this":
            return True  # in observe mode, a character led by the AI [T]
        if key == "exists" and entry_text(key, value) not in self.truth:
            return value not in self.missing_scopes
        if key == "is_alive" and scope == PLAYER and "is_alive = yes" not in self.truth:
            return True
        if key == "is_ai" and scope == PLAYER:
            return value is not self.has_player
        if key == "has_global_variable":
            return value in self.variables
        if key.startswith("global_var:"):
            number = self.variables[key.removeprefix("global_var:")]
            return number < value.value if value.op == "<" else number >= value.value
        text = entry_text(key, value)
        if text in self.runtime_errors:
            n = self._line_of(text)
            self.errors += [
                "[12:00:00][E][jomini_script_system.cpp:3]: Script system error!",
                f"  Error: {self.runtime_errors[text]}",
                f"  Script location: file: run/{self.filename} line: {n}",
            ]
            return False
        return self.truth[f"{scope}|{text}" if f"{scope}|{text}" in self.truth else text]
