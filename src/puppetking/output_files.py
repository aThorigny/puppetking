"""Record of the files Puppet King wrote in an output folder.

An output folder also holds files that are not Puppet King's to delete: guardian
backups of the player's own saves, saves the guardian moved out of ``save games``,
or files the user copied there. A file name proves nothing, so each file written by
a run is recorded in ``puppetking-files.jsonl`` with its size, modification time and
file id. A file is recognised only while all of these still match; everything else
is left alone by :mod:`puppetking.cleanup`. The file id tells a copy from the file
itself: a copy keeps the name, size and modification time, but gets a new id.

The record is append-only JSON Lines. A line that is damaged, missing or unknown
only means that one more file is left alone.
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import platform
import re
import stat
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Self

from . import status

RECORD_FILE = "puppetking-files.jsonl"
RECORD_SCHEMA = 1
GUARDIAN_DIR = "_guardian_backup"

# The only paths a record can name. Anything else in the record is ignored, so a
# damaged or hand-edited record cannot point outside these places.
_PATHS: dict[str, re.Pattern[str]] = {
    "save": re.compile(r"[A-Za-z0-9_\-]+\.ck3"),
    "capture": re.compile(r"captures/[A-Za-z0-9_\-]+\.(?:jpg|png)"),
    "archive": re.compile(r"[A-Za-z0-9_\-]+\.ck3\.gz"),
    "partial": re.compile(r"[A-Za-z0-9_\-]+\.ck3\.gz\.[A-Za-z0-9_]+\.part"),
}
KINDS: tuple[str, ...] = tuple(_PATHS)
_RUN_RE = re.compile(r"\d{8}-\d{6}-\d+")
_FILE_ATTRIBUTE_REPARSE_POINT = 0x400
_ERROR_ACCESS_DENIED = 5


def _now() -> datetime:
    return datetime.now().astimezone()


def _host() -> str:
    """Short hash of the computer name: process ids only mean something on one computer."""
    return hashlib.sha256(platform.node().casefold().encode("utf-8")).hexdigest()[:12]


@dataclass(frozen=True)
class OutputFile:
    """One file written by a run.

    ``run`` identifies the Python process that wrote the file, so that all the games
    of one series belong to the same run. ``original_size`` and ``original_sha256``
    are set for archives only. ``file_id`` is the ``st_ino`` of the file (its file index
    on Windows), or ``None`` when the file system gives none.
    """

    path: str
    kind: str
    size: int
    mtime_ns: int
    run: str
    at: str
    pid: int
    pid_started: float | None
    host: str
    original_size: int | None = None
    original_sha256: str | None = None
    file_id: int | None = None

    @property
    def name(self) -> str:
        return self.path.rsplit("/", 1)[-1]

    @property
    def key(self) -> str:
        """The path as the file system compares it (case-insensitive on Windows)."""
        return os.path.normcase(self.path)

    @property
    def written(self) -> datetime:
        return datetime.fromisoformat(self.at)

    def to_dict(self) -> dict[str, Any]:
        data = {key: value for key, value in asdict(self).items() if value is not None}
        return {"v": RECORD_SCHEMA, **data}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Self:
        """Build an entry from a record line; raise ``ValueError`` when it is not valid."""
        if data.get("v") != RECORD_SCHEMA:
            raise ValueError("unsupported record version")
        started = data.get("pid_started")
        entry = cls(
            path=_typed(data, "path", str),
            kind=_typed(data, "kind", str),
            size=_typed(data, "size", int),
            mtime_ns=_typed(data, "mtime_ns", int),
            run=_typed(data, "run", str),
            at=_typed(data, "at", str),
            pid=_typed(data, "pid", int),
            pid_started=float(started) if isinstance(started, (int, float)) else None,
            host=_typed(data, "host", str),
            original_size=_typed(data, "original_size", int, optional=True),
            original_sha256=_typed(data, "original_sha256", str, optional=True),
            file_id=_typed(data, "file_id", int, optional=True),
        )
        entry.validate()
        return entry

    def validate(self) -> None:
        pattern = _PATHS.get(self.kind)
        if pattern is None or pattern.fullmatch(self.path) is None:
            raise ValueError(f"not a file Puppet King records: {self.path!r} ({self.kind})")
        if _RUN_RE.fullmatch(self.run) is None:
            raise ValueError(f"invalid run: {self.run!r}")
        if self.written.tzinfo is None:
            raise ValueError("the time has no UTC offset")


def _typed(data: Mapping[str, Any], key: str, kind: type, *, optional: bool = False) -> Any:
    value = data.get(key)
    if value is None and optional:
        return None
    if isinstance(value, bool) or not isinstance(value, kind):
        raise ValueError(f"invalid field {key!r}")
    return value


# --- writing ------------------------------------------------------------------
_current: tuple[int, str, float | None] | None = None


def _current_run() -> tuple[int, str, float | None]:
    """Return ``(pid, run, pid_started)`` of this process."""
    global _current
    pid = os.getpid()
    if _current is None or _current[0] != pid:
        run = f"{_now().strftime('%Y%m%d-%H%M%S')}-{pid}"
        _current = (pid, run, status.current_process_start())
    return _current


def record_file(folder: str | Path, path: str | Path, kind: str) -> OutputFile:
    """Record that this process wrote ``path`` inside ``folder``.

    Raises ``ValueError`` when the path is not one Puppet King writes, or ``OSError``
    when the file or the record cannot be accessed.
    """
    root = Path(folder)
    st = os.lstat(path)
    pid, run, started = _current_run()
    entry = OutputFile(
        path=Path(path).relative_to(root).as_posix(),
        kind=kind,
        size=st.st_size,
        mtime_ns=st.st_mtime_ns,
        run=run,
        at=_now().isoformat(timespec="seconds"),
        pid=pid,
        pid_started=started,
        host=_host(),
        file_id=st.st_ino or None,
    )
    append_entry(root, entry)
    return entry


def append_entry(root: Path, entry: OutputFile) -> None:
    """Append ``entry`` to the record of ``root``."""
    entry.validate()
    target = root / RECORD_FILE
    if not is_plain_or_missing(target):
        raise OSError(f"{RECORD_FILE} is not a regular file")
    line = json.dumps(entry.to_dict(), separators=(",", ":")) + "\n"
    with target.open("a+b") as f:
        if f.seek(0, os.SEEK_END) > 0:
            f.seek(-1, os.SEEK_END)
            if f.read(1) != b"\n":  # line cut short by a crash
                line = "\n" + line
        f.write(line.encode("utf-8"))


# --- reading ------------------------------------------------------------------
def read_record(root: Path) -> list[OutputFile]:
    """Return the valid entries of the record in writing order, or ``[]`` without one."""
    target = root / RECORD_FILE
    if not is_plain_or_missing(target):
        raise OSError(f"{RECORD_FILE} is not a regular file")
    try:
        text = target.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return []
    entries: list[OutputFile] = []
    for line in text.splitlines():
        try:
            data = json.loads(line)
            if isinstance(data, dict):
                entries.append(OutputFile.from_dict(data))
        except (ValueError, OverflowError, RecursionError):
            continue
    return entries


# --- checks before touching a file ----------------------------------------------
def _is_link(st: os.stat_result) -> bool:
    """True for a symbolic link, a junction, or any other Windows reparse point."""
    attributes = getattr(st, "st_file_attributes", 0)
    return stat.S_ISLNK(st.st_mode) or bool(attributes & _FILE_ATTRIBUTE_REPARSE_POINT)


def is_plain_or_missing(path: Path) -> bool:
    """True when ``path`` is a regular file (not a link) or does not exist."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return True
    return stat.S_ISREG(st.st_mode) and not _is_link(st)


def check_folder(folder: str | Path) -> Path:
    """Return the real path of an output folder that may be cleaned.

    Raises ``OSError`` when it does not exist, or ``ValueError`` when it cannot be
    an output folder: the root of a drive, or ``save games`` and anything inside it.
    """
    root = Path(folder).resolve(strict=True)
    if not root.is_dir():
        raise NotADirectoryError(f"not a folder: {root}")
    if root == root.parent:
        raise ValueError(f"refusing to clean the root of a drive: {root}")
    if any(part.casefold() == "save games" for part in root.parts):
        raise ValueError(f"refusing to clean a 'save games' folder: {root}")
    return root


def check_file(root: Path, entry: OutputFile) -> str | None:
    """Return ``None`` when the file on disk is still the recorded one, else why not.

    The reason is ``"missing"`` when there is no such file any more. Call this again
    right before each change: a new run can replace a file at any time.
    """
    parent = root
    try:
        for part in entry.path.split("/")[:-1]:
            parent = parent / part
            st = os.lstat(parent)
            if _is_link(st) or not stat.S_ISDIR(st.st_mode):
                return f"{part} is a link, not a folder"
        st = os.lstat(root / entry.path)
    except FileNotFoundError:
        return "missing"
    except OSError as exc:
        return f"cannot be checked ({exc.strerror or type(exc).__name__})"
    if _is_link(st) or not stat.S_ISREG(st.st_mode):
        return "a link, not a regular file"
    if st.st_nlink > 1:
        return "the same file also exists under another name (hard link)"
    if entry.file_id is not None and st.st_ino != entry.file_id:
        return "replaced or copied since Puppet King wrote it"
    if entry.kind != "partial" and (st.st_size, st.st_mtime_ns) != (entry.size, entry.mtime_ns):
        return "changed since Puppet King wrote it"
    return None


def session_in_folder(root: Path) -> bool:
    """True when a game session is running in ``root`` or was not restored.

    The guardian keeps copies of the player's own saves in ``_guardian_backup``
    during a session, and leaves them there when something went wrong.
    """
    backup = root / GUARDIAN_DIR
    try:
        st = os.lstat(backup)
    except FileNotFoundError:
        return False
    if _is_link(st) or not stat.S_ISDIR(st.st_mode):
        return True
    with os.scandir(backup) as entries:
        return next(entries, None) is not None


def _access_denied(pid: int) -> bool:
    """True when Windows says that ``pid`` exists but may not be looked at."""
    if os.name != "nt":
        return False
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel32.OpenProcess(status._PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if handle:
        kernel32.CloseHandle(handle)
        return False
    return ctypes.get_last_error() == _ERROR_ACCESS_DENIED


def why_in_use(entry: OutputFile) -> str | None:
    """Return why the run of ``entry`` may still be going on, or ``None`` when it ended."""
    if entry.host != _host():
        return "written on another computer: its run may still be going on"
    current = status._process_start(entry.pid)
    if current is None:
        return "its run may still be going on" if _access_denied(entry.pid) else None
    if entry.pid_started is not None and abs(current - entry.pid_started) > 0.01:
        return None  # the process id now belongs to another program
    return "its run is still going on"


def remove_file(root: Path, entry: OutputFile) -> str | None:
    """Delete a recorded file after checking it again; return why it was kept, or ``None``."""
    problem = check_file(root, entry)
    if problem is not None:
        return problem
    try:
        os.unlink(root / entry.path)
    except FileNotFoundError:
        return "missing"
    except PermissionError:
        return "open in another program, or read-only"
    except OSError as exc:
        return f"cannot be deleted ({exc.strerror or type(exc).__name__})"
    return None


__all__ = [
    "GUARDIAN_DIR",
    "KINDS",
    "RECORD_FILE",
    "OutputFile",
    "append_entry",
    "check_file",
    "check_folder",
    "read_record",
    "record_file",
    "remove_file",
    "session_in_folder",
    "why_in_use",
]
