"""Resolve CK3 mod descriptors and match error.log lines to mod files.

This module is pure Python (no Windows, pytest, or ``puppetking.game`` imports).
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path, PurePosixPath, PureWindowsPath

_PATH_LINE_RE = re.compile(r'^\s*path\s*=\s*"([^"]*)"', re.MULTILINE)
_IN_FILE_RE = re.compile(r'in file: "([^"]+)"')
# A scripted effect without its last "}" [T] (CK3 1.21.2); the line number comes last.
_MISSING_BRACKET_RE = re.compile(r"Missing closing bracket in (\S.{0,400}?) starting at line \d")
# "  Script location: file: events/x.txt line: 12 (x.1:option)", then one line for each
# effect or event that led there, the closest first [T].
_SCRIPT_PLACE_RE = re.compile(r"(?:^|\s)file: ([^\"\n:*?<>|]{1,400}?) line: \d+", re.MULTILINE)
_TIME_RE = re.compile(r"^\[\d{1,2}:\d{2}:\d{2}\]")


class ModDescriptorError(ValueError):
    """A mod descriptor or its folder cannot be read."""


def mod_dir(user_dir: Path, descriptor: str) -> Path:
    """Folder of a mod, read from path="..." in <user_dir>/<descriptor>.

    descriptor is the value given to --ck3-mods, e.g. "mod/my_mod.mod".
    path= may be absolute or relative to user_dir. Raise ModDescriptorError
    (with a short message naming the descriptor) if the descriptor cannot be read
    (OSError), has no path= line, or the folder is not a directory.
    """
    base = Path(user_dir)
    desc_path = base / descriptor.replace("\\", "/")
    try:
        content = desc_path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError as exc:
        raise ModDescriptorError(f"cannot read mod descriptor {descriptor!r}: {exc}") from exc

    match = _PATH_LINE_RE.search(content)
    if match is None:
        raise ModDescriptorError(f"mod descriptor {descriptor!r} has no path= line")

    raw_path = match.group(1).strip()
    if not raw_path:
        raise ModDescriptorError(f"mod descriptor {descriptor!r} has an empty path= value")

    candidate = Path(raw_path.replace("\\", "/"))
    if not candidate.is_absolute():
        candidate = base / candidate

    if not candidate.is_dir():
        raise ModDescriptorError(f"mod folder for {descriptor!r} is not a directory: {candidate}")
    return candidate


def split_entries(lines: Iterable[str]) -> list[str]:
    """Join each ``error.log`` line that starts with a time with the lines that follow it.

    Lines written before the first time are entries of their own. Blank lines are dropped.
    """
    entries: list[str] = []
    timed = False
    for raw in lines:
        line = raw.rstrip()
        if not line.strip():
            continue
        if _TIME_RE.match(line):
            timed = True
            entries.append(line)
        elif timed:
            entries[-1] += "\n" + line
        else:
            entries.append(line)
    return entries


def _relative_file(raw: str) -> str | None:
    posix = PurePosixPath(raw.replace("\\", "/"))
    win = PureWindowsPath(raw)
    if posix.is_absolute() or win.is_absolute() or win.drive:
        return None
    if not posix.parts or ".." in posix.parts:
        return None
    return str(posix)


def named_file(line: str) -> str | None:
    """Relative path named by the `in file: "<path>"` part of an error.log line.

    ``Missing closing bracket in <path> starting at line <n>`` names one too. Slashes are
    normalized to ``/``. A line without that part, with an absolute path, or with a ".." part
    gives None.
    """
    match = _IN_FILE_RE.search(line) or _MISSING_BRACKET_RE.search(line)
    if match is None:
        return None
    return _relative_file(match.group(1))


def script_files(entry: str) -> list[str]:
    """Relative paths of the ``file: <path> line: <n>`` parts of an entry, in order.

    An error made while a script runs has this form: first the place of the error, then the
    scripts that led there.
    """
    found = map(_relative_file, _SCRIPT_PLACE_RE.findall(entry))
    return [path for path in found if path is not None]


def mod_errors(
    lines: Iterable[str], mod_dirs: Iterable[Path], game_files: Path | None = None
) -> list[str]:
    """Keep the errors of ``error.log`` that name a file of one of the mods.

    An error matches when its `in file: "<relative path>"` part names a file that exists in
    one of mod_dirs, or when it happened while running a script of such a file, directly or
    through a script of the game. A part with an absolute path or with a ".." never matches.
    Order and duplicates are kept. An error written on several lines is returned as one line.

    ``game_files`` is the ``game`` folder of the installation. When a mod replaces one of its
    files, an error that only went through that file is left out: the game has errors of its own
    there. An error made in that file itself is kept.
    """
    dirs = [Path(d) for d in mod_dirs]
    if not dirs:
        return []

    def in_mod(rel: str) -> bool:
        return any((d / rel).is_file() for d in dirs)

    def concerns_mod(entry: str) -> bool:
        named = map(named_file, entry.splitlines())
        if any(rel is not None and in_mod(rel) for rel in named):
            return True
        return any(
            in_mod(place)
            and (number == 0 or game_files is None or not (game_files / place).is_file())
            for number, place in enumerate(script_files(entry))
        )

    return [
        " ".join(map(str.strip, entry.splitlines())) if "\n" in entry else entry
        for entry in split_entries(lines)
        if concerns_mod(entry)
    ]
