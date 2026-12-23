"""A lock between processes, held by the system rather than by the presence of a file.

Windows and Linux release such a lock as soon as its process ends, however it ends, so a
process that was killed never blocks the next one. The lock file names its holder, only for
messages, and is deleted when the lock is released. A file left by a killed process is
taken over.
"""

from __future__ import annotations

import errno
import json
import os
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any

from .output_files import is_plain_or_missing

POLL_SECONDS = 0.25
# Far after the text: on Windows, no one else can read a locked byte.
_LOCKED_BYTE = 1 << 20
_BUSY = {errno.EACCES, errno.EAGAIN, errno.EDEADLK}


class LockBusy(Exception):
    """Another process holds the lock. ``holder`` is what it wrote, or empty."""

    def __init__(self, holder: Mapping[str, Any]):
        super().__init__("locked by another process")
        self.holder = holder


def _try_lock(fd: int) -> bool:
    """Lock the file without waiting; return ``False`` when it is already locked."""
    try:
        if os.name == "nt":
            import msvcrt

            os.lseek(fd, _LOCKED_BYTE, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        if exc.errno in _BUSY:
            return False
        raise
    return True


def _unlock_and_close(fd: int) -> None:
    if os.name == "nt":  # closing is enough, but Windows may then take its time
        import msvcrt

        with suppress(OSError):
            os.lseek(fd, _LOCKED_BYTE, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    os.close(fd)


def _is_current(fd: int, path: Path) -> bool:
    """False when the file was deleted by its last holder after it was opened here."""
    if os.name == "nt":  # an open file cannot be deleted
        return True
    try:
        return os.path.samestat(os.fstat(fd), os.stat(path))
    except FileNotFoundError:
        return False


def read_holder(path: Path) -> dict[str, Any]:
    """Return what the holder of the lock wrote, or an empty dictionary."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def _open(path: Path) -> int:
    """Open or create the lock file, never shared with the processes started from here."""
    if not is_plain_or_missing(path):
        raise OSError(f"{path} is not a regular file")
    tries = 5 if os.name == "nt" else 1  # Windows may refuse while the file is being deleted
    while True:
        tries -= 1
        try:
            return os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
        except PermissionError:
            if not tries:
                raise
            time.sleep(0.1)


def _acquire(path: Path) -> int | None:
    """Return the open, locked file, or ``None`` when another process has it."""
    fd = _open(path)
    try:
        if _try_lock(fd):
            if _is_current(fd, path):
                return fd
            _unlock_and_close(fd)
            return None
    except BaseException:
        os.close(fd)
        raise
    os.close(fd)
    return None


@contextmanager
def file_lock(path: Path, holder: Mapping[str, Any], wait: float) -> Iterator[None]:
    """Hold the lock ``path`` inside the ``with`` block; ``holder`` is written in it.

    Raises :class:`LockBusy` when another process still has it after ``wait`` seconds.
    """
    deadline = time.monotonic() + wait
    while (fd := _acquire(path)) is None:
        if time.monotonic() >= deadline:
            raise LockBusy(read_holder(path))
        time.sleep(POLL_SECONDS)
    try:
        with suppress(OSError):  # only for messages: a full disk must not prevent a restoration
            os.ftruncate(fd, 0)
            os.lseek(fd, 0, os.SEEK_SET)
            os.write(fd, json.dumps(dict(holder)).encode("utf-8"))
        yield
    finally:
        # Windows cannot delete an open file, so a process that opened it meanwhile keeps
        # it. Elsewhere it is deleted while still locked: see _is_current.
        if os.name != "nt":
            with suppress(OSError):
                os.unlink(path)
        _unlock_and_close(fd)
        if os.name == "nt":
            with suppress(OSError):
                os.unlink(path)
