"""List the events of a mod from its files: ``python -m puppetking events``.

The game is not launched, and the mod folder is only read. Pure Python: Windows is only
needed to find the CK3 user folder when ``--user-dir`` is not given.

This is a list, not a check of the files: ck3-tiger finds mistakes in them.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections.abc import Iterable, Iterator
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TextIO

from .mods import ModDescriptorError, mod_dir
from .paradox_text import (
    _TOK_BAD,
    _TOK_LBRACE,
    _TOK_OP,
    _TOK_RBRACE,
    _TOK_STRING,
    _TOK_WORD,
    _TOKEN_RE,
    _UTF8_BOM,
)
from .separate_load import normalize_descriptor
from .user_folder import folder_argument

DEFAULT_TYPE = "character_event"
DEFAULT_SCOPE = "character"
_IDENTIFIER = re.compile(r"[A-Za-z0-9_]+\.[0-9]+")
_TEXT_RE = re.compile(r'^[ \t]*([\w.\-]+):\d*[ \t]*"(.*)"', re.MULTILINE)
_FORMAT_RE = re.compile(r"#[\w;]+ |#!")
_NOT_EVENTS = ("scripted_trigger", "scripted_effect")
_SHOWN_FIELDS = ("type", "hidden", "scope")
_TITLE_FIELDS = ("title", "opening")  # a letter has an opening instead of a title
# A block whose name has no dot is an event with a wrong name only if it holds one of these.
_EVENT_FIELDS = {*_SHOWN_FIELDS, "title", "desc", "option", "immediate"}


@dataclass(frozen=True)
class ModEvent:
    """An event as written in a file of the mod.

    ``usable`` is False when ``id`` is not a namespace, a dot, and a number: such a text must
    never be typed in the console. ``title`` is the key of its title in the localization files,
    or None when it has none, or one that depends on conditions.
    """

    id: str
    file: str  # relative to the mod folder, with forward slashes
    line: int
    type: str = DEFAULT_TYPE
    hidden: bool = False
    scope: str = DEFAULT_SCOPE
    usable: bool = True
    title: str | None = None


@dataclass(frozen=True)
class FileProblem:
    """A file that could not be read to its end. The events found before that are listed."""

    file: str
    message: str


@dataclass(frozen=True)
class ModEvents:
    """The events of a mod, in the order of the files, and the files that are not complete."""

    events: list[ModEvent] = field(default_factory=list)
    problems: list[FileProblem] = field(default_factory=list)

    def duplicates(self) -> dict[str, list[ModEvent]]:
        """Identifiers defined more than once, with every place."""
        places: dict[str, list[ModEvent]] = {}
        for event in self.events:
            places.setdefault(event.id, []).append(event)
        return {name: found for name, found in places.items() if len(found) > 1}


@dataclass(frozen=True)
class _Token:
    kind: int
    text: str
    start: int


class _Unreadable(Exception):
    """The text cannot be followed any further."""

    def __init__(self, message: str, offset: int) -> None:
        super().__init__(message)
        self.offset = offset


def _tokens(data: bytes) -> Iterator[_Token]:
    pos = len(_UTF8_BOM) if data.startswith(_UTF8_BOM) else 0
    while (match := _TOKEN_RE.match(data, pos)) is not None:
        kind = match.lastindex
        assert kind is not None  # noqa: S101  type narrowing: every branch is a group
        start, raw = match.start(kind), match.group(kind)
        if kind == _TOK_BAD and raw == b'"':
            raise _Unreadable("quote never closed", start)
        text = raw.decode("utf-8", "replace")
        yield _Token(kind, text[1:-1] if kind == _TOK_STRING else text, start)
        pos = match.end()


class _Reader:
    """Read one file. Events are added to ``events`` as soon as their block is closed."""

    def __init__(self, data: bytes, file: str) -> None:
        self._data, self._file = data, file
        self.events: list[ModEvent] = []

    def _line(self, offset: int) -> int:
        return self._data.count(b"\n", 0, offset) + 1

    def read(self) -> str | None:
        """Return why the file could not be read to its end, or None."""
        try:
            self._read_file()
        except _Unreadable as exc:
            return f"line {self._line(exc.offset)}: {exc}"
        return None

    def _read_file(self) -> None:
        tokens = _tokens(self._data)
        words: list[_Token] = []  # what stands before the operator or the block
        for token in tokens:
            if token.kind in (_TOK_WORD, _TOK_STRING):
                words.append(token)
            elif token.kind == _TOK_OP and token.text == "=" and words:
                value = next(tokens, None)
                if value is None:
                    raise _Unreadable("nothing after '='", token.start)
                if value.kind == _TOK_LBRACE:
                    self._read_block(tokens, value, self._name(words))
                elif value.kind not in (_TOK_WORD, _TOK_STRING):
                    raise _Unreadable(f"unexpected {value.text!r} after '='", value.start)
                words = []
            elif token.kind == _TOK_LBRACE:
                self._read_block(tokens, token, None)
                words = []
            elif token.kind == _TOK_RBRACE:
                raise _Unreadable("'}' without its '{'", token.start)
            else:
                raise _Unreadable(f"unexpected {token.text!r}", token.start)

    def _name(self, words: list[_Token]) -> _Token | None:
        """Name of the block after ``words``, or None if it is certainly not an event.

        Words on the line of the name belong to it: ``my event.1`` is not ``event.1``.
        """
        last = words[-1]
        line = self._line(last.start)
        same = [word for word in words if self._line(word.start) == line]
        if len(words) > 1 and words[-2].text in _NOT_EVENTS:
            return None
        text = " ".join(word.text for word in same)
        if text.startswith("@") or text == "namespace":
            return None
        return _Token(last.kind, text, same[0].start)

    def _read_block(self, tokens: Iterator[_Token], brace: _Token, name: _Token | None) -> None:
        fields: dict[str, str] = {}
        keys: set[str] = set()
        depth, last, before = 1, None, None
        for token in tokens:
            if token.kind == _TOK_LBRACE:
                depth += 1
            elif token.kind == _TOK_RBRACE:
                depth -= 1
                if depth == 0:
                    break
            elif depth == 1 and token.kind == _TOK_OP and last is not None:
                keys.add(last.text)
            elif (
                depth == 1
                and token.kind in (_TOK_WORD, _TOK_STRING)
                and last is not None
                and last.text == "="
                and last.kind == _TOK_OP
                and before is not None
                and before.text in (*_SHOWN_FIELDS, *_TITLE_FIELDS)
            ):
                fields[before.text] = token.text
            before, last = last, token
        else:
            raise _Unreadable("'{' never closed", brace.start)
        if name is None or ("." not in name.text and not keys & _EVENT_FIELDS):
            return
        self.events.append(
            ModEvent(
                id=name.text,
                file=self._file,
                line=self._line(name.start),
                type=fields.get("type", DEFAULT_TYPE),
                hidden=fields.get("hidden") == "yes",
                scope=fields.get("scope", DEFAULT_SCOPE),
                usable=_IDENTIFIER.fullmatch(name.text) is not None,
                title=fields.get("title") or fields.get("opening"),
            )
        )


def read_events(folder: Path) -> ModEvents:
    """List the events of the mod in ``folder``, from the ``.txt`` files of ``events``.

    A file that cannot be read is named in ``problems``, and the others are still listed.
    """
    found = ModEvents()
    root = Path(folder) / "events"

    def unreadable(exc: OSError) -> None:
        place = Path(exc.filename) if exc.filename else root
        found.problems.append(FileProblem(_relative(place, folder), exc.strerror or str(exc)))

    paths: list[Path] = []
    if root.is_dir():
        for parent, _folders, names in os.walk(root, onerror=unreadable):
            paths += [Path(parent) / name for name in names if name.lower().endswith(".txt")]
    for path in sorted(paths, key=lambda path: _relative(path, folder).lower()):
        file = _relative(path, folder)
        try:
            data = path.read_bytes()
        except OSError as exc:
            unreadable(exc)
            continue
        if b"\0" in data:  # UTF-16, for example: nothing would be found, without a word
            found.problems.append(FileProblem(file, "not a UTF-8 text file"))
            continue
        reader = _Reader(data, file)
        problem = reader.read()
        found.events.extend(reader.events)
        if problem is not None:
            found.problems.append(FileProblem(file, problem))
    return found


def read_titles(
    folder: Path, events: Iterable[ModEvent], language: str = "english"
) -> dict[str, str]:
    """Titles of ``events`` in the localization files of the mod, by identifier.

    The formatting codes of the game are left out. A title that is not in the mod is missing.
    """
    events = list(events)
    wanted = {event.title for event in events if event.title is not None}
    texts: dict[str, str] = {}
    for path in sorted((Path(folder) / "localization").rglob(f"*_l_{language}.yml")):
        try:
            content = path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            continue
        for match in _TEXT_RE.finditer(content):
            if match[1] in wanted:
                texts[match[1]] = _FORMAT_RE.sub("", match[2]).strip()
    return {event.id: texts[event.title] for event in events if texts.get(event.title or "")}


def _relative(path: Path, folder: Path) -> str:
    try:
        return path.relative_to(folder).as_posix()
    except ValueError:
        return path.name


def add_command(subparsers: argparse._SubParsersAction) -> None:
    """Add ``events`` to the main parser."""
    parser = subparsers.add_parser(
        "events",
        help="List the events of a mod from its files (never launches the game)",
        description=(
            "List the events found in the events folder of a mod, without launching the game. "
            "The mod folder is only read. Exit code: 0, or 1 when a file could not be read to "
            "its end (the others are listed), or 2 when the mod was not found."
        ),
    )
    parser.add_argument(
        "--mod", required=True, metavar="mod/NAME.mod", help="mod whose events are listed"
    )
    parser.add_argument("--json", action="store_true", help="write the list as JSON")
    parser.add_argument(
        "--user-dir",
        type=folder_argument,
        default=None,
        metavar="FOLDER",
        help="existing CK3 user folder to use instead of the one in Documents",
    )


def _user_dir(chosen: str | None) -> Path:
    if chosen is not None:
        return Path(chosen)
    from .game import find_user_dir

    return find_user_dir()


def run_command(
    args: argparse.Namespace, out: TextIO | None = None, err: TextIO | None = None
) -> int:
    """Run ``events`` and return its exit code."""
    out = sys.stdout if out is None else out
    err = sys.stderr if err is None else err
    try:
        user_dir = _user_dir(args.user_dir)
        if not user_dir.is_dir():
            raise ModDescriptorError(f"CK3 user folder not found: {user_dir}")
        descriptor = normalize_descriptor(args.mod)
        found = read_events(mod_dir(user_dir, descriptor))
    except (ModDescriptorError, OSError) as exc:
        err.write(f"error: {exc}\n")
        return 2
    lines = _as_json(descriptor, found) if args.json else format_events(found)
    for line in lines:
        out.write(line + "\n")
    for problem in found.problems:
        err.write(f"warning: {problem.file}: {problem.message}; its list may be incomplete\n")
    return 1 if found.problems else 0


def _as_json(descriptor: str, found: ModEvents) -> list[str]:
    data = {
        "mod": descriptor,
        "events": [asdict(event) for event in found.events],
        "problems": [asdict(problem) for problem in found.problems],
    }
    return [json.dumps(data, indent=2)]  # ASCII only: any console can write it


def _printable(text: str) -> str:
    return "".join(ch if ch.isprintable() else "?" for ch in text)


def format_events(found: ModEvents) -> list[str]:
    """Lines shown to the user: the events under their file, then what needs attention."""
    lines: list[str] = []
    file = None
    for event in found.events:
        if event.file != file:
            file = event.file
            lines += [_printable(file)]
        details = [event.type]
        if event.hidden:
            details.append("hidden")
        if event.scope != DEFAULT_SCOPE:
            details.append(f"scope {event.scope}")
        if not event.usable:
            details.append("unusable identifier")
        lines.append(_printable(f"  {event.line:>5}  {event.id}  ({', '.join(details)})"))
    count = len(found.events)
    lines += ["", f"{count} event{'' if count == 1 else 's'}."]
    unusable = [event for event in found.events if not event.usable]
    if unusable:
        lines += ["", "Unusable: an identifier must be a namespace, a dot, and a number."]
        lines += [_printable(f"  {event.id}  {event.file}:{event.line}") for event in unusable]
    if duplicates := found.duplicates():
        lines += ["", "Defined more than once:"]
        for name, places in duplicates.items():
            where = ", ".join(f"{event.file}:{event.line}" for event in places)
            lines.append(_printable(f"  {name}  {where}"))
    return lines
