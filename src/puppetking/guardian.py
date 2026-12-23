"""Protect player files while a script automates Crusader Kings III.

Before launch, the guardian snapshots the ``save games`` directory (name, size,
modification time), backs up the loaded save (if provided) along with the
files the game rewrites on its own: autosaves (``autosave*.ck3``),
``last_save.ck3``, ``continue_game.json`` (the launcher's Continue button),
``pdx_settings.txt``, ``dlc_load.json``, and ``console_history.txt``, and notes
whether ``dlc_load.json`` was absent before launch.

After the game exits, it:
- restores every backed-up file that changed or disappeared;
- moves a newly created ``dlc_load.json`` out of the user directory into the
  output directory (rather than deleting it) if it did not exist before launch;
- moves newly created saves out of ``save games`` into an output directory so
  they do not clutter the player's saves or sync to Steam Cloud. A file of the same
  name already there is renamed, unless it is a save written by an earlier run;
- deletes the temporary effect files that Puppet King left in ``run``;
- reports any other pre-existing save that was unexpectedly modified or removed.

Several processes can want to restore the same backup: the session itself, the process
that watches over it, or the ``restore`` command. Each one does it inside
:meth:`Guardian.locked`, which lets a single process in and refuses a backup that another
one has already dealt with.

A backup can be kept although every file was put back, for example when another save changed
during the run. Its snapshot then says so (:func:`needs_restore`), and it no longer counts as
a restoration to do. :mod:`puppetking.leftovers` finds those of the other output folders.
"""

from __future__ import annotations

import filecmp
import fnmatch
import hashlib
import json
import ntpath
import os
import secrets
import shutil
import stat
import time
from collections import Counter
from collections.abc import Iterable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .console_rules import SAVE_COMMANDS, command_word, split_commands
from .restore_lock import LockBusy, file_lock
from .safe_move import fingerprint as _fingerprint
from .safe_move import move_file, record_run_save
from .status import _append_log, _process_start

# Root user-directory files that the game may rewrite during a session.
ROOT_FILES = (
    "last_save.ck3",
    "continue_game.json",
    "pdx_settings.txt",
    "dlc_load.json",
    "console_history.txt",
)

# Root files that Puppet King itself may create when absent before launch.
# Only dlc_load.json belongs here; other root files may be created by the game
# itself and must not be touched.
CREATED_IF_ABSENT = ("dlc_load.json",)

# Folder of the output directory for the files replaced by a late restoration.
REPLACED_DIR = "_replaced_by_restore"

# Save patterns that the game rotates or overwrites automatically.
AUTOSAVE_PATTERNS = ("autosave*.ck3",)

# Effect files written in ``run`` by live questions and date probes. Every other file there
# belongs to the player.
RUN_FILE_PATTERNS = ("puppetking_q_*.txt", "puppetking_date_*.txt")

# Folder of the backup for a loaded save that is not directly in ``save games``: it can have
# the same name as an autosave. A single file goes there, so its name is enough.
LOADED_DIR = "loaded save"

SNAPSHOT_FILE = "snapshot.json"
# Seconds a session waits for another process that is restoring the same backup.
LOCK_WAIT = 60.0
#: A file changed this long after the end of the run was changed by the player, who may have
#: played since. The game can write its last files a little after the last sign of life.
CHANGE_MARGIN = 120.0


class AlreadyRestored(FileNotFoundError):
    """The backup is gone or was replaced: another process restored the files."""


class RestoreBusy(OSError):
    """Another process holds the lock of the backup."""


@dataclass(frozen=True)
class ProcessId:
    """A process of this computer. ``start`` tells it from a later one with the same number."""

    pid: int
    start: float | None

    @classmethod
    def current(cls) -> ProcessId:
        return cls(os.getpid(), _process_start(os.getpid()))

    @classmethod
    def from_json(cls, pid: object, start: object) -> ProcessId:
        """Return the process read in a file; raise ``ValueError`` when it cannot be one."""
        if type(pid) is not int or not 0 < pid < 1 << 32:
            raise ValueError(f"not a process number: {str(pid)[:40]}")
        return cls(pid, start if isinstance(start, float) else None)

    def is_alive(self) -> bool:
        now = _process_start(self.pid)
        return now is not None and (self.start is None or abs(now - self.start) < 0.01)


def lock_path(backup_dir: Path) -> Path:
    """Return the lock file of ``backup_dir``: next to it, since the backup gets deleted."""
    backup_dir = Path(backup_dir)
    return backup_dir.with_name(f"{backup_dir.name}.lock")


@contextmanager
def _lock(backup_dir: Path, wait: float) -> Iterator[None]:
    me = ProcessId.current()
    try:
        with file_lock(lock_path(backup_dir), {"pid": me.pid, "start": me.start}, wait):
            yield
    except LockBusy as exc:
        pid = exc.holder.get("pid")
        who = f"process {pid}" if pid is not None else "another process"
        raise RestoreBusy(
            f"{who} is using the backup in {backup_dir}, probably to restore the files: "
            "try again in a moment"
        ) from None


def backup_id(backup_dir: Path) -> str | None:
    """Return what identifies the backup in ``backup_dir``, or ``None`` without a backup.

    It stays the same when :func:`record_watcher` completes the snapshot.
    """
    try:
        raw = (Path(backup_dir) / SNAPSHOT_FILE).read_bytes()
    except (FileNotFoundError, NotADirectoryError):
        return None
    with suppress(ValueError, AttributeError, RecursionError):
        known = json.loads(raw.decode("utf-8")).get("id")
        if isinstance(known, str):
            return known
    return hashlib.sha256(raw).hexdigest()  # made by an earlier version, or damaged


def read_snapshot(backup_dir: Path) -> dict[str, Any]:
    """Return the content of ``snapshot.json``; raise ``ValueError`` when it is damaged."""
    try:
        data = json.loads((Path(backup_dir) / SNAPSHOT_FILE).read_text(encoding="utf-8"))
    except (ValueError, RecursionError) as exc:
        raise ValueError(f"{SNAPSHOT_FILE} is damaged: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{SNAPSHOT_FILE} is damaged: not a JSON object")
    return data


def needs_restore(backup_dir: Path) -> bool:
    """True when ``backup_dir`` holds a backup whose files were not all put back.

    A backup that cannot be read counts as one.
    """
    try:
        return read_snapshot(backup_dir).get("restored") is not True
    except (FileNotFoundError, NotADirectoryError):
        return False
    except (OSError, ValueError):
        return True


def recorded_process(snapshot: dict[str, Any], role: str) -> ProcessId | None:
    """Return the ``session`` or ``watcher`` process of a snapshot, if it is recorded."""
    data = snapshot.get(role)
    if not isinstance(data, dict):
        return None
    try:
        return ProcessId.from_json(data.get("pid"), data.get("start"))
    except ValueError:
        return None


def _write_snapshot(backup_dir: Path, data: dict[str, Any]) -> None:
    """Write ``snapshot.json`` in one step: it is never seen half written."""
    temporary = backup_dir / f"{SNAPSHOT_FILE}.tmp"
    temporary.write_text(json.dumps(data, indent=1), encoding="utf-8")
    for tries_left in reversed(range(10)):
        try:
            os.replace(temporary, backup_dir / SNAPSHOT_FILE)
            return
        except PermissionError:  # Windows refuses while another process is reading it
            if not tries_left:
                raise
            time.sleep(0.05)


def record_watcher(backup_dir: Path) -> None:
    """Note in the snapshot that the current process watches over this backup.

    Does nothing without a backup.
    """
    backup_dir = Path(backup_dir)
    if backup_id(backup_dir) is None:
        return
    with _lock(backup_dir, LOCK_WAIT):
        if backup_id(backup_dir) is not None:
            me = ProcessId.current()
            data = read_snapshot(backup_dir)
            _write_snapshot(backup_dir, {**data, "watcher": {"pid": me.pid, "start": me.start}})




def latest_change(user_dir: Path) -> float:
    """Return the latest modification time among the files the guardian looks after.

    That of ``save games`` itself counts too: it changes when a save is copied there, renamed,
    or deleted, which leaves the time of the save as it was.
    """
    latest = 0.0
    saves_dir = user_dir / "save games"
    paths = [saves_dir, *(user_dir / name for name in ROOT_FILES)]
    with suppress(OSError):
        paths += list(saves_dir.iterdir())
    for path in paths:
        with suppress(OSError):
            if path == saves_dir or path.is_file():
                latest = max(latest, path.stat().st_mtime)
    return latest


def played_since(user_dir: Path, end: float) -> bool:
    """Whether the player may have played since the game of a run ended, at ``end``.

    That is, whether a save or a settings file was changed well after it.
    """
    return latest_change(user_dir) > end + CHANGE_MARGIN


def _mode(path: Path) -> int:
    """Return the type and permissions of ``path``, or 0 when nothing is there.

    Raises ``OSError`` when Windows refuses to look at it: from Python 3.14 on,
    ``Path.exists`` and ``Path.is_file`` answer ``False`` instead.
    """
    try:
        return path.stat().st_mode
    except (FileNotFoundError, NotADirectoryError):
        return 0


def _is_file(path: Path) -> bool:
    return stat.S_ISREG(_mode(path))


def _allow_changes(path: Path) -> None:
    """Remove the read-only mark: Windows neither replaces nor deletes such a file."""
    with suppress(OSError):
        os.chmod(path, stat.S_IREAD | stat.S_IWRITE)


def _plain(path: str | Path) -> str:
    """Return ``path`` in the form used to compare paths, without reading the disk."""
    return os.path.normcase(os.path.abspath(path))


def is_network_path(path: str | Path) -> bool:
    """True for ``\\\\server\\share``: reading it can take long, and needs the network."""
    return os.path.splitdrive(os.path.abspath(path))[0].startswith("\\\\")


def same_folder(one: str | Path, other: str | Path) -> bool:
    """True when both name the same folder, possibly through a link."""
    if _plain(one) == _plain(other):
        return True
    if is_network_path(one) or is_network_path(other):
        return False
    return _plain(Path(one).resolve()) == _plain(Path(other).resolve())


def _spellings(recorded: str) -> Iterator[str]:
    """Yield a recorded path as it is written, then as it is on the drive, links followed.

    A path of the network is only compared as text.
    """
    yield recorded
    if not is_network_path(recorded):
        path = Path(recorded)
        yield str(path.parent.resolve() / path.name)


def _inside(path: str | Path, folder: str | Path) -> str | None:
    """Return ``path`` relative to ``folder``, or ``None`` when it is not in it."""
    absolute = os.path.abspath(path)
    root = _plain(folder).rstrip(os.sep) + os.sep
    # normcase keeps the length, so the position found in one form is right in the other.
    return absolute[len(root) :] if os.path.normcase(absolute).startswith(root) else None


def _console_save_name(command: str) -> str | None:
    """Return the name in a console ``save <name>`` command, ``""`` without a name.

    Return ``None`` for any other command.
    """
    verb, *rest = command.split(None, 1) or [""]
    if verb.casefold() != "save":
        return None
    return rest[0].strip().strip('"').strip() if rest else ""


@dataclass
class Report:
    """Summary returned by :meth:`Guardian.restore`.

    Attributes:
        restored: Names of backed-up files copied back into place, with their subfolder of
            ``save games`` if any.
        moved: Output paths of newly created saves moved out of ``save games``.
        anomalies: Unexpected changes or recovery errors encountered during
            restoration.
        removed: Names of files absent before launch, created during the
            session, and moved out of the user directory into the output
            directory.
        kept: New paths of older files of the output directory, renamed because a
            file of the same name was moved there, and of the files replaced by a late
            restoration (:meth:`Guardian.resume`).
        cleaned: Names of the temporary effect files deleted from ``run``.
        unrestored: Those of the anomalies about a file that could not be put back or moved.
            When there are none, the restoration is over, even if the backup is kept.
        already_restored: True when another process had restored the files: nothing was
            changed.
    """

    restored: list[str] = field(default_factory=list)
    moved: list[Path] = field(default_factory=list)
    anomalies: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    kept: list[Path] = field(default_factory=list)
    cleaned: list[str] = field(default_factory=list)
    already_restored: bool = False
    unrestored: list[str] = field(default_factory=list)


@dataclass
class Preview:
    """What :meth:`Guardian.restore` would do now (:meth:`Guardian.preview`).

    Attributes:
        put_back: Files to copy back from the backup.
        aside: Those whose current version would be kept in the output directory.
        moved: Saves that would be moved out of ``save games``.
        removed: Names of files absent before launch, that would be moved out.
        cleaned: Names of the temporary effect files that would be deleted from ``run``.
        anomalies: Unexpected changes that a restoration cannot undo.
    """

    put_back: list[Path] = field(default_factory=list)
    aside: list[Path] = field(default_factory=list)
    moved: list[Path] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    cleaned: list[str] = field(default_factory=list)
    anomalies: list[str] = field(default_factory=list)


class Guardian:
    """Back up and restore CK3 player files around an automated session.

    ``temporary_user_dir`` is for a user folder made for a single launch, which holds no file
    of the player: a run that was stopped there prevents no other launch.
    """

    def __init__(self, user_dir: Path, backup_dir: Path, *, temporary_user_dir: bool = False):
        self.user_dir = Path(user_dir)
        self.saves_dir = self.user_dir / "save games"
        self.backup_dir = Path(backup_dir)
        self._snapshot: dict[str, tuple[int, int]] = {}
        self._copies: dict[Path, Path] = {}  # original -> backup copy
        self._shared: dict[Path, Path] = {}  # same, for a copy that several files name
        self._absent: list[str] = []
        self._temporary = temporary_user_dir
        self._id: str | None = None  # the backup this guardian made or resumed
        # Set when the player may have played since the run: the files on disk can be theirs,
        # even under the name of a save that the run wrote.
        self.keep_replaced = False

    def find_save(self, name: str) -> Path | None:
        """Return the save ``name``, without ``.ck3``, or ``None`` if it is not in ``save games``.

        ``name`` can hold a subfolder, or be a full path. Only a save that :meth:`resume` can
        put back later is accepted.
        """
        path = os.path.abspath(self.saves_dir / f"{name}.ck3")  # also resolves ".."
        return self._in_save_games(path)

    def files_to_copy(self, loaded_save: Path | None = None) -> list[Path]:
        """Return the existing files that :meth:`protect` will back up."""
        candidates = [self.user_dir / name for name in ROOT_FILES]
        if self.saves_dir.is_dir():
            for entry in self.saves_dir.iterdir():
                if _is_file(entry) and any(
                    fnmatch.fnmatch(entry.name, pat) for pat in AUTOSAVE_PATTERNS
                ):
                    candidates.append(entry)
        if loaded_save is not None:
            save = Path(loaded_save)
            if _is_file(save):
                if self.saves_dir.exists() and save.parent.resolve() == self.saves_dir.resolve():
                    save = self.saves_dir / save.name
                if save not in candidates:
                    candidates.append(save)
        return [path for path in candidates if _mode(path)]

    def protect(self, loaded_save: Path | None = None) -> None:
        """Snapshot and back up player files. Must be called while CK3 is closed.

        Raises :class:`~puppetking.leftovers.LeftoverFiles`, a ``FileExistsError``, when an
        earlier run of the same user folder still has files to put back.
        """
        from . import leftovers  # it needs this module

        if self._temporary:
            self._protect_locked(loaded_save)
            return
        with leftovers.locked():  # until the record is written: see leftovers.locked
            for line in leftovers.drop(leftovers.refuse(self.user_dir)):
                _append_log(self.backup_dir.parent, line)
            self._protect_locked(loaded_save)

    def _protect_locked(self, loaded_save: Path | None) -> None:
        self.backup_dir.parent.mkdir(parents=True, exist_ok=True)
        with _lock(self.backup_dir, LOCK_WAIT):  # an earlier backup may be being deleted
            self._protect(loaded_save)

    def _protect(self, loaded_save: Path | None) -> None:
        if (self.backup_dir / SNAPSHOT_FILE).exists():
            if not needs_restore(self.backup_dir):
                raise FileExistsError(
                    f"an earlier run kept its backup in {self.backup_dir}, although its files "
                    "were all put back, because something else had changed: move or delete that "
                    "folder, or use another output folder"
                )
            raise FileExistsError(
                f"a previous session was not restored ({self.backup_dir}): "
                f"close CK3, then run: python -m puppetking restore \"{self.backup_dir.parent}\" "
                "(see 'Recovery After a Crash or Interrupted Script' in docs/safety.md)"
            )
        if os.path.lexists(self.saves_dir) and not self.saves_dir.is_dir():
            raise NotADirectoryError(
                f"{self.saves_dir} cannot be opened: if it is a link to another drive, connect it"
            )
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        self._snapshot = (
            {
                entry.name: _fingerprint(entry)
                for entry in self.saves_dir.iterdir()
                if _is_file(entry)
            }
            if self.saves_dir.is_dir()
            else {}
        )
        self._absent = [name for name in CREATED_IF_ABSENT if not _mode(self.user_dir / name)]
        self._copies, self._shared = {}, {}
        buckets = {self.user_dir: "root", self.saves_dir: "save games"}
        for src in self.files_to_copy(loaded_save):
            bucket = buckets.get(src.parent, LOADED_DIR)
            dest = self.backup_dir / bucket / src.name
            dest.parent.mkdir(parents=True, exist_ok=True)
            _allow_changes(dest)  # left by an earlier run, if any
            shutil.copy2(src, dest)
            self._copies[src] = dest
        me = ProcessId.current()
        identity = secrets.token_hex(16)
        snapshot = {
            "id": identity,
            "date": time.strftime("%Y-%m-%d %H:%M:%S"),
            "user_dir": os.path.abspath(self.user_dir),
            "session": {"pid": me.pid, "start": me.start},
            "saves": self._snapshot,
            "copies": {os.path.abspath(k): os.path.abspath(v) for k, v in self._copies.items()},
            "absent": self._absent,
        }
        self._write_backup(identity, snapshot)
        self._id = identity

    def _write_backup(self, identity: str, snapshot: dict[str, Any]) -> None:
        """Record the session, then write the snapshot, which makes the backup count."""
        from . import leftovers

        if self._temporary:
            _write_snapshot(self.backup_dir, snapshot)
            return
        # In this order, a stop in between leaves a record without a backup: it is dropped.
        leftovers.write(identity, self.backup_dir, self.user_dir)
        try:
            _write_snapshot(self.backup_dir, snapshot)
        except BaseException:
            leftovers.forget(identity)
            raise

    @classmethod
    def resume(cls, user_dir: Path, backup_dir: Path) -> Guardian:
        """Reload a guardian from its saved snapshot after an interrupted run.

        You may have played since: ``restore`` then moves each file it replaces to
        ``<output>/_replaced_by_restore`` instead of overwriting it.

        Raises :class:`AlreadyRestored`, a ``FileNotFoundError``, without a backup, and
        ``ValueError`` when the snapshot is damaged, or names a file that the guardian
        does not look after in ``user_dir``. When several files name the same copy, as in some
        backups of version 0.3.0 and earlier, ``restore`` leaves them alone and reports them.
        """
        guardian = cls(user_dir, backup_dir)
        guardian.keep_replaced = True
        guardian._id = backup_id(guardian.backup_dir)
        if guardian._id is None:
            raise AlreadyRestored(guardian._gone())
        snapshot = read_snapshot(guardian.backup_dir)
        try:
            saves = {
                name: (int(size), int(mtime)) for name, (size, mtime) in snapshot["saves"].items()
            }
            copies = dict(snapshot["copies"].items())
            absent = list(snapshot.get("absent", []))
        except (KeyError, TypeError, AttributeError, ValueError, OverflowError) as exc:
            raise ValueError(f"{SNAPSHOT_FILE} is damaged: {type(exc).__name__}: {exc}") from exc
        for name in saves:
            if name in ("", ".", "..") or any(char in name for char in "/\\:"):
                raise ValueError(f"{SNAPSHOT_FILE} names a save that is not a file name: {name!r}")
        for name in absent:
            if name not in CREATED_IF_ABSENT:
                raise ValueError(f"{SNAPSHOT_FILE} names an unexpected created file: {name!r}")
        guardian._snapshot = saves
        guardian._copies = {
            guardian._checked_original(orig): guardian._checked_copy(copy)
            for orig, copy in copies.items()
        }
        guardian._set_shared_copies_aside()
        guardian._absent = absent
        return guardian

    def _set_shared_copies_aside(self) -> None:
        """Keep out of the restoration the files that name the same copy: whose is it?"""
        # As Windows compares names, on every system.
        keys = {
            orig: ntpath.normcase(os.path.realpath(copy)) for orig, copy in self._copies.items()
        }
        uses = Counter(keys.values())
        self._shared = {o: c for o, c in self._copies.items() if uses[keys[o]] > 1}
        self._copies = {o: c for o, c in self._copies.items() if o not in self._shared}

    def _checked_original(self, recorded: str) -> Path:
        """Return the file to put back, or raise ``ValueError`` if it is not a backed-up one."""
        if ".." not in recorded.replace("\\", "/").split("/"):
            for path in _spellings(recorded):
                for folder in (self.user_dir, self.user_dir.resolve()):
                    name = _inside(path, folder)
                    if name in ROOT_FILES:
                        return self.user_dir / name
            save = self._in_save_games(recorded)
            if save is not None:
                return save
        raise ValueError(
            f"{SNAPSHOT_FILE} names a file that is not a settings file or a save of "
            f"{self.user_dir}: {recorded!r}"
        )

    def _in_save_games(self, recorded: str) -> Path | None:
        """Return ``recorded`` as a path of ``save games``, or ``None`` if it is elsewhere."""
        for path in _spellings(recorded):
            for folder in (self.saves_dir, self.saves_dir.resolve()):
                name = _inside(path, folder)
                # A colon would name a stream of another file on Windows.
                if name and name.casefold().endswith(".ck3") and ":" not in name:
                    return self.saves_dir / name
        return None

    def _checked_copy(self, recorded: object) -> Path:
        """Return the path of a copy, or raise ``ValueError`` if it is not in the backup."""
        if isinstance(recorded, str):
            root = self.backup_dir.resolve()
            for path in _spellings(recorded):
                for folder in (self.backup_dir, root):
                    name = _inside(path, folder)
                    # Compared once more with the links followed.
                    if name and _inside((folder / name).resolve(), root):
                        return self.backup_dir / name
        raise ValueError(f"{SNAPSHOT_FILE} names a copy outside of {self.backup_dir}: {recorded!r}")

    @contextmanager
    def locked(self, wait: float | None = None) -> Iterator[None]:
        """Keep every other process from restoring this backup inside the ``with`` block.

        Call :meth:`restore` then :meth:`discard` inside it. Raises :class:`RestoreBusy` when
        another process holds the lock for longer than ``wait`` seconds (default:
        ``LOCK_WAIT``), and :class:`AlreadyRestored` when the backup this guardian made or
        resumed is no longer there, or when all its files were already put back.
        """
        if self._id is None or not needs_restore(self.backup_dir):
            raise AlreadyRestored(self._gone())
        with _lock(self.backup_dir, LOCK_WAIT if wait is None else wait):
            if backup_id(self.backup_dir) != self._id or not needs_restore(self.backup_dir):
                raise AlreadyRestored(self._gone())
            yield

    def _gone(self) -> str:
        return f"the files were already restored: nothing left to put back in {self.backup_dir}"

    def _finish(self) -> None:
        """Note that every file was put back: the backup no longer prevents a launch."""
        from . import leftovers

        if self._id is None:
            return
        with suppress(OSError, ValueError):
            snapshot = read_snapshot(self.backup_dir)
            _write_snapshot(self.backup_dir, {**snapshot, "id": self._id, "restored": True})
        leftovers.forget(self._id)

    def discard(self) -> bool:
        """Delete the backup; return ``False`` if it is still there."""
        from . import leftovers

        tries = 5  # Windows refuses while another program is reading it
        while True:
            tries -= 1
            try:
                # First: a folder that cannot be deleted whole must not look like a full backup.
                (self.backup_dir / SNAPSHOT_FILE).unlink(missing_ok=True)
                break
            except OSError:
                if not tries:
                    return False
                time.sleep(0.1)
        if self._id is not None:
            leftovers.forget(self._id)
        for copy in (*self._copies.values(), *self._shared.values()):
            _allow_changes(copy)
        shutil.rmtree(self.backup_dir, ignore_errors=True)
        return True

    def undo_mod_list(self) -> str | None:
        """Put ``dlc_load.json`` back when the game did not start, then delete the backup.

        Returns why it could not be done, or ``None``. The backup is then kept, and the
        ``restore`` command can do it.
        """
        mod_list = self.user_dir / "dlc_load.json"
        try:
            # The process that watches over the backup may be writing its name in it.
            with self.locked():
                if mod_list.name in self._absent:
                    mod_list.unlink(missing_ok=True)
                else:
                    copy = self.backup_dir / "root" / mod_list.name
                    if not mod_list.exists() or _fingerprint(mod_list) != _fingerprint(copy):
                        shutil.copy2(copy, mod_list)
                self._finish()  # in case the backup cannot be deleted
                self.discard()
        except OSError as exc:
            return (
                f"your mod list was not put back ({exc}): run "
                f'python -m puppetking restore "{self.backup_dir.parent}"'
            )
        return None

    def why_not_save(self, command: str, typed: Iterable[str] = ()) -> str | None:
        """Return why ``command`` could destroy a player save, or ``None`` if it cannot.

        Only the loaded save and the autosaves have a backup. ``typed`` are the console
        commands already sent during the run, which may write their own saves again.
        """
        parts = split_commands(command)
        for word in map(command_word, parts):
            if word in SAVE_COMMANDS and word != "save":
                return f"with {word}, the game chooses the file and may overwrite one of your saves"
            if word == "save" and ";" in command:
                return "'save' next to a ';' may be read as a command: type it alone on its line"
        name = _console_save_name(command)
        if name is None:
            if "save" in map(command_word, parts):
                return "a console save must be written 'save <name>'"
            return None
        if not name:
            return "without a name, the game chooses the file and may overwrite one of your saves"
        if any(char in name for char in '/\\:"'):
            return "the name must not contain a path or quotes"
        # How the game reads spaces or a typed extension is not known: check every reading.
        readings = {name, name.split()[0]}
        readings |= {reading[:-4] for reading in readings if reading.casefold().endswith(".ck3")}
        safe = {path.name.casefold() for path in self._copies if path.parent == self.saves_dir}
        safe |= {
            f"{earlier}.ck3".casefold()
            for earlier in map(_console_save_name, typed)
            if earlier and f"{earlier}.ck3".casefold() not in {n.casefold() for n in self._snapshot}
        }
        for reading in sorted(readings):
            target = self.saves_dir / f"{reading}.ck3"
            if not target.exists():
                continue
            if target.name.casefold() not in safe or self._is_without_backup(target):
                return f"{target.name} already exists in 'save games' and has no backup"
        return None

    def _is_without_backup(self, target: Path) -> bool:
        """True when ``target`` is a save of the player that was not copied.

        ``casefold`` gives the same text for names that are different files for Windows, such
        as ``strasse`` and ``straße``, so the files themselves are compared.
        """
        for name in self._snapshot:
            entry = self.saves_dir / name
            if entry in self._copies or name.casefold() != target.name.casefold():
                continue
            try:
                if os.path.samefile(entry, target):
                    return True
            except FileNotFoundError:
                continue
            except OSError:
                return True
        return False

    def move_run_save(self, src: Path, dest: Path) -> Path | None:
        """Move a save written by the run to ``dest``; return the older file kept, if any."""
        kept = move_file(src, dest)
        with suppress(OSError):  # unrecorded: the next run keeps this save instead
            record_run_save(dest)
        return kept

    # --- what differs from the snapshot, for restore() and preview() ---
    def _label(self, path: Path) -> str:
        """Return the name shown for a backed-up file, with its subfolder of ``save games``."""
        return _inside(path, self.saves_dir) or path.name

    # A file that Windows refuses to look at is added to ``anomalies``: the others go on.
    def _new_saves(self, anomalies: list[str]) -> list[Path]:
        found = []
        try:
            entries = sorted(self.saves_dir.iterdir()) if _mode(self.saves_dir) else []
        except OSError as exc:
            anomalies.append(f"could not look for new saves in {self.saves_dir}: {exc}")
            return []
        for entry in entries:
            if entry.name in self._snapshot:
                continue
            try:
                if _is_file(entry):
                    found.append(entry)
            except OSError as exc:
                anomalies.append(f"could not check new save {entry.name}: {exc}")
        return found

    def _to_put_back(self, anomalies: list[str]) -> Iterator[tuple[Path, Path, bool]]:
        """Yield each file that changed, its copy, and whether the file is still there."""
        for orig, copy in self._copies.items():
            try:
                if not _is_file(copy):
                    raise FileNotFoundError("no copy in the backup")
                present = _mode(orig) != 0
                same = present and _fingerprint(orig) == _fingerprint(copy)
            except OSError as exc:
                anomalies.append(f"could not restore {self._label(orig)}: {exc}")
                continue
            if not same:
                yield orig, copy, present

    def _created(self, anomalies: list[str]) -> list[str]:
        found = []
        for name in self._absent:
            try:
                if _mode(self.user_dir / name):
                    found.append(name)
            except OSError as exc:
                anomalies.append(f"could not check created {name}: {exc}")
        return found

    def _run_files(self) -> list[Path]:
        run_dir = self.user_dir / "run"
        with suppress(OSError):  # one that stays is harmless
            if run_dir.is_dir():
                return [
                    entry
                    for entry in sorted(run_dir.iterdir())
                    if any(fnmatch.fnmatch(entry.name, p) for p in RUN_FILE_PATTERNS)
                    and entry.is_file()
                ]
        return []

    def _shared_copies(self) -> list[str]:
        """Files that a restoration leaves as they are, because it cannot tell their copy."""
        return [
            f"could not restore {self._label(orig)}: several files share the copy {copy}, which "
            "can be the one of another file"
            for orig, copy in self._shared.items()
        ]

    def _unexpected_changes(self) -> list[str]:
        """Changes to the saves that have no backup: no restoration can undo them."""
        found = []
        for name, fp in self._snapshot.items():
            entry = self.saves_dir / name
            if entry in self._copies or entry in self._shared:
                continue
            try:
                if not _mode(entry):
                    found.append(f"missing save: {name}")
                elif _fingerprint(entry) != fp:
                    found.append(f"save modified without backup: {name}")
            except OSError as exc:
                found.append(f"could not check save {name}: {exc}")
        return found

    def preview(self) -> Preview:
        """Return what :meth:`restore` would do, without changing anything."""
        plan = Preview(cleaned=[path.name for path in self._run_files()])
        plan.moved = self._new_saves(plan.anomalies)
        for orig, _, present in self._to_put_back(plan.anomalies):
            plan.put_back.append(orig)
            if self.keep_replaced and present:
                plan.aside.append(orig)
        plan.removed = self._created(plan.anomalies)
        plan.anomalies += self._shared_copies() + self._unexpected_changes()
        return plan

    def restore(self, output_dir: Path, *, commands: Iterable[str] = ()) -> Report:
        """Restore player files and move newly produced saves. Call while CK3 is closed.

        ``commands`` are the console commands typed during the run: a save written by one
        of them is recorded, so that the next run can replace it. With ``keep_replaced``, none
        is: the player may have written it since.

        Once every file was put back or moved, the backup no longer prevents a launch, even if
        other anomalies are reported. Another process may want to do the same: call this inside
        :meth:`locked`.
        """
        report = Report()
        output_dir = Path(output_dir)
        run_saves = {
            f"{name}.ck3".casefold() for name in map(_console_save_name, commands) if name
        }

        # 1. New saves produced during the session: move out of `save games`.
        for entry in self._new_saves(report.anomalies):
            dest = output_dir / entry.name
            try:
                output_dir.mkdir(parents=True, exist_ok=True)
                if entry.name.casefold() in run_saves and not self.keep_replaced:
                    kept = self.move_run_save(entry, dest)
                else:
                    kept = move_file(entry, dest)
            except OSError as exc:
                report.anomalies.append(
                    f"could not move new save {entry.name} to {output_dir}: {exc}"
                )
                continue
            if kept is not None:
                report.kept.append(kept)
            report.moved.append(dest)

        # 2. Backed-up files: restore if modified or missing.
        for orig, copy, present in self._to_put_back(report.anomalies):
            name = self._label(orig)
            if self.keep_replaced and present:
                aside = output_dir / REPLACED_DIR / orig.name
                try:
                    aside.parent.mkdir(parents=True, exist_ok=True)
                    if aside.parent.resolve() != output_dir.resolve() / REPLACED_DIR:
                        raise OSError(f"{aside.parent} is a link to another folder")
                    older = move_file(orig, aside)
                except OSError as exc:
                    report.anomalies.append(
                        f"{name} not restored, could not keep its current version: {exc}"
                    )
                    continue
                report.kept += [path for path in (aside, older) if path and path not in report.kept]
            try:
                shutil.copy2(copy, orig)
            except OSError as exc:  # disk full, file open elsewhere: restore the others
                report.anomalies.append(
                    f"could not restore {name}: {exc}; the backup stays in {copy}"
                )
                continue
            report.restored.append(name)

        # 3. Files absent before launch that were created during the session: move out.
        for name in self._created(report.anomalies):
            created = self.user_dir / name
            parsed = Path(name)
            dest = output_dir / f"{parsed.stem}.created{parsed.suffix}"
            try:
                output_dir.mkdir(parents=True, exist_ok=True)
                if dest.is_file() and filecmp.cmp(created, dest, shallow=False):
                    dest.unlink()
                kept = move_file(created, dest)
            except OSError as exc:
                report.anomalies.append(f"could not move created {name} to {output_dir}: {exc}")
            else:
                report.removed.append(name)
                if kept is not None:
                    report.kept.append(kept)

        # 4. Temporary effect files. One that stays is harmless: not an anomaly.
        for path in self._run_files():
            with suppress(OSError):
                path.unlink()
                report.cleaned.append(path.name)

        # 5. Files left as they are. Only those that have a copy are still to be put back.
        report.anomalies += self._shared_copies()
        report.unrestored = list(report.anomalies)
        report.anomalies += self._unexpected_changes()
        if not report.unrestored:
            self._finish()
        return report
