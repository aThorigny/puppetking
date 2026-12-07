"""Protect player files while a script automates Crusader Kings III.

Before launch, the guardian snapshots the ``save games`` directory (name, size,
modification time) and backs up the loaded save (if provided) along with the
files the game rewrites on its own: autosaves (``autosave*.ck3``),
``last_save.ck3``, ``continue_game.json`` (the launcher's Continue button),
``pdx_settings.txt``, ``dlc_load.json``, and ``console_history.txt``.

After the game exits, it:
- restores every backed-up file that changed or disappeared;
- moves newly created saves out of ``save games`` into an output directory so
  they do not clutter the player's saves or sync to Steam Cloud;
- reports any other pre-existing save that was unexpectedly modified or removed.
"""

from __future__ import annotations

import fnmatch
import json
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

# Root user-directory files that the game may rewrite during a session.
ROOT_FILES = (
    "last_save.ck3",
    "continue_game.json",
    "pdx_settings.txt",
    "dlc_load.json",
    "console_history.txt",
)

# Save patterns that the game rotates or overwrites automatically.
AUTOSAVE_PATTERNS = ("autosave*.ck3",)


def _fingerprint(path: Path) -> tuple[int, int]:
    st = path.stat()
    return (st.st_size, st.st_mtime_ns)


@dataclass
class Report:
    """Summary returned by :meth:`Guardian.restore`."""

    restored: list[str] = field(default_factory=list)
    moved: list[Path] = field(default_factory=list)
    anomalies: list[str] = field(default_factory=list)


class Guardian:
    """Back up and restore CK3 player files around an automated session."""

    def __init__(self, user_dir: Path, backup_dir: Path):
        self.user_dir = Path(user_dir)
        self.saves_dir = self.user_dir / "save games"
        self.backup_dir = Path(backup_dir)
        self._snapshot: dict[str, tuple[int, int]] = {}
        self._copies: dict[Path, Path] = {}  # original -> backup copy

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
                },
                indent=1,
            ),
            encoding="utf-8",
        )

    @classmethod
    def resume(cls, user_dir: Path, backup_dir: Path) -> Guardian:
        """Reload a guardian from its saved snapshot after an interrupted run."""
        guardian = cls(user_dir, backup_dir)
        snapshot = json.loads((guardian.backup_dir / "snapshot.json").read_text(encoding="utf-8"))
        guardian._snapshot = {k: tuple(v) for k, v in snapshot["saves"].items()}
        guardian._copies = {Path(k): Path(v) for k, v in snapshot["copies"].items()}
        return guardian

    def restore(self, output_dir: Path) -> Report:
        """Restore player files and move newly produced saves. Call while CK3 is closed."""
        report = Report()
        output_dir = Path(output_dir)

        # 1. New saves produced during the session: move out of `save games`.
        if self.saves_dir.is_dir():
            for entry in sorted(self.saves_dir.iterdir()):
                if entry.is_file() and entry.name not in self._snapshot:
                    output_dir.mkdir(parents=True, exist_ok=True)
                    dest = output_dir / entry.name
                    shutil.move(str(entry), dest)
                    report.moved.append(dest)

        # 2. Backed-up files: restore if modified or missing.
        for orig, copy in self._copies.items():
            if not orig.exists() or _fingerprint(orig) != _fingerprint(copy):
                shutil.copy2(copy, orig)
                report.restored.append(orig.name)

        # 3. Other pre-existing saves: should never be touched.
        for name, fp in self._snapshot.items():
            entry = self.saves_dir / name
            if entry in self._copies:
                continue
            if not entry.exists():
                report.anomalies.append(f"missing save: {name}")
            elif _fingerprint(entry) != fp:
                report.anomalies.append(f"save modified without backup: {name}")

        return report
