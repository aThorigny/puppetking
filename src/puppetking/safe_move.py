"""Move files into the output folder without losing the file already there.

The output folder can hold saves that belong to the player: the guardian moves every
save that appeared during a run there, including one written by the player after a crash.
A file is therefore replaced only when it is known to come from an earlier run. Any other
file is renamed to ``<name>_kept<N>`` first.

The saves written by runs are listed in ``puppetking-saves.json``, with their size and
modification time, so that running a script again does not pile up copies. A missing or
damaged list only means that more files are kept.
"""

from __future__ import annotations

import errno
import json
import os
import shutil
from contextlib import suppress
from pathlib import Path

SAVES_RECORD = "puppetking-saves.json"
_ERROR_NOT_SAME_DEVICE = 17


def fingerprint(path: Path) -> tuple[int, int]:
    """Return the size and modification time of ``path``."""
    st = path.stat()
    return (st.st_size, st.st_mtime_ns)


def name_taken(path: Path) -> bool:
    """True when something has this name, even a broken link.

    Unlike ``os.path.lexists``, raises ``OSError`` when that cannot be known.
    """
    try:
        os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return False
    return True


def free_name(path: Path) -> Path:
    """Return the first ``<stem>_kept<N><suffix>`` next to ``path`` that does not exist."""
    n = 1
    while True:
        candidate = path.with_name(f"{path.stem}_kept{n}{path.suffix}")
        if not name_taken(candidate):
            return candidate
        n += 1


def _read_record(folder: Path) -> dict[str, tuple[int, int]]:
    try:
        data = json.loads((folder / SAVES_RECORD).read_text(encoding="utf-8"))
        return {str(name): (int(size), int(mtime)) for name, (size, mtime) in data.items()}
    except (OSError, ValueError, TypeError, AttributeError, OverflowError, RecursionError):
        return {}


def record_run_save(path: Path) -> None:
    """Note that ``path`` was written by a run and may be replaced by a later one."""
    folder = path.parent
    record = {
        name: known
        for name, known in _read_record(folder).items()
        if name.casefold() != path.name.casefold() and (folder / name).is_file()
    }
    record[path.name] = fingerprint(path)
    temporary = folder / f"{SAVES_RECORD}.{os.getpid()}.tmp"  # two runs never share it
    try:
        temporary.write_text(json.dumps(record, indent=1), encoding="utf-8")
        os.replace(temporary, folder / SAVES_RECORD)
    except BaseException:
        with suppress(OSError):
            temporary.unlink()
        raise


def is_run_save(path: Path) -> bool:
    """True when ``path`` is a save written by a run and has not changed since."""
    try:
        current = fingerprint(path)
    except OSError:
        return False
    return any(
        name.casefold() == path.name.casefold() and known == current
        for name, known in _read_record(path.parent).items()
    )


def _copy_to_other_drive(src: Path, dest: Path) -> None:
    """Move ``src`` to another drive; ``dest`` only appears once the copy is complete."""
    partial = free_name(dest.with_name(f"{dest.name}.part"))
    try:
        shutil.copy2(src, partial)
        os.replace(partial, dest)
    except BaseException:
        with suppress(OSError):
            partial.unlink()
        raise
    try:
        src.unlink()
    except OSError:
        dest.unlink()  # still open in the game: keep a single copy, the caller tries again
        raise


def _other_drive(exc: OSError) -> bool:
    """True when ``exc`` says that a rename cannot cross drives (``EXDEV``, Windows error 17)."""
    return exc.errno == errno.EXDEV or getattr(exc, "winerror", None) == _ERROR_NOT_SAME_DEVICE


def move_file(src: Path, dest: Path) -> Path | None:
    """Move ``src`` to ``dest``; return the new path of the file that was there, if kept.

    A save written by an earlier run is replaced. When the move fails, ``src`` stays in
    place, a kept file gets its name back, and the call can be repeated.
    """
    kept: Path | None = None
    if name_taken(dest) and not is_run_save(dest):
        kept = free_name(dest)
        os.rename(dest, kept)
    try:
        try:
            os.replace(src, dest)
        except OSError as exc:
            if not _other_drive(exc):
                raise
            _copy_to_other_drive(src, dest)
    except BaseException:
        with suppress(OSError):
            if kept is not None and not name_taken(dest):
                os.rename(kept, dest)
        raise
    return kept
