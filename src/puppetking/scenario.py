"""No-code scenarios: read a ``.ck3test.toml`` file and refuse it when it is invalid.

A scenario is a list of steps, run in order in the game. Each step does one thing (a
console command or a Puppet King action) and can then check values in a save, the
console reply, the screen or ``error.log``. There is deliberately no variable, loop or
condition, and nothing in a scenario can run Python code or a system command.

Nothing here launches the game or imports a Windows-only module, so files can be
checked on any platform. :mod:`puppetking.scenario_run` runs a loaded scenario.
"""

from __future__ import annotations

import datetime
import difflib
import json
import math
import os
import re
import tomllib
from collections.abc import Iterable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from . import dates
from .console_rules import (
    EXIT_COMMANDS,
    LOAD_COMMANDS,
    SAVE_COMMANDS,
    can_be_typed,
    command_word,
    split_commands,
)
from .save_errors import SaveError
from .toml_lines import KeyPath, key_lines, nearest_line

__all__ = [
    "SUFFIX",
    "Expectation",
    "Problem",
    "Scenario",
    "ScenarioFileError",
    "Step",
    "check_setup",
    "load_scenario",
    "parse_scenario",
]

SUFFIX = ".ck3test.toml"
PLAYER = "player"

# --- vocabulary (schemas/ck3test.schema.json lists the same keys, checked by a test) ---
TOP_KEYS = ("name", "description", "save", "mods", "ai", "fresh_save", "step")
ACTIONS = (
    "run",
    "advance",
    "advance_to",
    "wait_for_text",
    "save",
    "shortcut",
    "reload",
)
#: Keys that change an action, and the actions they go with.
ACTION_OPTIONS: Mapping[str, tuple[str, ...]] = {
    "within_days": ("wait_for_text",),
    "every_days": ("wait_for_text",),
    "timeout": ("run", "advance", "advance_to", "save", "reload"),
}
STEP_KEYS = (*ACTIONS, *ACTION_OPTIONS, "name", "expect")
COMPARISONS = (
    "equals",
    "not_equals",
    "at_least",
    "at_most",
    "between",
    "about",
    "contains",
    "not_contains",
    "exists",
)
TEXT_CHECKS = ("reply_contains", "reply_equals", "screen_contains")
LOG_CHECKS = ("no_new_errors", "no_mod_errors")
VALUE_KEYS = ("character", "field", "path")
EXPECT_KEYS = (
    *VALUE_KEYS,
    *COMPARISONS,
    "tolerance",
    "in_save",
    "change_from",
    *TEXT_CHECKS,
    *LOG_CHECKS,
    "label",
)

SKILLS = ("diplomacy", "martial", "stewardship", "intrigue", "learning", "prowess")
_NUMBER_COMPARISONS = ("equals", "not_equals", "at_least", "at_most", "between", "about")
#: Character fields and the kind of value they hold.
FIELDS: Mapping[str, str] = {
    "gold": "number",
    "prestige": "number",
    "piety": "number",
    "stress": "number",
    "health": "number",
    **dict.fromkeys(SKILLS, "number"),
    "culture": "number",
    "faith": "number",
    "dynasty_house": "number",
    "alive": "flag",
    "first_name": "text",
    "birth": "text",
    "death_date": "text",
    "traits": "list",
}
FIELD_COMPARISONS: Mapping[str, tuple[str, ...]] = {
    "number": _NUMBER_COMPARISONS,
    "flag": ("equals",),
    "text": ("equals", "not_equals", "contains", "not_contains"),
    "list": ("contains", "not_contains"),
}

# Words people try first, and the key that does what they mean.
_TOP_ALIASES = {
    "steps": "step",
    "title": "name",
    "mod": "mods",
    "enabled_mods": "mods",
    "starting_save": "save",
    "start_save": "save",
}
_STEP_ALIASES = {
    "command": "run",
    "cmd": "run",
    "console": "run",
    "effect": "run",
    "days": "advance",
    "tick_day": "advance",
    "date": "advance_to",
    "until": "advance_to",
    "text": "wait_for_text",
    "wait": "wait_for_text",
    "expect_text": "wait_for_text",
    "max_days": "within_days",
    "step_days": "every_days",
    "key": "shortcut",
    "label": "name",
    "check": "expect",
    "checks": "expect",
    "assert": "expect",
    "expects": "expect",
}
_EXPECT_ALIASES = {
    "equal": "equals",
    "is": "equals",
    "==": "equals",
    "=": "equals",
    "not_equal": "not_equals",
    "!=": "not_equals",
    ">=": "at_least",
    ">": "at_least",
    "min": "at_least",
    "minimum": "at_least",
    "<=": "at_most",
    "<": "at_most",
    "max": "at_most",
    "maximum": "at_most",
    "approx": "about",
    "has": "contains",
    "screen": "screen_contains",
    "reply": "reply_contains",
    "response": "reply_contains",
    "since": "change_from",
    "save": "in_save",
    "name": "label",
    "trait": "field",
    "char": "character",
}
_FIELD_ALIASES = {
    "money": "gold",
    "trait": "traits",
    "name": "first_name",
    "house": "dynasty_house",
}

_SAVE_STEP_RE = re.compile(r"[A-Za-z0-9_-]+")
_SAVE_NAME_BAD_RE = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
_MOD_RE = re.compile(r'mod/[^\\/:*?"<>|\x00-\x1f]+\.mod')
_SHORTCUT_RE = re.compile(r"[A-Za-z0-9_]+")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_PATH_LIKE_RE = re.compile(r"\s*(?:[A-Za-z]:|[\\/])")
_RUN_FILE_RE = re.compile(r"run\s+(\S.*)", re.IGNORECASE)
#: A file inside the run folder: no drive, no leading slash, no ".." part.
_RUN_FOLDER_FILE_RE = re.compile(r"(?![\\/])(?!.*:)(?!(?:.*[\\/])?\.\.(?:[\\/]|$)).+")
_MAX_SHOWN = 20
# Only used once Python refused to convert a number of more than 4300 digits.
_LONG_NUMBER_RE = re.compile(r"\d[0-9a-fA-Fox_]{1000}")


@dataclass(frozen=True)
class Problem:
    """One reason to refuse a scenario file, with its line and a suggested fix."""

    line: int
    message: str
    fix: str | None = None


class ScenarioFileError(ValueError):
    """Raised for a scenario file that cannot be run. ``problems`` lists every reason."""

    def __init__(self, path: str | Path, problems: Sequence[Problem], source: str = "") -> None:
        self.path = Path(path)
        self.problems = tuple(sorted(problems, key=lambda p: p.line))
        source_lines = source.splitlines()
        blocks: list[str] = []
        for problem in self.problems[:_MAX_SHOWN]:
            block = f"{path}:{problem.line}: {problem.message}"
            if 0 < problem.line <= len(source_lines) and source_lines[problem.line - 1].strip():
                block += f"\n    {source_lines[problem.line - 1].strip()}"
            if problem.fix:
                block += f"\n  fix: {problem.fix}"
            blocks.append(block)
        hidden = len(self.problems) - len(blocks)
        if hidden > 0:
            blocks.append(f"... and {hidden} more problem(s)")
        super().__init__("\n".join(blocks))


@dataclass(frozen=True)
class Expectation:
    """One check of a step. ``kind`` is ``value``, or the name of a text or log check."""

    kind: str
    line: int
    label: str
    text: str = ""
    character: int | Literal["player"] | None = None
    field: str | None = None
    path: tuple[str | int, ...] = ()
    comparison: str = ""
    expected: Any = None
    tolerance: float = 0.0
    in_save: str = ""
    change_from: str | None = None


@dataclass(frozen=True)
class Step:
    """One ``[[step]]``: at most one action, then its checks. ``index`` starts at 1."""

    index: int
    line: int
    action: str | None = None
    value: Any = None
    name: str | None = None
    within_days: int = 0
    every_days: int = 1
    timeout: float | None = None
    expect: tuple[Expectation, ...] = ()

    @property
    def title(self) -> str:
        """Short text naming the step in progress lines and reports."""
        return f"step {self.index}: {self.name or self._describe()}"

    def _describe(self) -> str:
        if self.action is None:
            return "check"
        if self.action == "advance":
            return f"advance {self.value} day{'s' if self.value > 1 else ''}"
        if self.action == "advance_to":
            return f"advance to {self.value}"
        if self.action == "wait_for_text":
            return f"wait for {self.value!r}"
        if self.action == "reload":
            return "reload the starting save"
        return f"{self.action} {self.value}"


@dataclass(frozen=True)
class Scenario:
    """A valid scenario file."""

    path: Path
    name: str
    steps: tuple[Step, ...]
    description: str = ""
    save: str | None = None
    mods: tuple[str, ...] = ()
    ai: bool = False
    fresh_save: bool = True
    source: str = field(default="", repr=False, compare=False)
    lines: Mapping[KeyPath, int] = field(default_factory=dict, repr=False, compare=False)

    @property
    def screen_line(self) -> int | None:
        """Line of the first step that reads the screen, or ``None``."""
        for step in self.steps:
            if step.action in ("wait_for_text", "reload"):
                return step.line
            for item in step.expect:
                if item.kind == "screen_contains":
                    return item.line
        return None


# --- helpers -----------------------------------------------------------------
def _toml(value: Any) -> str:
    """Write ``value`` as TOML, for the suggested fixes."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, list | tuple):
        return f"[{', '.join(_toml(item) for item in value)}]"
    if isinstance(value, datetime.date):
        return f'"{value.year}.{value.month}.{value.day}"'
    return str(value)


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> bool:
    return _is_int(value) or (isinstance(value, float) and math.isfinite(value))


def _closest(word: str, known: Iterable[str]) -> str | None:
    by_lower = {item.casefold(): item for item in known}
    found = difflib.get_close_matches(word.casefold(), by_lower, n=1, cutoff=0.6)
    return by_lower[found[0]] if found else None


def _a_list(words: Iterable[str]) -> str:
    return ", ".join(words)


# --- validation --------------------------------------------------------------
class _Reader:
    """Turns the parsed TOML into a :class:`Scenario`, collecting every problem."""

    def __init__(self, path: Path, source: str, data: dict[str, Any]) -> None:
        self.path = path
        self.source = source
        self.data = data
        self.lines = key_lines(source)
        self.problems: list[Problem] = []
        self.save_names: list[str] = []

    def problem(self, path: KeyPath, message: str, fix: str | None = None) -> None:
        self.problems.append(Problem(nearest_line(self.lines, path), message, fix))

    # -- single values
    def text(self, path: KeyPath, value: Any, example: str) -> str | None:
        key = path[-1]
        if not isinstance(value, str):
            fix = f'{key} = "{example}"'
            if not isinstance(value, dict | list):
                quoted = value if isinstance(value, datetime.date) else str(value)
                fix = f"put quotes around the text: {key} = {_toml(quoted)}"
            self.problem(path, f'"{key}" must be a text between quotes', fix)
            return None
        if not value.strip():
            self.problem(path, f'"{key}" is empty', f'{key} = "{example}"')
            return None
        if _CONTROL_RE.search(value):
            self.problem(
                path,
                f'"{key}" must be a single line, without tabs or other control characters',
                f"{key} = {_toml(' '.join(_CONTROL_RE.sub(' ', value).split()))}",
            )
            return None
        return value.strip()

    def whole(self, path: KeyPath, value: Any, example: int) -> int | None:
        key = path[-1]
        if _is_int(value) and value >= 1:
            return value
        fix = f"{key} = {example}"
        with suppress(TypeError, ValueError, OverflowError):
            number = float(value)
            if not isinstance(value, bool) and number >= 1:
                fix = f"{key} = {int(number)}"
        self.problem(path, f'"{key}" must be a whole number, 1 or more, without quotes', fix)
        return None

    def flag(self, path: KeyPath, value: Any, *, default: bool) -> bool:
        if isinstance(value, bool):
            return value
        self.problem(
            path,
            f'"{path[-1]}" must be true or false, without quotes',
            f"{path[-1]} = {_toml(str(value).casefold() in ('true', 'yes', '1'))}",
        )
        return default

    def unknown_keys(
        self,
        base: KeyPath,
        table: Mapping[str, Any],
        known: Sequence[str],
        aliases: Mapping[str, str],
        where: str,
        elsewhere: Mapping[str, str],
    ) -> None:
        for key in table:
            if key in known:
                continue
            meant = aliases.get(key.casefold())
            if meant is None and key in elsewhere:
                fix = elsewhere[key]
            else:
                meant = meant or _closest(key, known)
                fix = f'did you mean "{meant}"?' if meant else f"use one of: {_a_list(known)}"
            self.problem((*base, key), f'unknown key "{key}" {where}', fix)

    # -- file
    def read(self) -> Scenario | None:
        data = self.data
        inside_step = "write [[step]] on the line above, so that it belongs to a step"
        self.unknown_keys(
            (),
            data,
            TOP_KEYS,
            _TOP_ALIASES,
            "at the top of the file",
            dict.fromkeys((*STEP_KEYS, *EXPECT_KEYS), inside_step),
        )
        stem = self.path.name.removesuffix(SUFFIX)
        name = stem
        if "name" in data:
            name = self.text(("name",), data["name"], "My event gives 100 gold") or stem
            if _PATH_LIKE_RE.match(name):
                self.problem(("name",), '"name" must not start like a file path', None)
        description = data.get("description", "")
        if not isinstance(description, str):
            self.text(("description",), description, "What this test checks")
            description = ""
        save = self._starting_save() if "save" in data else None
        mods = self._mods() if "mods" in data else ()
        ai = "ai" in data and self.flag(("ai",), data["ai"], default=False)
        fresh = "fresh_save" not in data or self.flag(
            ("fresh_save",), data["fresh_save"], default=True
        )
        steps = self._steps()
        self.problems.extend(_date_problems(steps, None, self.lines))
        if self.problems:
            return None
        return Scenario(
            path=self.path,
            name=name,
            description=description.strip(),
            save=save,
            mods=mods,
            ai=ai,
            fresh_save=fresh,
            steps=steps,
            source=self.source,
            lines=self.lines,
        )

    def _starting_save(self) -> str | None:
        value = self.text(("save",), self.data["save"], "MyMod_Test_1066_09_15")
        if value is None:
            return None
        base = re.split(r"[\\/]", value)[-1]
        if base.casefold().endswith(".ck3"):
            base = base[:-4]
        if base != value or _SAVE_NAME_BAD_RE.search(value) or not value.strip("."):
            good = _SAVE_NAME_BAD_RE.sub("", base).strip(". ") or "MyMod_Test_1066_09_15"
            self.problem(
                ("save",),
                '"save" is the name of a save in the "save games" folder, '
                "without a folder and without .ck3",
                f"save = {_toml(good)}",
            )
            return None
        return value

    def _mods(self) -> tuple[str, ...]:
        value = self.data["mods"]
        if not isinstance(value, list):
            fix = f"mods = {_toml([value])}" if isinstance(value, str) else None
            self.problem(("mods",), '"mods" must be a list', fix or 'mods = ["mod/my_mod.mod"]')
            return ()
        for index, mod in enumerate(value):
            if isinstance(mod, str) and _MOD_RE.fullmatch(mod):
                continue
            good = "my_mod"
            if isinstance(mod, str):
                last = re.split(r"[\\/]", mod.strip())[-1].removesuffix(".mod")
                good = _SAVE_NAME_BAD_RE.sub("", last) or good
            self.problem(
                ("mods", index),
                "a mod is written as its descriptor file, mod/<name>.mod, "
                "as found in the mod folder of the CK3 user directory",
                _toml(f"mod/{good}.mod"),
            )
        return tuple(mod for mod in value if isinstance(mod, str))

    # -- steps
    def _steps(self) -> tuple[Step, ...]:
        value = self.data.get("step")
        if value is None:
            if "steps" not in self.data:
                self.problem((), "this file has no step", 'add a line [[step]], then run = "..."')
            return ()
        if isinstance(value, dict):
            self.problem(("step",), "a step is written with two brackets on each side", "[[step]]")
            return ()
        if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
            self.problem(("step",), '"step" is not a value', "write [[step]] on its own line")
            return ()
        if not value:
            self.problem(("step",), "this file has no step", "write [[step]] on its own line")
        return tuple(self._step(index, table) for index, table in enumerate(value))

    def _step(self, position: int, table: dict[str, Any]) -> Step:
        base: KeyPath = ("step", position)
        top_only = "move this line above the first [[step]]"
        self.unknown_keys(
            base,
            table,
            STEP_KEYS,
            _STEP_ALIASES,
            "in this step",
            {
                **dict.fromkeys(EXPECT_KEYS, "write it in a check: expect = [ { ... } ]"),
                **dict.fromkeys(TOP_KEYS, top_only),
            },
        )
        actions = [key for key in table if key in ACTIONS]
        for extra in actions[1:]:
            self.problem(
                (*base, extra),
                f'a step does one thing, and this one already has "{actions[0]}"',
                "write [[step]] on the line above to start a new step",
            )
        action = actions[0] if actions else None
        value = self._action_value(base, action, table[action]) if action else None
        if not table:
            self.problem(base, "this step is empty", "add an action, for example: advance = 30")
        elif action is None and "expect" not in table and set(table) <= set(STEP_KEYS):
            self.problem(
                base,
                "this step does nothing",
                f"add one of: {_a_list(ACTIONS)}, or checks with expect = [ ... ]",
            )
        for key, allowed in ACTION_OPTIONS.items():
            if key in table and action not in allowed:
                self.problem(
                    (*base, key),
                    f'"{key}" only goes with {_a_list(allowed)}',
                    f"remove {key}",
                )
        within = every = None
        if action == "wait_for_text":
            if "within_days" in table:
                within = self.whole((*base, "within_days"), table["within_days"], 30)
            else:
                self.problem(
                    (*base, action),
                    '"wait_for_text" needs a limit in game days',
                    "add a line: within_days = 30",
                )
            if "every_days" in table:
                every = self.whole((*base, "every_days"), table["every_days"], 1)
        name = None
        if "name" in table:
            name = self.text((*base, "name"), table["name"], "Fire the event")
        timeout = None
        if "timeout" in table:
            timeout = table["timeout"]
            if not _is_number(timeout) or timeout <= 0:
                self.problem(
                    (*base, "timeout"),
                    '"timeout" must be a number of real seconds, more than 0',
                    "timeout = 300",
                )
                timeout = None
        expect: tuple[Expectation, ...] = ()
        if "expect" in table:
            expect = self._expect(base, action, value, table["expect"])
        return Step(
            index=position + 1,
            line=nearest_line(self.lines, base),
            action=action,
            value=value,
            name=name,
            within_days=within or 1,
            every_days=every or 1,
            timeout=timeout,
            expect=expect,
        )

    def _action_value(self, base: KeyPath, action: str, value: Any) -> Any:
        path = (*base, action)
        if action == "run":
            command = self.text(path, value, "run my_event.txt")
            return self._command(path, command) if command else None
        if action == "advance":
            return self.whole(path, value, 30)
        if action == "advance_to":
            return self._date(path, value)
        if action == "wait_for_text":
            return self.text(path, value, "My Event")
        if action == "save":
            return self._save_step(path, value)
        if action == "shortcut":
            name = self.text(path, value, "character_finder")
            if name is not None and not _SHORTCUT_RE.fullmatch(name):
                self.problem(
                    path,
                    '"shortcut" is a name from game/gui/shortcuts.shortcuts, not a key',
                    'shortcut = "character_finder"',
                )
            return name
        if value is not True:
            self.problem(path, '"reload" can only be true', "reload = true")
        return True

    def _command(self, path: KeyPath, command: str) -> str | None:
        """Refuse the commands that a step does better, also after a ``;``."""
        if not can_be_typed(command):
            self.problem(
                path,
                "the console cannot take an emoji or an invisible character",
                f"run = {_toml(''.join(ch for ch in command if can_be_typed(ch)))}",
            )
            return None
        if all(self._command_part(path, part) for part in split_commands(command)):
            return command
        return None

    def _command_part(self, path: KeyPath, command: str) -> bool:
        word = command_word(command)
        rest = " ".join(command.split(None, 1)[1:]).strip()
        if word == "tick_day":
            days = rest if rest.isdecimal() and int(rest) else "1"
            self.problem(
                path,
                "tick_day does not wait for the days to pass",
                f"advance = {days}",
            )
            return False
        if word == "save":
            # Also without a name: the game would pick one, maybe that of a player's save.
            good = re.sub(r"[^A-Za-z0-9_-]+", "_", rest).strip("_") or "after"
            self.problem(
                path,
                "a save written by a console command cannot be checked",
                f"save = {_toml(good)}",
            )
            return False
        if word in SAVE_COMMANDS:
            self.problem(
                path,
                f"with {word}, the game chooses the file and may overwrite one of your saves",
                'save = "after", in its own step',
            )
            return False
        if word in LOAD_COMMANDS:
            self.problem(
                path,
                f"{word} is refused: a scenario only plays its starting save",
                "reload = true, to go back to the starting save",
            )
            return False
        if word in EXIT_COMMANDS:
            self.problem(
                path,
                f"{word} would close the game before the end of the test",
                "remove this step: the game is closed after the last one",
            )
            return False
        if word == "run" and not _RUN_FOLDER_FILE_RE.fullmatch(rest.strip('"')):
            self.problem(
                path,
                "run <file> only runs a file of the run folder of the CK3 user directory",
                'name the file from inside that folder: run = "run my_event.txt"',
            )
            return False
        return True

    def _date(self, path: KeyPath, value: Any) -> str | None:
        if isinstance(value, str):
            with suppress(ValueError):
                dates.parse(value)
                return value.strip()
        fix = 'advance_to = "1066.10.15"'
        if isinstance(value, datetime.date):
            fix = f"advance_to = {_toml(value)}"
        elif isinstance(value, str):
            numbers = re.findall(r"\d+", value)
            candidate = ".".join(str(int(n)) for n in numbers)
            with suppress(ValueError):
                dates.parse(candidate)
                fix = f"advance_to = {_toml(candidate)}"
        self.problem(
            path,
            '"advance_to" must be a date that exists, year.month.day, between quotes '
            "(the game has no 29 February)",
            fix,
        )
        return None

    def _save_step(self, path: KeyPath, value: Any) -> str | None:
        name = self.text(path, value, "after")
        if name is None:
            return None
        if not _SAVE_STEP_RE.fullmatch(name):
            good = re.sub(r"[^A-Za-z0-9_-]+", "_", name.removesuffix(".ck3")).strip("_")
            self.problem(
                path,
                "the name of a save holds only letters without accents, digits, _ and -",
                f"save = {_toml(good or 'after')}",
            )
            self.save_names.append(name)  # no second problem on the checks that use it
            return None
        if name.casefold() in (known.casefold() for known in self.save_names):
            self.problem(
                path,
                f'another step already makes a save named "{name}"',
                f"save = {_toml(f'{name}_{len(self.save_names) + 1}')}",
            )
            return None
        self.save_names.append(name)
        return name

    # -- checks
    def _expect(
        self, step: KeyPath, action: str | None, value: Any, checks: Any
    ) -> tuple[Expectation, ...]:
        base = (*step, "expect")
        if not isinstance(checks, list) or not checks:
            self.problem(
                base,
                '"expect" must be a list of checks between [ and ]',
                'expect = [ { character = "player", field = "gold", at_least = 100 } ]',
            )
            return ()
        found: list[Expectation] = []
        for index, table in enumerate(checks):
            path = (*base, index)
            if not isinstance(table, dict):
                self.problem(
                    path,
                    "a check is written between { and }",
                    '{ character = "player", field = "gold", at_least = 100 }',
                )
                continue
            before = len(self.problems)
            item = self._check(path, table, action, value)
            if item is not None and len(self.problems) == before:
                found.append(item)
        return tuple(found)

    def _check(
        self, base: KeyPath, table: dict[str, Any], action: str | None, value: Any
    ) -> Expectation | None:
        self.unknown_keys(
            base,
            table,
            EXPECT_KEYS,
            _EXPECT_ALIASES,
            "in this check",
            dict.fromkeys((*ACTIONS, *TOP_KEYS), "write it in a step of its own, not in a check"),
        )
        line = nearest_line(self.lines, base)
        label = None
        if "label" in table:
            label = self.text((*base, "label"), table["label"], "gold after the event")
        subjects = [key for key in table if key in (*TEXT_CHECKS, *LOG_CHECKS)]
        about_value = [
            key
            for key in table
            if key in (*VALUE_KEYS, *COMPARISONS, "tolerance", "in_save", "change_from")
        ]
        if not subjects and not any(key in VALUE_KEYS for key in about_value):
            if set(table) <= set(EXPECT_KEYS):
                self.problem(
                    base,
                    "this check does not say what to look at",
                    'start with character = "player", field = "gold", or with '
                    f"one of: path, {_a_list((*TEXT_CHECKS, *LOG_CHECKS))}",
                )
            return None
        if subjects:
            kind = subjects[0]
            for extra in (*subjects[1:], *about_value):
                self.problem(
                    (*base, extra),
                    f'"{extra}" cannot go with "{kind}" in the same check',
                    "write a second check: { ... }, { ... }",
                )
            return self._text_or_log_check(base, kind, table[kind], line, label, action, value)
        return self._value_check(base, table, line, label)

    def _text_or_log_check(
        self,
        base: KeyPath,
        kind: str,
        value: Any,
        line: int,
        label: str | None,
        action: str | None,
        command: Any,
    ) -> Expectation | None:
        path = (*base, kind)
        if kind in LOG_CHECKS:
            if value is not True:
                self.problem(path, f'"{kind}" can only be true', f"{kind} = true")
            if kind == "no_mod_errors" and not self.data.get("mods"):
                self.problem(
                    path,
                    '"no_mod_errors" needs the list of mods to look at',
                    'add at the top of the file: mods = ["mod/my_mod.mod"]',
                )
            default = "new errors in error.log" if kind == "no_new_errors" else "errors of the mods"
            return Expectation(kind, line, label or default)
        text = self.text(path, value, "My Event")
        if text is None:
            return None
        if kind == "screen_contains":
            return Expectation(kind, line, label or "screen", text=text)
        if action != "run":
            self.problem(
                path,
                f'"{kind}" checks the reply to a console command, and this step has no "run"',
                "move this check to the step that has run = ...",
            )
        return Expectation(kind, line, label or f"reply to {command!r}", text=text)

    def _value_check(
        self, base: KeyPath, table: dict[str, Any], line: int, label: str | None
    ) -> Expectation | None:
        before = len(self.problems)
        character = self._character(base, table)
        name = self._field(base, table) if "field" in table else None
        path = self._save_path(base, table["path"]) if "path" in table else ()
        if "character" in table and "field" not in table and "path" not in table:
            self.problem(
                (*base, "character"),
                "this check does not say what to read on the character",
                'add field = "gold" (or another field)',
            )
        if "field" in table and "path" in table:
            self.problem((*base, "path"), 'use "field" or "path", not both', "remove one of them")
        if "field" in table and "character" not in table:
            self.problem(
                (*base, "field"),
                f'"field" needs a character: "{PLAYER}" or a character id',
                f'character = "{PLAYER}", field = {_toml(table["field"])}',
            )
        kind = FIELDS.get(name) if name else None
        comparison, expected, tolerance = self._comparison(base, table, name, kind)
        in_save, change_from = self._saves(base, table)
        if change_from is not None:
            if kind not in (None, "number"):
                self.problem(
                    (*base, "change_from"),
                    f'"change_from" compares numbers, and "{name}" is not a number',
                    "remove change_from",
                )
            elif comparison and comparison not in _NUMBER_COMPARISONS:
                self.problem(
                    (*base, comparison),
                    f'"{comparison}" cannot check a change',
                    f"use one of: {_a_list(_NUMBER_COMPARISONS)}",
                )
            elif comparison in ("equals", "not_equals") and not _is_number(expected):
                self.problem(
                    (*base, comparison),
                    f'"{comparison}" must be a number when checking a change',
                    f"{comparison} = 100",
                )
        if len(self.problems) > before or comparison is None:
            return None
        if label is None:
            parts = []
            if character is not None:
                parts.append(PLAYER if character == PLAYER else f"character {character}")
            parts.append(name or "/".join(str(part) for part in path))
            label = " ".join(parts)
            if change_from is not None:
                label += f" (change from {change_from!r})"
        return Expectation(
            "value",
            line,
            label,
            character=character,
            field=name,
            path=path,
            comparison=comparison,
            expected=expected,
            tolerance=tolerance,
            in_save=in_save or "",
            change_from=change_from,
        )

    def _character(self, base: KeyPath, table: dict[str, Any]) -> Any:
        if "character" not in table:
            return None
        value = table["character"]
        if value == PLAYER or (_is_int(value) and value >= 0):
            return value
        fix = f'character = "{PLAYER}"'
        if isinstance(value, str) and value.strip().isdecimal():
            fix = f"character = {int(value)}"
        self.problem(
            (*base, "character"),
            f'"character" is "{PLAYER}" (the character you play) or the id of a character '
            "(a number without quotes)",
            fix,
        )
        return None

    def _field(self, base: KeyPath, table: dict[str, Any]) -> str | None:
        value = table["field"]
        if isinstance(value, str) and value in FIELDS:
            return value
        fix = f"use one of: {_a_list(FIELDS)}"
        if isinstance(value, str):
            meant = _FIELD_ALIASES.get(value.casefold()) or _closest(value, FIELDS)
            if meant:
                fix = f'did you mean "{meant}"?'
        self.problem(
            (*base, "field"),
            f"unknown character field {_toml(value)} (for another value, use path)",
            fix,
        )
        return None

    def _save_path(self, base: KeyPath, value: Any) -> tuple[str | int, ...]:
        good = (
            isinstance(value, list)
            and value
            and all((isinstance(part, str) and part) or _is_int(part) for part in value)
        )
        if good:
            return tuple(value)
        fix = 'path = ["landed_titles", "landed_titles", 4001, "holder"]'
        if isinstance(value, str) and value.strip():
            parts = [part for part in re.split(r"[./>\s]+", value) if part]
            fix = f"path = {_toml([int(p) if p.isdecimal() else p for p in parts])}"
        self.problem(
            (*base, "path"),
            '"path" is the list of the keys to follow in the save, from the outside in',
            fix,
        )
        return ()

    def _comparison(
        self, base: KeyPath, table: dict[str, Any], name: str | None, kind: str | None
    ) -> tuple[str | None, Any, float]:
        found = [key for key in table if key in COMPARISONS]
        allowed = FIELD_COMPARISONS[kind] if kind else COMPARISONS
        if not found:
            if set(table) <= set(EXPECT_KEYS):
                self.problem(
                    base,
                    "this check does not say which value is expected",
                    f"add one of: {_a_list(allowed)}",
                )
            return None, None, 0.0
        for extra in found[1:]:
            self.problem(
                (*base, extra),
                f'one check compares once, and this one already has "{found[0]}"',
                "use between = [low, high], or write a second check",
            )
        key = found[0]
        path = (*base, key)
        expected = table[key]
        if key not in allowed:
            self.problem(
                path,
                f'"{key}" does not work with the field "{name}"',
                f"use one of: {_a_list(allowed)}",
            )
            return None, None, 0.0
        tolerance = 0.0
        if key == "about":
            tolerance = table.get("tolerance")
            if "tolerance" not in table:
                self.problem(
                    path,
                    '"about" needs the accepted difference',
                    f"about = {expected}, tolerance = 1",
                )
                return None, None, 0.0
            if not _is_number(tolerance) or tolerance < 0:
                self.problem(
                    (*base, "tolerance"), '"tolerance" must be a number, 0 or more', "tolerance = 1"
                )
                return None, None, 0.0
        elif "tolerance" in table:
            self.problem(
                (*base, "tolerance"),
                '"tolerance" only goes with "about"',
                f"about = {_toml(expected)}, tolerance = {_toml(table['tolerance'])}",
            )
        return (
            (key, expected, tolerance)
            if self._good_value(path, expected, kind)
            else (
                None,
                None,
                0.0,
            )
        )

    def _good_value(self, path: KeyPath, expected: Any, kind: str | None) -> bool:
        key = path[-1]
        if key == "between":
            if (
                isinstance(expected, list)
                and len(expected) == 2
                and all(_is_number(item) for item in expected)
                and expected[0] <= expected[1]
            ):
                return True
            self.problem(
                path, '"between" takes two numbers, the lowest first', "between = [100, 200]"
            )
            return False
        if key in ("at_least", "at_most", "about") or (kind == "number" and key != "exists"):
            if _is_number(expected):
                return True
            fix = f"{key} = 100"
            if isinstance(expected, str):
                with suppress(ValueError):
                    if math.isfinite(float(expected)):
                        fix = f"{key} = {expected.strip()}"
            self.problem(path, f'"{key}" must be a number, without quotes', fix)
            return False
        if key == "exists" or kind == "flag":
            if isinstance(expected, bool):
                return True
            self.problem(path, f'"{key}" must be true or false here', f"{key} = true")
            return False
        if kind in ("text", "list"):
            return self.text(path, expected, "brave") is not None
        if isinstance(expected, str | bool) or _is_number(expected):
            return True
        self.problem(path, f'"{key}" must be a text, a number, true or false', f"{key} = 100")
        return False

    def _saves(self, base: KeyPath, table: dict[str, Any]) -> tuple[str | None, str | None]:
        """Names of the save to read and of the earlier save to compare with."""
        if not self.save_names:
            self.problem(
                base,
                "this check reads a save, and no step has made one yet",
                'add save = "after" to this step, or a step with save = "after" before it',
            )
            return None, None
        in_save: str | None = self.save_names[-1]
        change_from: str | None = None
        if "in_save" in table:
            in_save = self._known_save((*base, "in_save"), table["in_save"])
        if "change_from" in table:
            change_from = self._known_save((*base, "change_from"), table["change_from"])
            if change_from is not None and change_from == in_save:
                self.problem(
                    (*base, "change_from"),
                    f'the check reads the save "{in_save}" and compares it with itself',
                    "make another save after the change, then check that one",
                )
        return in_save, change_from

    def _known_save(self, path: KeyPath, value: Any) -> str | None:
        name = self.text(path, value, self.save_names[-1])
        if name is None or name in self.save_names:
            return name
        meant = _closest(name, self.save_names)
        self.problem(
            path,
            f'no earlier step makes a save named "{name}"',
            f'did you mean "{meant}"?' if meant else f"use one of: {_a_list(self.save_names)}",
        )
        return None


def _date_problems(
    steps: Iterable[Step], start: str | None, lines: Mapping[KeyPath, int]
) -> list[Problem]:
    """Find each ``advance_to`` that asks for a day already passed, from ``start`` if known."""
    problems: list[Problem] = []
    current = start
    for step in steps:
        if step.value is None:
            continue
        if step.action == "reload":
            current = start
        elif step.action == "advance" and current is not None:
            current = dates.add_days(current, step.value)
        elif step.action == "advance_to":
            if current is not None and dates.days_between(current, step.value) < 0:
                problems.append(
                    Problem(
                        nearest_line(dict(lines), ("step", step.index - 1, "advance_to")),
                        f"the game is already at {current} when this step starts, "
                        "and time cannot go back",
                        "use a later date",
                    )
                )
            else:
                current = step.value
    return problems


# --- TOML syntax errors --------------------------------------------------------
_TOML_ERROR_RE = re.compile(r"(.*?) \(at (?:line (\d+), column \d+|end of document)\)", re.DOTALL)
_PAIR_RE = re.compile(r"""\s*([\w-]+)\s*=\s*([^\s"'\[{#][^#]*?)\s*(?:#.*)?""")
_QUOTES = str.maketrans("“”„«»‘’", '"""""\'\'')


def _syntax_problem(source: str, error: tomllib.TOMLDecodeError) -> Problem:
    """Explain a TOML error in plain words, with the usual fix."""
    source_lines = source.splitlines() or [""]
    match = _TOML_ERROR_RE.match(str(error))
    detail = match.group(1) if match else str(error)
    line = int(match.group(2)) if match and match.group(2) else len(source_lines)
    line = min(max(line, 1), len(source_lines))
    text = source_lines[line - 1]
    if match and not match.group(2):
        while line > 1 and not text.strip():
            line -= 1
            text = source_lines[line - 1]

    def problem(message: str, fix: str) -> Problem:
        return Problem(line, message, fix)

    pair = _PAIR_RE.fullmatch(text)
    straight = text.translate(_QUOTES)
    if straight != text and '"' not in text and "'" not in text:
        return problem("curly quotes are not accepted", straight.strip())
    if "overwrite" in detail or "mutate" in detail:
        return problem(
            "this key is already set just above",
            "if this is another action, write [[step]] on the line above",
        )
    if "twice" in detail:
        return problem("a step is written with two brackets on each side", "[[step]]")
    if text.strip().startswith("[[") and "]]" not in text:
        return problem("a step is written with two brackets on each side", "[[step]]")
    if "\\" in text and ("Unescaped" in detail or "Invalid hex" in detail):
        return problem(
            "a backslash has a special meaning between double quotes",
            "use / instead of \\, or put the text between single quotes: '...'",
        )
    if pair is not None:
        value = pair.group(2)
        message = "a text needs quotes around it"
        if value.casefold() in ("true", "false"):
            message = "true and false are written in lowercase, without quotes"
            fix = f"{pair.group(1)} = {value.casefold()}"
        else:
            fix = f"{pair.group(1)} = {_toml(value.strip())}"
        try:
            tomllib.loads(f"key = {value}")
        except tomllib.TOMLDecodeError:
            return problem(message, fix)
    if "{" in text and text.count("{") > text.count("}"):
        return problem(
            "a check between { and } must fit on one line", "join the lines, or remove a {"
        )
    if (text.count('"') - text.count('\\"')) % 2:
        return problem("a quote is missing on this line", 'close the text with "')
    if "Unclosed array" in detail:
        return problem("a list is not closed", "add the missing ] or a comma between two items")
    return Problem(line, f"this line is not valid TOML: {detail}", None)


def _read_source(path: Path, shown: str | Path) -> str:
    try:
        data = path.read_bytes()
    except OSError as exc:
        reason = "file not found" if isinstance(exc, FileNotFoundError) else exc.strerror or exc
        raise ScenarioFileError(shown, [Problem(1, f"cannot read the file: {reason}")]) from exc
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        line = data.count(b"\n", 0, exc.start) + 1
        raise ScenarioFileError(
            shown,
            [
                Problem(
                    line,
                    "the file is not saved as UTF-8",
                    "in your text editor, choose Save As, then the UTF-8 encoding",
                )
            ],
        ) from exc


def parse_scenario(source: str, path: str | Path = f"scenario{SUFFIX}") -> Scenario:
    """Check the text of a scenario file and return it as a :class:`Scenario`.

    Raises :class:`ScenarioFileError` listing every problem found, each with its line
    and a suggested fix. ``path`` only names the file in messages.
    """
    try:
        data = tomllib.loads(source)
        reader = _Reader(Path(path), source, data)
        scenario = reader.read()
    except tomllib.TOMLDecodeError as exc:
        raise ScenarioFileError(path, [_syntax_problem(source, exc)], source) from exc
    except RecursionError:
        raise ScenarioFileError(
            path, [Problem(1, "too many lists or tables inside each other")]
        ) from None
    except ValueError as exc:
        number = _LONG_NUMBER_RE.search(source)
        if number is None:
            raise
        line = source.count("\n", 0, number.start()) + 1
        raise ScenarioFileError(
            path, [Problem(line, "a number has too many digits")], source
        ) from exc
    if scenario is None:
        raise ScenarioFileError(path, reader.problems, source)
    return scenario


def load_scenario(path: str | os.PathLike[str]) -> Scenario:
    """Read and check a scenario file without launching the game.

    Raises :class:`ScenarioFileError` when the file cannot be read or is invalid.
    """
    file = Path(path)
    return parse_scenario(_read_source(file, file), file)


# --- checks that need the player's computer ------------------------------------
def check_setup(
    scenario: Scenario,
    user_dir: Path,
    *,
    save: str | None = None,
    missing_screen: Sequence[str] = (),
) -> None:
    """Check that the files a scenario needs exist, before the game is launched.

    Looks in the CK3 user directory for the starting save (``save`` when given, else
    the one of the file), the mod descriptors and the files used by ``run <file>``.
    ``missing_screen`` lists the missing packages of the screen extra. Raises
    :class:`ScenarioFileError`; reads files only.
    """
    problems: list[Problem] = []
    lines = dict(scenario.lines)

    def missing(path: KeyPath, what: str, folder: Path, pattern: str, wanted: str) -> None:
        names = [item.name for item in folder.glob(pattern)] if folder.is_dir() else []
        meant = _closest(wanted, names)
        fix = f'did you mean "{meant}"?' if meant else f"check the name in {folder}"
        problems.append(Problem(nearest_line(lines, path), what, fix))

    start: str | None = None
    name = save or scenario.save
    if name is None:
        problems.append(
            Problem(
                1,
                "this scenario does not say which save to start from",
                'add save = "MyMod_Test_1066_09_15" above the first [[step]], or pass --save',
            )
        )
    else:
        folder = user_dir / "save games"
        file = folder / f"{name}.ck3"
        if file.is_file():
            start = _start_date(file)
        else:
            missing(("save",), f'starting save "{name}" not found', folder, "*.ck3", f"{name}.ck3")
    for index, mod in enumerate(scenario.mods):
        if not (user_dir / mod).is_file():
            missing(("mods", index), f"mod {mod} not found", user_dir / "mod", "*.mod", mod[4:])
    for step in scenario.steps:
        match = _RUN_FILE_RE.fullmatch(step.value) if step.action == "run" else None
        if match is None:
            continue
        wanted = match.group(1).strip().strip('"')
        if not (user_dir / "run" / wanted).is_file():
            missing(
                ("step", step.index - 1, "run"),
                f"file {wanted} not found in the run folder",
                user_dir / "run",
                "*.txt",
                wanted,
            )
    if start is not None:
        problems.extend(_date_problems(scenario.steps, start, lines))
    if missing_screen and scenario.screen_line is not None:
        problems.append(
            Problem(
                scenario.screen_line,
                f"this step reads the screen, and packages are missing: {_a_list(missing_screen)}",
                'pip install "puppetking[screen]"',
            )
        )
    if problems:
        raise ScenarioFileError(scenario.path, problems, scenario.source)


def _start_date(file: Path) -> str | None:
    """Date of a text save, or ``None`` (binary saves are read by the game only)."""
    from .save import Save

    try:
        date = Save.open(file).meta.date
        if date is not None:
            dates.parse(date)
    except (OSError, SaveError, ValueError):
        return None
    return date
