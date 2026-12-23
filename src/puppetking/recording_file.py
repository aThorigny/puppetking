"""Write a recording as a scenario file (``.ck3test.toml``) or as a Python script.

Every doubtful place is written as a ``# CHECK:`` comment where it happened, and their
number is in the name of the test, which reports show. A command that has no exact
equivalent is never dropped silently.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from .console_key import DEFAULT_CONSOLE_SCANCODE
from .recording import Entry, Item, Loaded, Note, days_of, save_name_of
from .scenario import SUFFIX, ScenarioFileError, _toml, parse_scenario

__all__ = ["Header", "check_text", "count_steps", "render"]

PYTHON_SUFFIX = ".py"
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]+")
_MAX_REPLY = 200
_LOADED = (
    "a save was loaded here, or the game went back to the menu. If it was the starting save, "
    "replay it with {reload}. If not, the steps below do not start from the right place"
)


@dataclass(frozen=True)
class Header:
    """What a recording started from."""

    title: str
    save: str
    start_date: str | None = None
    mods: tuple[str, ...] = ()
    ai: bool = False
    version: str = ""
    day: str = ""
    finished: bool = True
    user_dir: str | None = None
    console_scancode: int = DEFAULT_CONSOLE_SCANCODE


@dataclass(frozen=True)
class _Step:
    """One action to write, with its comments."""

    action: str
    value: str | int
    comments: tuple[str, ...] = ()


@dataclass(frozen=True)
class _Check:
    text: str


def _one_line(text: str) -> str:
    return _CONTROL_RE.sub(" ", text).strip()


def _reply(text: str) -> str:
    text = _one_line(text)
    return text if len(text) <= _MAX_REPLY else text[: _MAX_REPLY - 1] + "…"


def _unique(name: str, used: set[str]) -> str:
    candidate, count = name, 1
    while candidate.casefold() in used:
        count += 1
        candidate = f"{name}_{count}"
    used.add(candidate.casefold())
    return candidate


def _convert(items: Sequence[Item], reload_text: str) -> list[_Step | _Check]:
    """Turn the typed commands into Puppet King actions."""
    lines: list[_Step | _Check] = []
    saves: set[str] = set()
    for item in items:
        if isinstance(item, Loaded):
            lines.append(_Check(_LOADED.format(reload=reload_text)))
        elif isinstance(item, Note):
            lines.append(_Check(_one_line(item.text)))
        else:
            lines.extend(_convert_entry(item, saves))
    return lines


def _convert_entry(entry: Entry, saves: set[str]) -> list[_Step | _Check]:
    command = _one_line(entry.command)
    checks: list[_Step | _Check] = []
    if command != entry.command.strip() or "\ufffd" in command:
        checks.append(_Check("the next command had characters that could not be read"))
    if entry.refused:
        checks.append(_Check("the game did not accept the next command"))
    comments = (f"reply: {_reply(entry.reply)}",) if entry.reply else ()
    if command.split()[:1] and command.split()[0].casefold() == "tick_day":
        days = days_of(command)
        if days is None:
            checks.append(_Check(f"this command has no equivalent and is not replayed: {command}"))
            return checks
        return [*checks, _Step("advance", days)]
    name = save_name_of(command)
    if name is not None:
        good = re.sub(r"[^A-Za-z0-9_-]+", "_", name.removesuffix(".ck3")).strip("_") or "save"
        good = _unique(good, saves)
        typed = () if good == name else (f"typed: {command}",)
        return [*checks, _Step("save", good, typed)]
    if not command:
        return checks
    refusal = _refusal(command)
    if refusal is not None:
        return [*checks, _Check(f"{refusal}, so this command is not replayed: {command}")]
    return [*checks, _Step("run", command, comments)]


@lru_cache(maxsize=1024)
def _refusal(command: str) -> str | None:
    """Why a scenario may not type ``command``, or ``None``."""
    try:
        parse_scenario(f"[[step]]\nrun = {_toml(command)}\n")
    except ScenarioFileError as exc:
        return exc.problems[0].message
    return None


def count_steps(items: Sequence[Item]) -> tuple[int, int]:
    """Number of actions that will be replayed, and number of places to check."""
    lines = _convert(items, "")
    checks = sum(isinstance(line, _Check) for line in lines)
    return len(lines) - checks, checks


def _introduction(header: Header, checks: int) -> list[str]:
    version = f" {_one_line(header.version)}" if header.version else ""
    day = f" on {_one_line(header.day)}" if header.day else ""
    start = f" ({_one_line(header.start_date)})" if header.start_date else ""
    lines = [
        f"Recorded with Puppet King{version}{day}, from the save {_one_line(header.save)}{start}.",
        "Only the commands typed in the console are here. Mouse clicks, choices in event",
        "windows, keyboard shortcuts and time passed while the game was not paused are not.",
    ]
    if checks:
        lines.append(f"Places to check before you rely on this test: {checks} (search for CHECK).")
    if not header.finished:
        lines.append("CHECK: this recording was not finished, so the end may be missing.")
    return lines


def _title(header: Header, checks: int) -> str:
    state = "recorded" if header.finished else "recording not finished"
    if checks:
        state += f", {checks} to check"
    return f"{_one_line(header.title)} ({state})"


def render(path: Path, header: Header, items: Sequence[Item]) -> str:
    """Text of the file ``path``: a Python script for ``.py``, else a scenario."""
    if path.suffix.casefold() == PYTHON_SUFFIX:
        return _render_python(path, header, items)
    return _render_scenario(header, items)


def _render_scenario(header: Header, items: Sequence[Item]) -> str:
    lines = _convert(items, "reload = true")
    checks = sum(isinstance(line, _Check) for line in lines)
    out = [f"# {line}" for line in _introduction(header, checks)]
    out += ["", f"name = {_toml(_title(header, checks))}", f"save = {_toml(header.save)}"]
    if header.mods:
        out.append(f"mods = {_toml(header.mods)}")
    if header.ai:
        out.append("ai = true")
    out += _body(lines, lambda step: ["[[step]]", f"{step.action} = {_toml(step.value)}"])
    out += [
        "",
        "# This test checks nothing yet. For example, to check a value at the end:",
        "# [[step]]",
        '# save = "end"',
        '# expect = [ { character = "player", field = "gold", at_least = 100 } ]',
    ]
    return "\n".join(out) + "\n"


def _render_python(path: Path, header: Header, items: Sequence[Item]) -> str:
    lines = _convert(items, "game.reload()")
    checks = sum(isinstance(line, _Check) for line in lines)
    # A fixed first line: a save name such as "x coding=utf_7" in a comment of the first
    # two lines would otherwise change how Python reads the rest of the file.
    out = ["# -*- coding: utf-8 -*-", f"# {_title(header, checks)}"]
    out += [f"# {line}" for line in _introduction(header, checks)]
    folder = re.sub(r"[^A-Za-z0-9_-]+", "_", path.stem).strip("_") or "recording"
    arguments = [repr(header.save), f'output="puppetking-results/{folder}"']
    if header.mods:
        arguments.append(f"mods={header.mods!r}")
    if header.ai:
        arguments.append("ai=True")
    if header.user_dir is not None:
        arguments.append(f"user_dir={header.user_dir!r}")
    if header.console_scancode != DEFAULT_CONSOLE_SCANCODE:
        arguments.append(f"console_scancode={header.console_scancode:#04x}")
    out += ["", "from puppetking import Game", ""]
    out.append(f"with Game.launch({', '.join(arguments)}) as game:")
    body = _body(lines, lambda step: [f"game.{step.action}({step.value!r})"])
    if not any(isinstance(line, _Step) for line in lines):
        body.append("pass")
    out += [f"    {line}" if line else "" for line in body[1 if not body[0] else 0 :]]
    return "\n".join(out) + "\n"


def _body(lines: Sequence[_Step | _Check], write: Callable[[_Step], list[str]]) -> list[str]:
    out: list[str] = []
    after_check = False
    for line in lines:
        if not after_check:
            out.append("")
        if isinstance(line, _Check):
            out.append(f"# CHECK: {line.text}")
            after_check = True
            continue
        after_check = False
        out += write(line)
        out += [f"# {comment}" for comment in line.comments]
    return out


def check_text(path: Path, text: str) -> None:
    """Refuse a file that could not be used.

    Raises :class:`~puppetking.scenario.ScenarioFileError` for a scenario, or
    ``SyntaxError`` for a script.
    """
    if path.suffix.casefold() == PYTHON_SUFFIX:
        compile(text, path.name, "exec")
    else:
        parse_scenario(text, path)


def suffix_of(path: Path) -> str | None:
    """Kind of file asked for by its name, or ``None`` when it is neither."""
    name = path.name.casefold()
    for suffix in (SUFFIX, PYTHON_SUFFIX):
        if name.endswith(suffix) and len(name) > len(suffix):
            return suffix
    return None
