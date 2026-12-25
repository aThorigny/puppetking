"""Delete the files of old runs from an output folder, only when asked to.

Nothing here runs by itself: a cleanup needs a :class:`CleanupPolicy` with at least one
limit. :func:`plan_cleanup` changes nothing and says what a cleanup would do;
:func:`run_cleanup` does it.

Only files that Puppet King recorded, and that have not changed since, can be deleted
(see :mod:`puppetking.output_files`). The most recent run, runs that may still be
going on, and any folder holding a guardian backup are left alone.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from fnmatch import fnmatchcase
from pathlib import Path

from . import output_files, status
from .output_files import OutputFile, check_file, remove_file, session_in_folder, why_in_use

LOCK_FILE = "puppetking-clean.lock"
_SIZE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*([KMGT]?)i?B?", re.IGNORECASE)
_UNITS = {"": 1, "K": 1024, "M": 1024**2, "G": 1024**3, "T": 1024**4}
_SESSION = (
    "a game session is running in this folder, or an earlier one was not restored: "
    f"{output_files.GUARDIAN_DIR} holds copies of your own saves (see docs/safety.md)"
)


def parse_size(value: int | str) -> int:
    """Return a size in bytes from a number or a text such as ``"500 MB"`` or ``"5GB"``.

    Units are those of Windows Explorer: 1 KB is 1024 bytes.
    """
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise TypeError("a size must be a number of bytes or a text such as '5GB'")
    if isinstance(value, str):
        match = _SIZE_RE.fullmatch(value.strip())
        if match is None:
            raise ValueError(f"invalid size: {value!r} (expected for example 500MB or 5GB)")
        value = int(float(match.group(1)) * _UNITS[match.group(2).upper()])
    if value <= 0:
        raise ValueError("a size must be greater than 0")
    return value


def format_size(size: int) -> str:
    """Return a size as Windows Explorer counts it, for example ``1.3 GB``."""
    if size < 1024:
        return f"{size} bytes"
    if size < 1024**2:
        return f"{size / 1024:.0f} KB"
    if size < 1000 * 1024**2:
        return f"{size / 1024**2:.0f} MB"
    return f"{size / 1024**3:.1f} GB"


@dataclass(frozen=True)
class CleanupPolicy:
    """What a cleanup may remove. Each limit applies on its own; without any, nothing is done.

    Attributes:
        max_runs: Keep the files of this many runs, the most recent ones.
        max_age_days: Delete the files of runs older than this many days.
        max_size: Delete the oldest files until those recorded fit in this size
            (bytes, or a text such as ``"5GB"``).
        compress: Replace the text saves that are kept with ``.ck3.gz`` archives.
        keep: File name patterns that a cleanup never touches, such as ``"baseline_*"``.
    """

    max_runs: int | None = None
    max_age_days: float | None = None
    max_size: int | str | None = None
    compress: bool = False
    keep: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        runs, age = self.max_runs, self.max_age_days
        if runs is not None and (isinstance(runs, bool) or not isinstance(runs, int) or runs < 1):
            raise ValueError("max_runs must be a whole number, 1 or more")
        if age is not None and (
            isinstance(age, bool) or not isinstance(age, (int, float)) or not 0 < age < 1e6
        ):
            raise ValueError("max_age_days must be a number of days greater than 0")
        if self.max_size is not None:
            object.__setattr__(self, "max_size", parse_size(self.max_size))
        if isinstance(self.keep, str):
            raise TypeError("keep must be a list of patterns, not a string")
        object.__setattr__(self, "keep", tuple(self.keep))

    @property
    def active(self) -> bool:
        """True when at least one limit is set, or ``compress``."""
        limits = (self.max_runs, self.max_age_days, self.max_size)
        return self.compress or any(limit is not None for limit in limits)

    def keeps(self, entry: OutputFile) -> bool:
        name = entry.name.casefold()
        return any(fnmatchcase(name, pattern.casefold()) for pattern in self.keep)


@dataclass(frozen=True)
class CleanupItem:
    """A file with the reason why it is deleted, compressed or kept."""

    path: str
    size: int
    reason: str
    entry: OutputFile | None = field(default=None, repr=False, compare=False)


@dataclass
class CleanupPlan:
    """What a cleanup would do. Nothing outside ``delete``, ``compress`` and ``over_size``
    is ever touched.

    Attributes:
        folder: Real path of the output folder.
        blocked: Why nothing can be cleaned at all, or ``None``.
        delete: Files over ``max_runs`` or ``max_age_days``, and unfinished archives.
        compress: Saves to replace with an archive.
        over_size: Files to delete, in this order, until the rest fits in ``max_size``.
            Counted without the space that compressing would free, so a cleanup can
            stop earlier in this list, never later.
        kept: Recorded files left alone although a limit applies to them, or because
            they changed.
        unknown: Saves and archives in the folder that Puppet King did not record.
        recorded_size: Total size of the recorded files, before the cleanup.
        excess: Bytes above ``max_size`` that cannot be freed.
    """

    folder: Path
    blocked: str | None = None
    delete: list[CleanupItem] = field(default_factory=list)
    compress: list[CleanupItem] = field(default_factory=list)
    over_size: list[CleanupItem] = field(default_factory=list)
    kept: list[CleanupItem] = field(default_factory=list)
    unknown: list[CleanupItem] = field(default_factory=list)
    recorded_size: int = 0
    excess: int = 0


@dataclass
class CleanupResult:
    """What a cleanup did.

    ``kept`` lists the planned files it left alone, and why. ``blocked`` is set when it did
    nothing, or stopped on the way because a game session started. ``freed`` is in bytes.
    """

    folder: Path
    blocked: str | None = None
    deleted: list[CleanupItem] = field(default_factory=list)
    compressed: list[CleanupItem] = field(default_factory=list)
    kept: list[CleanupItem] = field(default_factory=list)
    freed: int = 0


def _now() -> datetime:
    return datetime.now().astimezone()


def _present(root: Path, plan: CleanupPlan) -> tuple[list[OutputFile], list[OutputFile]]:
    """Return the recorded files still on disk (oldest run first) and unfinished archives."""
    latest: dict[str, OutputFile] = {}
    order: dict[str, int] = {}
    for entry in output_files.read_record(root):
        latest.pop(entry.key, None)
        latest[entry.key] = entry
        order.setdefault(entry.run, len(order))
    files: list[OutputFile] = []
    partial: list[OutputFile] = []
    for entry in latest.values():
        problem = check_file(root, entry)
        if problem == "missing":
            continue
        if problem is not None:
            plan.kept.append(CleanupItem(entry.path, entry.size, problem))
        elif entry.kind == "partial":
            partial.append(entry)
        else:
            files.append(entry)
    files.sort(key=lambda entry: order[entry.run])
    return files, partial


def _list_unknown(root: Path, plan: CleanupPlan, known: set[str]) -> None:
    with os.scandir(root) as entries:
        for item in sorted(entries, key=lambda e: e.name):
            name = item.name.casefold()
            if not name.endswith((".ck3", ".ck3.gz")) or os.path.normcase(item.name) in known:
                continue
            if item.is_file(follow_symlinks=False):
                size = item.stat(follow_symlinks=False).st_size
                plan.unknown.append(CleanupItem(item.name, size, "not recorded by Puppet King"))


def _split_protected(
    files: list[OutputFile], policy: CleanupPolicy
) -> tuple[list[OutputFile], dict[str, str]]:
    """Return the files a limit may apply to, and the reason to keep each other one."""
    newest = files[-1].run if files else None
    in_use: dict[tuple[str, int, float | None], str | None] = {}
    free: list[OutputFile] = []
    protected: dict[str, str] = {}
    for entry in files:
        process = (entry.host, entry.pid, entry.pid_started)
        if process not in in_use:
            in_use[process] = why_in_use(entry)
        if reason := in_use[process]:
            protected[entry.key] = reason
        elif entry.run == newest:
            protected[entry.key] = "part of the most recent run"
        elif policy.keeps(entry):
            protected[entry.key] = "matches a pattern to keep"
        else:
            free.append(entry)
    return free, protected


def _expired(files: list[OutputFile], policy: CleanupPolicy) -> dict[str, str]:
    """Return ``{run: reason}`` for the runs over ``max_runs`` or ``max_age_days``."""
    last: dict[str, datetime] = {}
    for entry in files:
        last[entry.run] = max(entry.written, last.get(entry.run, entry.written))
    runs = list(last)  # oldest first
    expired: dict[str, str] = {}
    if policy.max_runs is not None:
        for run in runs[: -policy.max_runs]:
            expired[run] = f"older than the last {policy.max_runs} run(s)"
    if policy.max_age_days is not None:
        oldest = _now() - timedelta(days=policy.max_age_days)
        for run in runs:
            if last[run] < oldest:
                expired.setdefault(run, f"older than {policy.max_age_days:g} day(s)")
    return expired


def plan_cleanup(folder: str | Path, policy: CleanupPolicy) -> CleanupPlan:
    """Return what :func:`run_cleanup` would do, without changing anything.

    Raises ``OSError`` when the folder or its record cannot be read, or ``ValueError``
    when it cannot be an output folder.
    """
    from .save_archive import is_compressible

    root = output_files.check_folder(folder)
    plan = CleanupPlan(root)
    if session_in_folder(root):
        plan.blocked = _SESSION
    files, partial = _present(root, plan)
    plan.recorded_size = sum(entry.size for entry in files)
    changed = {os.path.normcase(item.path) for item in plan.kept}
    _list_unknown(root, plan, {entry.key for entry in files} | changed)
    if plan.blocked is not None or not policy.active:
        return plan

    for entry in partial:
        size = os.lstat(root / entry.path).st_size
        plan.delete.append(CleanupItem(entry.path, size, "unfinished archive", entry))
    free, protected = _split_protected(files, policy)
    expired = _expired(files, policy)
    remaining: list[OutputFile] = []
    for entry in files:
        if entry.run in expired and entry.key in protected:
            plan.kept.append(CleanupItem(entry.path, entry.size, protected[entry.key]))
    for entry in free:
        if entry.run in expired:
            plan.delete.append(CleanupItem(entry.path, entry.size, expired[entry.run], entry))
        else:
            remaining.append(entry)
    if policy.compress:
        plan.compress = [
            CleanupItem(entry.path, entry.size, "text save of an earlier run", entry)
            for entry in remaining
            if entry.kind == "save" and is_compressible(root / entry.path)
        ]
    if policy.max_size is not None:
        deleted = {item.path for item in plan.delete}
        total = sum(entry.size for entry in files if entry.path not in deleted)
        runs = {run: i for i, run in enumerate(dict.fromkeys(entry.run for entry in files))}
        # Saves before captures: captures are small, and show what went wrong.
        for entry in sorted(remaining, key=lambda e: (runs[e.run], e.kind == "capture")):
            if total <= policy.max_size:
                break
            total -= entry.size
            reason = f"over the limit of {format_size(policy.max_size)}"
            plan.over_size.append(CleanupItem(entry.path, entry.size, reason, entry))
        plan.excess = max(0, total - policy.max_size)
    return plan


@contextmanager
def _lock(root: Path) -> Iterator[bool]:
    """Yield whether this process is the only one cleaning ``root``.

    The system releases the lock when the process ends, even after a crash, so the
    file itself is left in place and means nothing.
    """
    path = root / LOCK_FILE
    if not output_files.is_plain_or_missing(path):
        raise OSError(f"{LOCK_FILE} is not a regular file")
    with path.open("a+b") as f:
        try:
            if os.name == "nt":
                import msvcrt

                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        try:
            yield True
        finally:
            if os.name == "nt":
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


class _Run:
    """One cleanup in progress: applies a plan, checking each file again just before."""

    def __init__(self, plan: CleanupPlan) -> None:
        self.root = plan.folder
        self.result = CleanupResult(plan.folder)
        self.total = plan.recorded_size
        self.archives: dict[str, OutputFile] = {}  # path of a compressed save -> its archive

    def log(self, message: str) -> None:
        if output_files.is_plain_or_missing(self.root / "pilot_log.txt"):
            status._append_log(self.root, f"cleanup: {message}")

    def _session_started(self) -> bool:
        if session_in_folder(self.root):
            self.result.blocked = _SESSION
        return self.result.blocked is not None

    def _keep(self, item: CleanupItem, problem: str) -> None:
        self.result.kept.append(CleanupItem(item.path, item.size, problem))
        self.log(f"kept {item.path}: {problem}")

    def compress(self, item: CleanupItem) -> None:
        from .save_archive import ArchiveError, compress_save

        if item.entry is None or self._session_started():
            return
        try:
            archive = compress_save(self.root, item.entry, lambda: session_in_folder(self.root))
        except (ArchiveError, OSError) as exc:
            if not self._session_started():
                self._keep(item, f"not compressed: {exc}")
            return
        self.archives[item.path] = archive
        self.total -= item.size - archive.size
        self.result.freed += item.size - archive.size
        self.result.compressed.append(item)
        self.log(
            f"compressed {item.path} to {archive.path} "
            f"({format_size(item.size)} to {format_size(archive.size)})"
        )

    def delete(self, item: CleanupItem) -> None:
        if item.path in self.archives:
            archive = self.archives[item.path]
            item = CleanupItem(archive.path, archive.size, item.reason, archive)
        if item.entry is None or self._session_started():
            return
        problem = remove_file(self.root, item.entry)
        if problem == "missing":
            self.total -= item.size
        elif problem is not None:
            self._keep(item, problem)
        else:
            if item.entry.kind != "partial":
                self.total -= item.size
            self.result.freed += item.size
            self.result.deleted.append(item)
            self.log(f"deleted {item.path} ({format_size(item.size)}): {item.reason}")


def run_cleanup(folder: str | Path, policy: CleanupPolicy) -> CleanupResult:
    """Clean an output folder and return what was done.

    The plan is made again under a lock, and each file is checked again just before it
    is touched. A file that cannot be deleted is listed in ``kept`` and does not stop
    the others. Every deletion is written to ``pilot_log.txt``.

    Raises ``ValueError`` when ``policy`` sets no limit, and the errors of
    :func:`plan_cleanup`.
    """
    if not policy.active:
        raise ValueError("nothing to do: set max_runs, max_age_days, max_size or compress")
    root = output_files.check_folder(folder)
    with _lock(root) as alone:
        if not alone:
            return CleanupResult(root, blocked="another cleanup is running in this folder")
        plan = plan_cleanup(root, policy)
        if plan.blocked is not None:
            return CleanupResult(root, blocked=plan.blocked)
        run = _Run(plan)
        for item in plan.delete:
            if run.result.blocked is None:
                run.delete(item)
        for item in plan.compress:
            if run.result.blocked is None:
                run.compress(item)
        for item in plan.over_size:
            if run.result.blocked is not None or run.total <= policy.max_size:
                break
            run.delete(item)
        return run.result


__all__ = [
    "CleanupItem",
    "CleanupPlan",
    "CleanupPolicy",
    "CleanupResult",
    "format_size",
    "parse_size",
    "plan_cleanup",
    "run_cleanup",
]
