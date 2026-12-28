"""Find the mod files that changed, and make sure that the running game uses them.

CK3 reads some changed files again by itself, a few seconds after they are saved. Which ones,
and what it writes in ``debug.log`` when it does, was measured on CK3 1.21.2: see
``docs/measured-facts.md``. Everything else is reported as not known, never as used.

The mod folders are only read. Pure Python: no Windows or ``puppetking.game`` import.
"""

from __future__ import annotations

import os
import re
import time
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

from .debug_log import LogSilent
from .mod_events import _tokens, _Unreadable
from .mods import mod_dir, named_file, script_files, split_entries
from .paradox_text import _TOK_LBRACE, _TOK_RBRACE

if TYPE_CHECKING:
    from .game import Game

__all__ = ["ModFile", "ModFiles", "ModRefresh", "bracket_problem"]

DESCRIPTOR = "descriptor.mod"
SIGN_WAIT = 3.0
"""Seconds left to the game before looking for its lines: they came at most 2 s after a change
of one file, and up to 4 s after a change of seven files at once [T]."""
QUIET_WAIT = 8.0
"""Seconds left to the game for the files it reads without a word. All of them were in use at
the first check, 2.1 to 7.7 s after the change [T]."""
REPLACE_WAIT = 1.5
"""Seconds before a file is called new or deleted: an editor can do both for a moment."""
_DATE_MARGIN = 3_000_000_000  # in nanoseconds: some disks only keep even seconds
_CLOCK_TICK = 50_000_000  # in nanoseconds: the time of a log can be a little behind the disk
_POLL = 1.0
_SILENT_AFTER = 2  # commands without their line in debug.log

# Never read by the game: documents, scripts, and what editors leave behind.
_NOT_GAME_FILES = frozenset(
    {".md", ".py", ".pyc", ".toml", ".ps1", ".bat", ".sh", ".bak", ".tmp", ".swp", ".orig", ".rej"}
)
_NOT_GAME_NAMES = frozenset({"__pycache__", "thumbs.db", "desktop.ini"})
_SCRIPT_FOLDERS = ("common/", "events/", "gui/", "history/")
_LOG_TIME = re.compile(r"^\[(\d{1,2}):(\d{2}):(\d{2})\]")
_DAY = 24 * 60 * 60


class _Kind(NamedTuple):
    """A kind of file measured in the game. ``sign`` is what it writes when it reads one."""

    name: str
    folder: str
    suffix: str
    sign: re.Pattern[str] | None = None


_KINDS = (
    _Kind("event", "events/", ".txt", re.compile(r"\]: Loaded \[\d+\] events from '([^']+)'")),
    _Kind(
        "on_action",
        "common/on_action/",
        ".txt",
        re.compile(r"\[onaction\.cpp:\d+\]: >>> Total of : \d+"),
    ),
    _Kind("localization", "localization/", ".yml", re.compile(r"\]: Reloaded localization\s*$")),
    _Kind(
        "interface",
        "gui/",
        ".gui",
        re.compile(r'\[LoadAssetsGUI\] Loading of "([^"]+)" is complete'),
    ),
    _Kind("scripted effect", "common/scripted_effects/", ".txt"),
    _Kind("scripted trigger", "common/scripted_triggers/", ".txt"),
    _Kind("decision", "common/decisions/", ".txt"),
)


def _kind_of(file: str) -> _Kind | None:
    low = file.lower()
    for kind in _KINDS:
        if low.startswith(kind.folder) and low.endswith(kind.suffix):
            return kind
    return None


def _is_script(file: str) -> bool:
    """Whether the brackets of this file can be checked. Texts have rules of their own."""
    low = file.lower()
    return low.startswith(_SCRIPT_FOLDERS) and low.endswith((".txt", ".gui"))


class _Key(NamedTuple):
    """A file of a mod: its descriptor, and its path in the mod folder."""

    mod: str
    file: str


class _Stamp(NamedTuple):
    size: int
    changed: int  # in nanoseconds


_Scan = Mapping[_Key, _Stamp]


@dataclass(frozen=True)
class ModFile:
    """A changed file. ``file`` is relative to the folder of ``mod``, a descriptor.

    ``kind`` is ``None`` for a kind of file that was not measured in the game.
    """

    file: str
    mod: str
    kind: str | None = None
    reason: str = ""

    def __str__(self) -> str:
        return f"{self.file}: {self.reason}" if self.reason else self.file


@dataclass(frozen=True)
class ModRefresh:
    """What :meth:`Game.refresh_mods` found.

    - ``used``: the game wrote that it read this version.
    - ``unconfirmed``: scripted effects, scripted triggers, and decisions. The game read them
      again each time it was measured, but it writes nothing when it does.
    - ``needs_restart``: a descriptor, or a new or deleted file.
    - ``not_known``: a kind of file, or a way or a moment to save it, that was not measured.
    - ``mistakes``: a bracket or a quote is missing. The game may use such a file without a word.
      Only the changed files are checked, and texts (``.yml``) are not.
    - ``errors``: the entries that the game wrote in ``error.log`` while reading the files.

    A file stays in ``needs_restart`` or ``not_known`` until the game is launched again, and in
    ``mistakes`` until it is corrected.
    """

    used: list[ModFile] = field(default_factory=list)
    unconfirmed: list[ModFile] = field(default_factory=list)
    needs_restart: list[ModFile] = field(default_factory=list)
    not_known: list[ModFile] = field(default_factory=list)
    mistakes: list[ModFile] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def ready(self) -> bool:
        """Whether nothing found stands in the way of a test on the new files."""
        return not (self.needs_restart or self.not_known or self.mistakes)


def bracket_problem(data: bytes) -> str | None:
    """Return what is wrong with the brackets and quotes of a script file, or ``None``.

    CK3 accepts an event file without its last ``}`` and writes nothing about it [T].
    """
    if b"\0" in data:  # UTF-16, for example
        return "not a UTF-8 text file"
    opened: list[int] = []

    def place(offset: int) -> str:
        line = data.count(b"\n", 0, offset) + 1
        return f"line {line}"

    try:
        for token in _tokens(data):
            if token.kind == _TOK_LBRACE:
                opened.append(token.start)
            elif token.kind == _TOK_RBRACE:
                if not opened:
                    return f"{place(token.start)}: '}}' without its '{{'"
                opened.pop()
    except _Unreadable as exc:
        return f"{place(exc.offset)}: {exc}"
    return f"{place(opened[-1])}: '{{' never closed" if opened else None


def _ignored(name: str) -> bool:
    """Whether a file or a folder is never read by the game (``.git``, ``notes.md``...)."""
    return (
        name.startswith((".", "#"))
        or name.endswith("~")
        or name.lower() in _NOT_GAME_NAMES
        or os.path.splitext(name)[1].lower() in _NOT_GAME_FILES
    )


def _walk(folder: Path, skipped: set[Path], prefix: str = "") -> Iterator[tuple[str, _Stamp]]:
    """List the files that the game could read. What disappears meanwhile is left out."""
    try:
        with os.scandir(folder) as found:
            entries = list(found)
    except OSError:
        return
    for entry in entries:
        if _ignored(entry.name):
            continue
        file = prefix + entry.name
        try:
            if entry.is_dir():
                if skipped and Path(entry.path).resolve() in skipped:
                    continue
                yield from _walk(Path(entry.path), skipped, f"{file}/")
                continue
            if not prefix and entry.name.lower() != DESCRIPTOR:
                continue  # beside the folders of the game: only the descriptor counts
            kind = _kind_of(file)
            # On Windows, the listing of a folder can be a little late.
            info = entry.stat() if kind is None else os.stat(entry.path)
        except OSError:
            continue
        yield file, _Stamp(info.st_size, info.st_mtime_ns)


class ModFiles:
    """The files of the enabled mods, and the version of each one that the game holds.

    Made just before the launch. ``skip`` are folders written by the run itself. Raises
    ``ModDescriptorError`` when the folder of a mod cannot be found.
    """

    def __init__(self, user_dir: Path, mods: Sequence[str], skip: Iterable[Path] = ()) -> None:
        self._descriptors = {mod: Path(user_dir) / mod.replace("\\", "/") for mod in mods}
        self.folders = {mod: mod_dir(user_dir, mod) for mod in mods}
        self._skip = {Path(folder).resolve() for folder in skip}
        self._looked = time.time_ns()  # when ``_in_game`` was last compared with the files
        self._in_game: dict[_Key, _Stamp] = dict(self.scan())
        self._restart: dict[_Key, tuple[str, ModFile]] = {}  # the list it belongs to
        self._mistakes: dict[_Key, tuple[_Stamp, ModFile]] = {}
        # Lines of the two logs that an earlier refresh has dealt with
        self.log_mark = 0
        self.error_mark = 0

    def scan(self) -> dict[_Key, _Stamp]:
        """Return the present version of every file."""
        self._scanned = time.time_ns()
        found: dict[_Key, _Stamp] = {}
        for mod, folder in self.folders.items():
            try:
                info = os.stat(self._descriptors[mod])
                found[_Key(mod, "")] = _Stamp(info.st_size, info.st_mtime_ns)
            except OSError:
                pass  # reported as deleted
            for file, stamp in _walk(folder, self._skip):
                found[_Key(mod, file)] = stamp
        return found

    def changed(self, scan: _Scan) -> list[_Key]:
        """Return the files whose version is not the one of the game, and not yet reported."""
        return [
            key
            for key in sorted({*scan, *self._in_game, *self._mistakes})
            if key not in self._restart
            and scan.get(key)
            != (self._mistakes[key][0] if key in self._mistakes else self._in_game.get(key))
        ]

    def loaded(self) -> None:
        """Note the files changed while the game was starting, once it has started.

        It may have read them before the change, and look for changes only later. An event, an
        on-action or an interface file has its line in ``debug.log`` then too, not the others.
        """
        scan = self.scan()
        for key in self.changed(scan):
            kind = _kind_of(key.file)
            if kind is None or key not in scan or key not in self._in_game:
                continue  # needs another launch anyway
            if kind.sign is None or kind.name == "localization":
                reason = "changed while the game was starting: nothing says which version it read"
                self._restart[key] = "not_known", ModFile(key.file, key.mod, kind.name, reason)

    def problems(self) -> list[ModFile]:
        """Check the brackets and quotes of every script file, changed or not."""
        found = []
        for key in sorted(self.scan()):
            problem = self._problem(key)
            if problem is not None:
                kind = _kind_of(key.file)
                name = kind.name if kind is not None else None
                found.append(ModFile(key.file, key.mod, name, problem))
        return found

    def distrust(self, file: ModFile) -> None:
        """Take a file for changed since the launch, so that the next refresh looks at it."""
        key = _Key(file.mod, file.file)
        if key in self._in_game:
            self._in_game[key] = _Stamp(-1, -1)

    def _problem(self, key: _Key) -> str | None:
        if not _is_script(key.file):
            return None
        try:
            return bracket_problem((self.folders[key.mod] / key.file).read_bytes())
        except OSError as exc:
            return f"cannot be read ({exc.strerror or type(exc).__name__})"

    def came_or_went(self, key: _Key, scan: _Scan) -> bool:
        return (key in scan) != (key in self._in_game)

    def sort_out(self, key: _Key, scan: _Scan) -> tuple[str, ModFile]:
        """Return the list of :class:`ModRefresh` for a changed file, before asking the game."""
        kind = _kind_of(key.file)
        name = kind.name if kind is not None else None

        def result(where: str, reason: str = "", file: str = key.file) -> tuple[str, ModFile]:
            return where, ModFile(file, key.mod, name, reason)

        if not key.file:
            return result("needs_restart", "the descriptor of the mod changed", key.mod)
        if key.file.lower() == DESCRIPTOR:
            return result("needs_restart", "the descriptor of the mod changed")
        if key not in scan:
            return result("needs_restart", "deleted or renamed since the launch")
        # First of all: a launch would not make such a file any better.
        problem = self._problem(key)
        if problem is not None:
            return result("mistakes", problem)
        if key not in self._in_game:
            return result("needs_restart", "new since the launch")
        if kind is None:
            return result("not_known", "nobody measured if the game reads such a file again")
        for mod in list(self.folders)[list(self.folders).index(key.mod) + 1 :]:
            if any(k.mod == mod and k.file.lower() == key.file.lower() for k in scan):
                return result("not_known", f"{mod}, loaded later, has the same file")
        if scan[key].changed < self._looked - _DATE_MARGIN:
            return result(
                "not_known",
                "its date is older than the change (a copy put back, for example), "
                "and nobody measured if the game sees that",
            )
        return result("used" if kind.sign is not None else "unconfirmed")

    def settle(
        self, scan: _Scan, sorted_out: Mapping[_Key, tuple[str, ModFile]], marks: tuple[int, int]
    ) -> None:
        """Remember what the game holds now."""
        self._looked = self._scanned
        for key, (where, file) in sorted_out.items():
            self._mistakes.pop(key, None)
            if where in ("needs_restart", "not_known"):
                self._restart[key] = where, file
            elif where == "mistakes":  # the game may hold it: any other version is a change
                self.distrust(file)
                self._mistakes[key] = scan[key], file
            else:
                self._in_game[key] = scan[key]
        self.log_mark, self.error_mark = marks

    def result(
        self, sorted_out: Mapping[_Key, tuple[str, ModFile]], errors: list[str]
    ) -> ModRefresh:
        found = ModRefresh(errors=errors)
        for where, file in sorted_out.values():
            if where in ("used", "unconfirmed"):
                getattr(found, where).append(file)
        for where, file in self._restart.values():
            getattr(found, where).append(file)
        found.mistakes.extend(file for _stamp, file in self._mistakes.values())
        return found


def _not_before(line: str, stamp: _Stamp) -> bool:
    """Whether a line of a log was written since the change, by its time of day.

    The game writes whole seconds: a line of the same second counts. A file dated in the
    future says nothing, and does not refuse the line.
    """
    match = _LOG_TIME.match(line)
    changed = (stamp.changed - _CLOCK_TICK) // 1_000_000_000
    if match is None or changed > time.time():
        return match is not None
    hours, minutes, seconds = map(int, match.groups())
    local = time.localtime(changed)
    gap = hours * 3600 + minutes * 60 + seconds
    gap -= local.tm_hour * 3600 + local.tm_min * 60 + local.tm_sec
    return (gap + _DAY // 2) % _DAY >= _DAY // 2  # also around midnight


def _is_read(key: _Key, stamp: _Stamp, lines: Sequence[str]) -> bool:
    """Whether the game wrote that it read this version of the file."""
    kind = _kind_of(key.file)
    if kind is None or kind.sign is None:
        return False
    for line in lines:
        match = kind.sign.search(line)
        if match is None or not _not_before(line, stamp):
            continue
        if not match.groups() or match.group(1).replace("\\", "/").lower() == key.file.lower():
            return True
    return False


def _places(entry: str) -> list[str]:
    """Return the files that an ``error.log`` entry is about, in lower case."""
    named = named_file(entry)
    return [file.lower() for file in ([named] if named else script_files(entry))]


def _reading_errors(
    before: Sequence[str], during: Sequence[str], changed: Mapping[str, _Stamp]
) -> list[str]:
    """Keep the ``error.log`` entries that come from reading the changed files.

    The game reads a file as soon as it is saved, so its errors can come ``before`` the
    refresh, among those of a test that was still running: only the entries about a changed
    file are taken there. An entry about an older version of a file is left out. In case of
    doubt (same second) it is kept: an error shown once too often is better than a hidden one.
    """
    kept = []
    for entries, started in ((split_entries(before), False), (split_entries(during), True)):
        for entry in entries:
            stamp = next((changed[file] for file in _places(entry) if file in changed), None)
            if (started and stamp is None) or (stamp is not None and _not_before(entry, stamp)):
                kept.append(entry)
    return kept


def refresh(game: Game, files: ModFiles, timeout: float) -> ModRefresh:
    """See :meth:`Game.refresh_mods`."""
    from .game import PilotError

    deadline = time.monotonic() + timeout
    first_error: int | None = None
    while True:
        game._ensure_alive()
        scan = files.scan()
        sorted_out = {key: files.sort_out(key, scan) for key in files.changed(scan)}
        waited = [key for key, (where, _file) in sorted_out.items() if where == "used"]
        quiet = any(where == "unconfirmed" for where, _file in sorted_out.values())
        missing: list[_Key] = []
        if waited or quiet:
            if first_error is None:
                # The game can hold back an error of the test before: not one of these files.
                game._error_probe.flush(15)
                first_error = len(game.errors())
            _leave_time(game, QUIET_WAIT if quiet else SIGN_WAIT)
            missing, late = _wait_for_signs(game, files, scan, waited, deadline)
            if quiet and late and not missing:  # slow: the files without a line may be too
                _leave_time(game, QUIET_WAIT)
        elif any(files.came_or_went(key, scan) for key in sorted_out):
            _leave_time(game, REPLACE_WAIT)
        # Read before looking at the files: what is written later is for the next refresh.
        game.debug_log.read()
        errors = game.errors()
        marks = len(game.debug_log.lines), len(errors)
        if files.scan() == scan:
            break
        if time.monotonic() >= deadline:
            raise PilotError(f"the mod files were still changing after {timeout:.0f} s")
        time.sleep(_POLL)
    if missing:
        names = ", ".join(key.file for key in missing)
        raise PilotError(
            f"no line in debug.log within {timeout:.0f} s says that the game read {names} again: "
            "it may still use the old version; launch it again"
        )
    if first_error is None:
        first_error = len(errors)
    found = _reading_errors(
        errors[files.error_mark : first_error],
        errors[max(first_error, files.error_mark) :],
        {key.file.lower(): scan[key] for key in sorted_out if key in scan},
    )
    files.settle(scan, sorted_out, marks)
    return files.result(sorted_out, found if sorted_out else [])


def _leave_time(game: Game, seconds: float) -> None:
    end = time.monotonic() + seconds
    while (left := end - time.monotonic()) > 0:
        game._ensure_alive()
        time.sleep(min(0.5, left))


def _wait_for_signs(
    game: Game, files: ModFiles, scan: _Scan, waited: list[_Key], deadline: float
) -> tuple[list[_Key], bool]:
    """Wait for the line of each file.

    Returns the files without one at ``deadline``, and whether some lines came late.

    A paused game holds back lines until it writes others: a harmless command is sent, also
    when no line is expected, so that the errors are complete.
    """
    sent: list[str] = []
    start = len(game.debug_log.lines)
    while True:
        game._error_probe.flush(15)
        sent.append(f"run {game._error_probe.last_file}")
        time.sleep(_POLL)
        game.debug_log.read()
        lines = game.debug_log.lines[files.log_mark :]
        missing = [key for key in waited if not _is_read(key, scan[key], lines)]
        if not missing:
            return [], len(sent) > 1
        if len(sent) > _SILENT_AFTER and not game._was_logged(sent[0], start):
            game._note_silence()
            raise LogSilent(
                "debug.log is silent: nothing says whether the game read "
                f"{', '.join(key.file for key in missing)} again; launch it again"
            )
        if time.monotonic() >= deadline:
            return missing, True
