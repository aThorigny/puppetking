"""Resolve CK3 mod descriptors and match error.log lines to mod files.

This module is pure Python (no Windows, pytest, or ``puppetking.game`` imports).
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path, PurePosixPath, PureWindowsPath

_PATH_LINE_RE = re.compile(r'^\s*path\s*=\s*"([^"]*)"', re.MULTILINE)
_IN_FILE_RE = re.compile(r'in file: "([^"]+)"')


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


def named_file(line: str) -> str | None:
    """Relative path named by the `in file: "<path>"` part of an error.log line.

    Slashes are normalized to ``/``. A line without that part, with an absolute path, or
    with a ".." part gives None.
    """
    match = _IN_FILE_RE.search(line)
    if match is None:
        return None
    raw_rel = match.group(1)
    posix = PurePosixPath(raw_rel.replace("\\", "/"))
    win = PureWindowsPath(raw_rel)
    if posix.is_absolute() or win.is_absolute() or win.drive:
        return None
    if not posix.parts or ".." in posix.parts:
        return None
    return str(posix)


def mod_errors(lines: Iterable[str], mod_dirs: Iterable[Path]) -> list[str]:
    """Keep the error.log lines that name a file of one of the mods.

    A line matches when its `in file: "<relative path>"` part names a file that
    exists in one of mod_dirs. A line without that part, with an absolute path,
    or with a ".." part never matches. Order and duplicates are kept.
    """
    dirs = [Path(d) for d in mod_dirs]
    if not dirs:
        return []

    matched: list[str] = []
    for line in lines:
        rel = named_file(line)
        if rel is None:
            continue
        if any((d / rel).is_file() for d in dirs):
            matched.append(line)
    return matched
