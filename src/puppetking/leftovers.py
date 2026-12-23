"""Know which runs still have player files to put back, whatever their output folder.

The backup of a run is in its output folder, so a run with another output folder does not see
it. Each session therefore writes a small record in ``%LOCALAPPDATA%\\puppetking\\sessions``,
named after its backup, and removes it once every backed-up file was put back. As long as a
record leads to a backup that still has files to put back, no session starts on the same CK3
user folder: it would back up the files of the stopped run as if they were the player's.

Only the backup says whether its files were put back. A record that was not removed in time is
therefore harmless, and is dropped by the next launch.
"""

from __future__ import annotations

import json
import os
import re
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path

from .guardian import (
    LOCK_WAIT,
    ProcessId,
    RestoreBusy,
    read_snapshot,
    recorded_process,
    same_folder,
)
from .output_files import GUARDIAN_DIR
from .restore_lock import LockBusy, file_lock
from .timing import default_path

SCHEMA = 1
LOCK_NAME = "sessions.lock"
_GUIDE = "'Recovery After a Crash or Interrupted Script' in docs/safety.md"
# The name of a record comes from a backup, which may have been received from someone else.
_ID_RE = re.compile(r"[0-9a-f]{32}")


class LeftoverFiles(FileExistsError):
    """An earlier run of the same CK3 user folder still has player files to put back."""


@dataclass(frozen=True)
class Record:
    """A session, as it wrote it before its first change to the player files."""

    path: Path
    backup: str  # what identifies the backup: see ``guardian.backup_id``
    backup_dir: Path
    user_dir: str
    session: ProcessId


@dataclass(frozen=True)
class Leftover:
    """A record that prevents a launch.

    ``problem`` says why, and what to do. ``process`` is the one that still looks after the
    files, if any. ``record`` is ``None`` when the file cannot be read.
    """

    path: Path
    problem: str
    record: Record | None = None
    process: ProcessId | None = None


@dataclass(frozen=True)
class Found:
    """The records of a user folder: those that prevent a launch, and those of no more use."""

    leftovers: list[Leftover]
    stale: list[tuple[Record, str | None]]  # with the line to log, if any


def folder() -> Path:
    """Return the folder of the records, next to the timing journal."""
    return default_path().parent / "sessions"


@contextmanager
def locked(wait: float = LOCK_WAIT) -> Iterator[None]:
    """Keep every other process from starting a session or restoring by hand meanwhile.

    Without it, two launches could each find no record, and both go on.
    """
    folder().mkdir(parents=True, exist_ok=True)
    me = ProcessId.current()
    try:
        with file_lock(folder() / LOCK_NAME, {"pid": me.pid, "start": me.start}, wait):
            yield
    except LockBusy as exc:
        pid = exc.holder.get("pid")
        who = "another Puppet King process" + (f" (process {pid})" if pid is not None else "")
        raise RestoreBusy(
            f"{who} is starting a session or restoring files: try again in a moment"
        ) from None


def _record_path(backup: str) -> Path | None:
    return folder() / f"{backup}.json" if _ID_RE.fullmatch(backup) else None


def write(backup: str, backup_dir: Path, user_dir: Path) -> None:
    """Record a session of the current process. Raises ``OSError`` when it is not possible."""
    path = _record_path(backup)
    if path is None:
        raise ValueError(f"not the identifier of a backup: {backup!r}")
    me = ProcessId.current()
    data = {
        "v": SCHEMA,
        "backup": backup,
        "backup_dir": os.path.abspath(backup_dir),
        "user_dir": os.path.abspath(user_dir),
        "session": {"pid": me.pid, "start": me.start},
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    try:
        temporary.write_text(json.dumps(data, indent=1), encoding="utf-8")
        os.replace(temporary, path)
    except OSError as exc:
        with suppress(OSError):
            temporary.unlink()
        raise OSError(f"cannot write the record of this session in {path.parent}: {exc}") from exc


def forget(backup: str) -> None:
    """Remove the record of a backup whose files were all put back. Never raises."""
    path = _record_path(backup)
    if path is not None:
        _delete(path)


def _delete(path: Path) -> None:
    for tries_left in reversed(range(5)):  # Windows refuses while another process reads it
        try:
            path.unlink(missing_ok=True)
            return
        except OSError:
            if tries_left:
                time.sleep(0.05)


def _read(path: Path) -> Record | None:
    """Return a record, or ``None`` if it is gone; raise ``ValueError`` or ``OSError``."""
    for tries_left in reversed(range(5)):
        try:
            text = path.read_text(encoding="utf-8")
            break
        except FileNotFoundError:
            return None
        except PermissionError:  # Windows: it is being deleted
            if not tries_left:
                raise
            time.sleep(0.05)
    try:
        data = json.loads(text)
    except RecursionError as exc:
        raise ValueError(str(exc)) from exc
    if not isinstance(data, dict) or data.get("v") != SCHEMA:
        raise ValueError("not a session record of this version")
    names = [data.get(key) for key in ("backup", "backup_dir", "user_dir")]
    if not all(isinstance(name, str) and name and "\0" not in name for name in names):
        raise ValueError("a field is missing")
    backup, backup_dir, user_dir = names
    session = recorded_process(data, "session")
    if session is None or not os.path.isabs(backup_dir) or not os.path.isabs(user_dir):
        raise ValueError("a field is not valid")
    return Record(path, backup, Path(backup_dir), user_dir, session)


def _drive_is_there(path: Path) -> bool:
    """False when ``path`` is on a drive, or behind a link, that cannot be opened now."""
    for place in (path, *path.parents):
        try:
            place.stat()
            return True
        except (FileNotFoundError, NotADirectoryError):
            if os.path.lexists(place):  # a link, or a mounted drive, that leads nowhere
                return False
        except OSError:
            return False
    return False


def restore_command(record: Record) -> str | None:
    """Return the command that puts the files back, or ``None`` if it cannot find the backup."""
    if record.backup_dir.name != GUARDIAN_DIR:
        return None
    return (
        f'python -m puppetking restore "{record.backup_dir.parent}" '
        f'--user-dir "{record.user_dir}"'
    )


def _keeper_of(record: Record, snapshot: dict) -> tuple[ProcessId | None, str]:
    """Return the process that still looks after the files, and what to do."""
    session = record.session
    if session == ProcessId.current():
        return session, (
            "this same process started that session and did not restore its files: close any "
            "open CK3 and call close() on that game again. If close() already gave its report, "
            "end this process and try again: the message then gives the command to run"
        )
    if session.is_alive():
        return session, (
            f"the process that started it is still running (process {session.pid}), and normally "
            "restores the files when it closes its game: let it finish. If its game is already "
            f"closed, look at pilot_log.txt in {record.backup_dir.parent}, end that process, then "
            "try again"
        )
    watcher = recorded_process(snapshot, "watcher")
    if watcher is not None and watcher.is_alive():
        return watcher, (
            f"another Puppet King process (process {watcher.pid}) puts them back once the game "
            "of that run is closed: close any open CK3, then try again in a moment"
        )
    command = restore_command(record)
    if command is None:
        return None, f"see {_GUIDE}"
    return None, (
        f"close CK3, then run: {command} (it shows the plan; --apply does it). If you have played "
        "since and want to keep your files as they are now, delete that backup folder instead"
    )


def _inspect(record: Record) -> Leftover | str | None:
    """Return what prevents a launch; otherwise the line to log, or ``None`` without one."""
    backup_dir = record.backup_dir
    about = (
        "the files of an earlier run were not put back "
        f"(backup: {backup_dir}, CK3 user folder: {record.user_dir})"
    )
    process = record.session if record.session.is_alive() else None
    try:
        snapshot = read_snapshot(backup_dir)
    except (FileNotFoundError, NotADirectoryError):
        if _drive_is_there(backup_dir):
            return f"record of an earlier run dropped, its backup was deleted: {backup_dir}"
        problem = (
            f"{about}: its drive cannot be opened. Connect it and try again. If it will not "
            f"come back, delete {record.path}"
        )
        return Leftover(record.path, problem, record, process)
    except ValueError as exc:
        problem = (
            f"{about}, and the restore command cannot do it: {exc}. See {_GUIDE}, then delete "
            "that backup once your files are as you want them"
        )
        return Leftover(record.path, problem, record, process)
    except OSError as exc:
        problem = (
            f"{about}, and it cannot be read: {exc}. If it will not come back, "
            f"delete {record.path}"
        )
        return Leftover(record.path, problem, record, process)
    if snapshot.get("restored") is True:
        return None
    if isinstance(snapshot.get("id"), str) and snapshot["id"] != record.backup:
        return f"record of an earlier run dropped, its backup was replaced: {backup_dir}"
    process, advice = _keeper_of(record, snapshot)
    return Leftover(record.path, f"{about}: {advice}", record, process)


def find(user_dir: str | Path | None = None) -> Found:
    """Sort the records of ``user_dir``, or of every user folder. Changes nothing.

    A record that cannot be read may be about any user folder, so it always counts.
    """
    found = Found([], [])
    try:
        paths = sorted(folder().glob("*.json"))
    except OSError as exc:
        return Found([Leftover(folder(), f"cannot read {folder()}: {exc}")], [])
    for path in paths:
        try:
            record = _read(path)
        except (OSError, ValueError) as exc:
            problem = (
                f"the record of an earlier run cannot be read ({exc}): {path}. Its files may "
                "still have to be put back: look for _guardian_backup in your output folders, "
                f"see {_GUIDE}, then delete this record"
            )
            found.leftovers.append(Leftover(path, problem))
            continue
        if record is None or not (user_dir is None or same_folder(record.user_dir, user_dir)):
            continue
        result = _inspect(record)
        if isinstance(result, Leftover):
            found.leftovers.append(result)
        else:
            found.stale.append((record, result))
    return found


def refuse(user_dir: str | Path) -> Found:
    """Raise :class:`LeftoverFiles` if a run of ``user_dir`` still has files to put back."""
    found = find(user_dir)
    if found.leftovers:
        raise LeftoverFiles("; ".join(item.problem for item in found.leftovers))
    return found


def drop(found: Found) -> list[str]:
    """Delete the records of no more use; return the lines to log."""
    for record, _ in found.stale:
        _delete(record.path)
    return [line for _, line in found.stale if line is not None]
