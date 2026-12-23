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
- reports any other pre-existing save that was unexpectedly modified or removed.
"""

from __future__ import annotations

import filecmp
import fnmatch
import json
import os
import shutil
import time
from collections.abc import Iterable, Iterator
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path

from .console_rules import SAVE_COMMANDS, command_word, split_commands
from .safe_move import fingerprint as _fingerprint
from .safe_move import move_file, record_run_save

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


def _plain(path: str | Path) -> str:
    """Return ``path`` in the form used to compare paths, without reading the disk."""
    return os.path.normcase(os.path.abspath(path))


def is_network_path(path: str | Path) -> bool:
    """True for ``\\\\server\\share``: reading it can take long, and needs the network."""
    return os.path.splitdrive(os.path.abspath(path))[0].startswith("\\\\")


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
        restored: Names of backed-up files copied back into place.
        moved: Output paths of newly created saves moved out of ``save games``.
        anomalies: Unexpected changes or recovery errors encountered during
            restoration.
        removed: Names of files absent before launch, created during the
            session, and moved out of the user directory into the output
            directory.
        kept: New paths of older files of the output directory, renamed because a
            file of the same name was moved there, and of the files replaced by a late
            restoration (:meth:`Guardian.resume`).
    """

    restored: list[str] = field(default_factory=list)
    moved: list[Path] = field(default_factory=list)
    anomalies: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    kept: list[Path] = field(default_factory=list)


class Guardian:
    """Back up and restore CK3 player files around an automated session."""

    def __init__(self, user_dir: Path, backup_dir: Path):
        self.user_dir = Path(user_dir)
        self.saves_dir = self.user_dir / "save games"
        self.backup_dir = Path(backup_dir)
        self._snapshot: dict[str, tuple[int, int]] = {}
        self._copies: dict[Path, Path] = {}  # original -> backup copy
        self._absent: list[str] = []
        # Set when the player may have played since the run: the files on disk can be theirs.
        self.keep_replaced = False

    def files_to_copy(self, loaded_save: Path | None = None) -> list[Path]:
        """Return the existing files that :meth:`protect` will back up."""
        candidates = [self.user_dir / name for name in ROOT_FILES]
        if self.saves_dir.is_dir():
            for entry in self.saves_dir.iterdir():
                if entry.is_file() and any(
                    fnmatch.fnmatch(entry.name, pat) for pat in AUTOSAVE_PATTERNS
                ):
                    candidates.append(entry)
        if loaded_save is not None:
            save = Path(loaded_save)
            if save.is_file():
                if self.saves_dir.exists() and save.parent.resolve() == self.saves_dir.resolve():
                    save = self.saves_dir / save.name
                if save not in candidates:
                    candidates.append(save)
        return [path for path in candidates if path.exists()]

    def protect(self, loaded_save: Path | None = None) -> None:
        """Snapshot and back up player files. Must be called while CK3 is closed."""
        snapshot_file = self.backup_dir / "snapshot.json"
        if snapshot_file.exists():
            raise FileExistsError(
                f"a previous session was not restored ({self.backup_dir}): "
                f"close CK3, run Guardian.resume({str(self.user_dir)!r}, "
                f"{str(self.backup_dir)!r}).restore(<output>), inspect the report, "
                "then delete the backup directory."
            )
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        self._snapshot = (
            {
                entry.name: _fingerprint(entry)
                for entry in self.saves_dir.iterdir()
                if entry.is_file()
            }
            if self.saves_dir.is_dir()
            else {}
        )
        self._absent = [name for name in CREATED_IF_ABSENT if not (self.user_dir / name).exists()]
        for src in self.files_to_copy(loaded_save):
            bucket = "root" if src.parent == self.user_dir else "save games"
            dest = self.backup_dir / bucket / src.name
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest)
            self._copies[src] = dest
        snapshot_file.write_text(
            json.dumps(
                {
                    "date": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "saves": self._snapshot,
                    "copies": {str(k): str(v) for k, v in self._copies.items()},
                    "absent": self._absent,
                },
                indent=1,
            ),
            encoding="utf-8",
        )

    @classmethod
    def resume(cls, user_dir: Path, backup_dir: Path) -> Guardian:
        """Reload a guardian from its saved snapshot after an interrupted run.

        You may have played since: ``restore`` then moves each file it replaces to
        ``<output>/_replaced_by_restore`` instead of overwriting it.

        Raises ``ValueError`` when the snapshot is damaged, or names a file that the
        guardian does not look after in ``user_dir``.
        """
        guardian = cls(user_dir, backup_dir)
        guardian.keep_replaced = True
        try:
            text = (guardian.backup_dir / "snapshot.json").read_text(encoding="utf-8")
            snapshot = json.loads(text)
            saves = {
                name: (int(size), int(mtime)) for name, (size, mtime) in snapshot["saves"].items()
            }
            copies = dict(snapshot["copies"].items())
            absent = list(snapshot.get("absent", []))
        except (
            KeyError,
            TypeError,
            AttributeError,
            ValueError,
            OverflowError,
            RecursionError,
        ) as exc:
            raise ValueError(f"snapshot.json is damaged: {type(exc).__name__}: {exc}") from exc
        for name in saves:
            if name in ("", ".", "..") or any(char in name for char in "/\\:"):
                raise ValueError(f"snapshot.json names a save that is not a file name: {name!r}")
        for name in absent:
            if name not in CREATED_IF_ABSENT:
                raise ValueError(f"snapshot.json names an unexpected created file: {name!r}")
        guardian._snapshot = saves
        guardian._copies = {
            guardian._checked_original(orig): guardian._checked_copy(copy)
            for orig, copy in copies.items()
        }
        guardian._absent = absent
        return guardian

    def _checked_original(self, recorded: str) -> Path:
        """Return the file to put back, or raise ``ValueError`` if it is not a backed-up one."""
        if ".." not in recorded.replace("\\", "/").split("/"):
            for path in _spellings(recorded):
                for folder in (self.user_dir, self.user_dir.resolve()):
                    name = _inside(path, folder)
                    if name in ROOT_FILES:
                        return self.user_dir / name
                for folder in (self.saves_dir, self.saves_dir.resolve()):
                    name = _inside(path, folder)
                    # A colon would name a stream of another file on Windows.
                    if name and name.casefold().endswith(".ck3") and ":" not in name:
                        return self.saves_dir / name
        raise ValueError(
            f"snapshot.json names a file that is not a settings file or a save of "
            f"{self.user_dir}: {recorded!r}"
        )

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
        raise ValueError(f"snapshot.json names a copy outside of {self.backup_dir}: {recorded!r}")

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
            if target.name.casefold() not in safe and target.exists():
                return f"{target.name} already exists in 'save games' and has no backup"
        return None

    def move_run_save(self, src: Path, dest: Path) -> Path | None:
        """Move a save written by the run to ``dest``; return the older file kept, if any."""
        kept = move_file(src, dest)
        with suppress(OSError):  # unrecorded: the next run keeps this save instead
            record_run_save(dest)
        return kept

    def restore(self, output_dir: Path, *, commands: Iterable[str] = ()) -> Report:
        """Restore player files and move newly produced saves. Call while CK3 is closed.

        ``commands`` are the console commands typed during the run: a save written by one
        of them is recorded, so that the next run can replace it.
        """
        report = Report()
        output_dir = Path(output_dir)
        run_saves = {
            f"{name}.ck3".casefold() for name in map(_console_save_name, commands) if name
        }

        # 1. New saves produced during the session: move out of `save games`.
        if self.saves_dir.is_dir():
            for entry in sorted(self.saves_dir.iterdir()):
                if entry.is_file() and entry.name not in self._snapshot:
                    output_dir.mkdir(parents=True, exist_ok=True)
                    dest = output_dir / entry.name
                    try:
                        if entry.name.casefold() in run_saves:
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
        for orig, copy in self._copies.items():
            if not orig.exists() or _fingerprint(orig) != _fingerprint(copy):
                if self.keep_replaced and orig.exists():
                    aside = output_dir / REPLACED_DIR / orig.name
                    try:
                        aside.parent.mkdir(parents=True, exist_ok=True)
                        older = move_file(orig, aside)
                    except OSError as exc:
                        report.anomalies.append(
                            f"{orig.name} not restored, could not keep its current version: {exc}"
                        )
                        continue
                    report.kept += [aside] if older is None else [aside, older]
                try:
                    shutil.copy2(copy, orig)
                except OSError as exc:  # disk full, file open elsewhere: restore the others
                    report.anomalies.append(
                        f"could not restore {orig.name}: {exc}; the backup stays in {copy}"
                    )
                    continue
                report.restored.append(orig.name)

        # 3. Files absent before launch that were created during the session: move out.
        for name in self._absent:
            created = self.user_dir / name
            if not created.exists():
                continue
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

        # 4. Other pre-existing saves: should never be touched.
        for name, fp in self._snapshot.items():
            entry = self.saves_dir / name
            if entry in self._copies:
                continue
            if not entry.exists():
                report.anomalies.append(f"missing save: {name}")
            elif _fingerprint(entry) != fp:
                report.anomalies.append(f"save modified without backup: {name}")

        return report
