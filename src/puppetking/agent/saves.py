"""Bounded reading of the saves an agent is allowed to see.

A save is designated by an id taken from :meth:`SaveShelf.list`, never by a path:
``start/<name>`` for an allowed save of the player, ``<session>/<name>`` for a save
collected by a session. A save can weigh hundreds of megabytes, so answers hold only the
requested part, and a block too large to parse is described by its keys.
"""

from __future__ import annotations

import re
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..paradox_text import parse_value
from ..save import Save, _is_brace_block
from ..save_errors import SaveError, SavePathError
from ..save_views import _FIELDS
from .policy import Policy, PolicyError
from .text import MAX_REPLY_CHARS, Cleaner, to_json_data

START = "start"
#: A larger block is listed by its keys instead of being parsed.
PARSE_LIMIT = 2_000_000
#: Refuse saves whose uncompressed state is larger than this (memory protection).
STATE_LIMIT = 2_000_000_000
KEYS_LIMIT = 200
_KEPT_OPEN = 2
_SESSION_RE = re.compile(r"session-\d{8}-\d{6}(?:-\d+)?")


class SaveShelf:
    """List, open and read the allowed saves."""

    def __init__(self, policy: Policy, user_dir: Callable[[], Path], cleaner: Cleaner):
        self._policy = policy
        self._user_dir = user_dir
        self._clean = cleaner
        self._open: dict[tuple[str, int, int], Save] = {}
        self._lock = threading.RLock()

    # --- finding saves -------------------------------------------------------

    def _files(self) -> dict[str, Path]:
        found: dict[str, Path] = {}
        saves_dir = self._user_dir() / "save games"
        if saves_dir.is_dir():
            for path in sorted(saves_dir.iterdir()):
                if self._is_save(path) and self._policy.allows_save(path.stem):
                    found[f"{START}/{path.stem}"] = path
        if self._policy.output.is_dir():
            for folder in sorted(self._policy.output.iterdir()):
                if not _SESSION_RE.fullmatch(folder.name) or folder.is_symlink():
                    continue
                for path in sorted(folder.iterdir()):
                    if self._is_save(path):
                        found[f"{folder.name}/{path.stem}"] = path
        return found

    @staticmethod
    def _is_save(path: Path) -> bool:
        return path.suffix.lower() == ".ck3" and path.is_file() and not path.is_symlink()

    def list(self, limit: int = 100) -> dict[str, Any]:
        """Return the ids of the readable saves, the most recent first."""
        rows = []
        for key, path in self._files().items():
            stat = path.stat()
            rows.append((stat.st_mtime, key, stat.st_size))
        rows.sort(reverse=True)
        return {
            "saves": [
                {
                    "save": self._clean(key),
                    "size_mb": round(size / 1e6, 1),
                    "written": time.strftime("%Y-%m-%d %H:%M", time.localtime(mtime)),
                }
                for mtime, key, size in rows[:limit]
            ],
            "not_shown": max(0, len(rows) - limit),
        }

    def starting_save(self, name: str) -> str:
        """Return the exact name of an allowed save to launch, or raise."""
        wanted = name.strip().removesuffix(".ck3").removeprefix(f"{START}/").casefold()
        names = [key.split("/", 1)[1] for key in self._files() if key.startswith(f"{START}/")]
        for candidate in names:
            if candidate.casefold() == wanted:
                return candidate
        listed = ", ".join(names[:20]) or "none was found"
        raise PolicyError(f"the save {name[:80]!r} is not allowed or does not exist ({listed})")

    def open(self, key: str) -> Save:
        """Open an allowed save, or return it if it is still open. Hold :meth:`reading`."""
        path = self._files().get(key)
        if path is None:
            raise PolicyError(f"unknown save {key[:120]!r}: call list_saves for the valid names")
        stat = path.stat()
        cache_key = (str(path), stat.st_size, stat.st_mtime_ns)
        save = self._open.pop(cache_key, None)
        if save is None:
            save = Save.open(path)
            if save.size > STATE_LIMIT:
                raise SaveError("this save is too large to be read safely")
        self._open[cache_key] = save  # most recently used last
        while len(self._open) > _KEPT_OPEN:
            self._release(self._open.pop(next(iter(self._open))))
        return save

    @staticmethod
    def _release(save: Save) -> None:
        save.__exit__(None, None, None)

    def release_all(self) -> None:
        """Free the memory held by open saves."""
        with self._lock:
            for save in self._open.values():
                self._release(save)
            self._open.clear()

    # --- reading -------------------------------------------------------------

    def summary(self, key: str) -> dict[str, Any]:
        """Return the header of a save, without reading its game state."""
        with self._lock:
            save = self.open(key)
            meta = save.meta
            return self._shown(
                key,
                {
                    "date": meta.date,
                    "game_version": meta.version,
                    "player_name": meta.player_name,
                    "title_name": meta.title_name,
                    "uncompressed_mb": round(save.size / 1e6, 1),
                },
            )

    def character(self, key: str, character_id: int | None) -> dict[str, Any]:
        """Return the common fields of a character, the played one by default."""
        with self._lock:
            save = self.open(key)
            if character_id is None:
                character_id = save.player_id
                if character_id is None:
                    raise SavePathError("this save has no played character: give a character id")
            view = save.character(character_id)
            fields = {"id": view.id, "alive": view.alive}
            for name in _FIELDS:
                value = getattr(view, name)
                fields[name] = dict(value) if name == "skills" else value
            return self._shown(key, fields)

    def read(self, key: str, path: list[str | int], offset: int, limit: int) -> dict[str, Any]:
        """Return the value at ``path``, or its keys when it is too large to show."""
        limit = min(limit, KEYS_LIMIT)
        with self._lock:
            save = self.open(key)
            data = save._gamestate()
            if not path:
                entries = save._get_block_index(data, 0, len(data))
                return self._keys(key, path, entries, offset, limit)
            matches, parent, _ = save._walk_index(data, tuple(path), allow_list_fallback=True)
            if matches is None:  # the path goes on inside a list, read as a whole
                if parent is None or parent.end - parent.start > PARSE_LIMIT:
                    raise SavePathError("the list on this path is too large to be read")
                return self._page(key, path, save.raw(*path), offset, limit)
            if len(matches) > 1:
                total = len(matches)
                chosen = matches[offset : offset + limit]
                if sum(entry.end - entry.start for entry in chosen) > PARSE_LIMIT:
                    raise SavePathError(
                        f"this key appears {total} times and the values are too large: "
                        "ask for fewer with limit"
                    )
                values = [parse_value(data, entry.start, entry.end) for entry in chosen]
                return self._shown(
                    key, values, path=path, repeated_key=total, offset=offset, total=total
                )
            entry = matches[0]
            if entry.end - entry.start > PARSE_LIMIT:
                if not _is_brace_block(data, entry):
                    raise SavePathError("this value is too large to be read")
                entries = save._get_block_index(data, entry.start + 1, entry.end - 1)
                if not entries:
                    raise SavePathError("this list is too large to be read")
                return self._keys(key, path, entries, offset, limit)
            value = parse_value(data, entry.start, entry.end)
            return self._page(key, path, value, offset, limit)

    def _keys(self, key, path, entries, offset, limit) -> dict[str, Any]:
        """Describe a large block by its distinct keys, one page at a time."""
        names = list(dict.fromkeys(entry.key for entry in entries))
        # Keys only: values are read by adding one of them to the path.
        return self._shown(
            key,
            names[offset : offset + limit],
            path=path,
            shows="keys only",
            offset=offset,
            total=len(names),
        )

    def _page(self, key, path, value, offset, limit) -> dict[str, Any]:
        """Show a parsed value; a long list or block is cut to the requested page."""
        if isinstance(value, list) and len(value) > limit:
            return self._shown(
                key, value[offset : offset + limit], path=path, offset=offset, total=len(value)
            )
        if hasattr(value, "items") and len(value) > limit:
            pairs = value.items()[offset : offset + limit]
            page = type(value)(pairs)
            return self._shown(key, page, path=path, offset=offset, total=len(value))
        return self._shown(key, value, path=path)

    def compare(
        self, before: str, after: str, path: list[str | int], max_changes: int
    ) -> dict[str, Any]:
        """List what changed at ``path`` between two saves."""
        with self._lock:
            saves = [self.open(before), self.open(after)]
            if not (len(path) == 2 and path[0] == "character"):
                for save in saves:
                    self._check_size(save, path)
            diff = Save.diff(*saves, scope=tuple(path), max_changes=max_changes)
        lines, left_out = self._clean.lines(str(change) for change in diff)
        return {
            "before": before,
            "after": after,
            "changes_not_shown": diff.truncated + left_out,
            "game_text": lines,
        }

    def _check_size(self, save: Save, path: list[str | int]) -> None:
        try:
            matches, parent, _ = save._walk_index(
                save._gamestate(), tuple(path), allow_list_fallback=True
            )
        except SavePathError:
            return  # absent from this save: Save.diff reports it
        size = sum(entry.end - entry.start for entry in matches or ([parent] if parent else []))
        if size > PARSE_LIMIT:
            raise SavePathError("this block is too large to compare: give a longer path")

    def _shown(self, key: str, value: Any, **details: Any) -> dict[str, Any]:
        shown = to_json_data(value, self._clean, MAX_REPLY_CHARS)
        return {"save": key, **details, "game_text": shown}
