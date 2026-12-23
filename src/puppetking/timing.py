"""Step timing records and JSON Lines journal for Puppet King sessions.

Every timed ``Game`` action produces an immutable :class:`StepRecord` using a
versioned schema (``v: 1``) designed to stay compatible with future trace and
benchmark tooling. :class:`Journal` appends records as UTF-8 JSON Lines and
reads them back while tolerating truncated lines after a crash.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, ClassVar, Self

SCHEMA_VERSION = 1
OUTCOMES: tuple[str, ...] = ("passed", "failed", "interrupted")

_clock = time.monotonic


def _now() -> datetime:
    """Return the current local timezone-aware timestamp."""
    return datetime.now().astimezone()


_REQUIRED_KEYS = ("id", "at", "kind", "label", "seconds", "ok")


def _check_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"field {name!r} must be an integer")
    return value


def _check_optional_int(value: Any, name: str) -> int | None:
    if value is None:
        return None
    return _check_int(value, name)


def _check_float(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"field {name!r} must be a number")
    return float(value)


def _check_optional_float(value: Any, name: str) -> float | None:
    if value is None:
        return None
    return _check_float(value, name)


def _check_str(value: Any, name: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"field {name!r} must be a string")
    return value


def _check_optional_str(value: Any, name: str) -> str | None:
    if value is None:
        return None
    return _check_str(value, name)


def _check_optional_bool(value: Any, name: str) -> bool | None:
    if value is None:
        return None
    if not isinstance(value, bool):
        raise TypeError(f"field {name!r} must be a boolean")
    return value


@dataclass(frozen=True)
class StepRecord:
    """Duration and metadata for a single completed ``Game`` action or step."""

    KINDS: ClassVar[tuple[str, ...]] = (
        "launch",
        "load",
        "run",
        "response",
        "advance",
        "wait",
        "save",
        "reload",
        "close",
        "step",
        "scenario",
        "series",
    )

    id: int
    parent: int | None
    at: str
    kind: str
    label: str
    seconds: float
    ok: bool
    pk: str
    mods: str | None = None
    series: str | None = None
    run: str | None = None
    scenario: str | None = None
    game: str | None = None
    days: int | None = None
    seconds_per_day: float | None = None
    save: str | None = None
    size_bytes: int | None = None
    outcome: str | None = None
    slow: bool | None = None
    v: int = SCHEMA_VERSION

    def to_dict(self) -> dict[str, Any]:
        """Serialize the record to a JSON-ready dict in canonical key order."""
        data: dict[str, Any] = {
            "v": self.v,
            "id": self.id,
            "parent": self.parent,
            "at": self.at,
            "series": self.series,
            "run": self.run,
            "scenario": self.scenario,
            "kind": self.kind,
            "label": self.label,
            "seconds": round(float(self.seconds), 3),
            "ok": self.ok,
            "game": self.game,
            "pk": self.pk,
            "mods": self.mods,
        }
        if self.days is not None:
            data["days"] = self.days
        if self.seconds_per_day is not None:
            data["seconds_per_day"] = round(float(self.seconds_per_day), 4)
        if self.save is not None:
            data["save"] = self.save
        if self.size_bytes is not None:
            data["size_bytes"] = self.size_bytes
        if self.outcome is not None:
            data["outcome"] = self.outcome
        if self.slow:
            data["slow"] = True
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Self:
        """Deserialize a :class:`StepRecord`, ignoring unknown keys.

        Raises :class:`ValueError` if a required key (``id``, ``at``, ``kind``,
        ``label``, ``seconds``, ``ok``) is missing, and :class:`TypeError` if
        ``data`` is not a mapping or a field has the wrong type.
        """
        if not isinstance(data, Mapping):
            raise TypeError("step record must be a JSON object")
        missing = [key for key in _REQUIRED_KEYS if key not in data or data[key] is None]
        if missing:
            raise ValueError(f"missing required field(s): {', '.join(missing)}")
        ok_val = data["ok"]
        if not isinstance(ok_val, bool):
            raise TypeError("field 'ok' must be a boolean")
        pk_raw = data.get("pk")
        pk_val = "" if pk_raw is None else _check_str(pk_raw, "pk")
        v_raw = data.get("v")
        v_val = SCHEMA_VERSION if v_raw is None else _check_int(v_raw, "v")
        return cls(
            id=_check_int(data["id"], "id"),
            parent=_check_optional_int(data.get("parent"), "parent"),
            at=_check_str(data["at"], "at"),
            kind=_check_str(data["kind"], "kind"),
            label=_check_str(data["label"], "label"),
            seconds=_check_float(data["seconds"], "seconds"),
            ok=ok_val,
            pk=pk_val,
            mods=_check_optional_str(data.get("mods"), "mods"),
            series=_check_optional_str(data.get("series"), "series"),
            run=_check_optional_str(data.get("run"), "run"),
            scenario=_check_optional_str(data.get("scenario"), "scenario"),
            game=_check_optional_str(data.get("game"), "game"),
            days=_check_optional_int(data.get("days"), "days"),
            seconds_per_day=_check_optional_float(data.get("seconds_per_day"), "seconds_per_day"),
            save=_check_optional_str(data.get("save"), "save"),
            size_bytes=_check_optional_int(data.get("size_bytes"), "size_bytes"),
            outcome=_check_optional_str(data.get("outcome"), "outcome"),
            slow=_check_optional_bool(data.get("slow"), "slow"),
            v=v_val,
        )


def mods_hash(mods: Iterable[str]) -> str | None:
    """Return the first 12 hex digits of SHA-256 over normalized, sorted mod paths."""
    normalized = sorted(m.replace("\\", "/").strip() for m in mods)
    if not normalized:
        return None
    payload = "\n".join(normalized).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:12]


def pk_version() -> str:
    """Return the installed Puppet King version string."""
    from puppetking import __version__

    return __version__


def clean_label(text: str, output_dir: Path) -> str:
    """Sanitize paths in ``text`` and replace line breaks with single spaces."""
    from . import report

    sanitized = report._sanitize(text, Path(output_dir))
    return re.sub(r"\r\n|\r|\n", " ", sanitized)


def default_path() -> Path:
    """Return the default per-user timings journal path under ``LOCALAPPDATA``."""
    local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app_data:
        base = Path(local_app_data)
    else:
        base = Path.home() / "AppData" / "Local"
    return base / "puppetking" / "timings.jsonl"


class Journal:
    """Append-only JSON Lines store for :class:`StepRecord` entries."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path else default_path()

    def append(self, record: StepRecord) -> None:
        """Append ``record`` as a single UTF-8 JSON line, creating parent folders."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        prefix = ""
        if self.path.exists() and self.path.stat().st_size > 0:
            with self.path.open("rb") as rb:
                rb.seek(-1, os.SEEK_END)
                if rb.read(1) != b"\n":
                    prefix = "\n"
        payload = json.dumps(record.to_dict(), ensure_ascii=False, separators=(",", ":"))
        line = f"{prefix}{payload}\n"
        with self.path.open("a", encoding="utf-8", newline="\n") as f:
            f.write(line)
            f.flush()

    def read(self) -> list[StepRecord]:
        """Read all valid records from the journal.

        Returns an empty list if the file does not exist. Blank lines and
        incomplete JSON lines (truncated mid-write after a crash) are ignored
        wherever they appear. A complete JSON line that is not a valid record
        is ignored if it is the last non-empty line, and raises
        :class:`ValueError` with the 1-based line number anywhere else.
        """
        if not self.path.exists():
            return []
        text = self.path.read_text(encoding="utf-8", errors="replace")
        non_empty = [
            (line_no, line)
            # Not splitlines(): it also cuts at characters that JSON leaves in a label.
            for line_no, line in enumerate(text.split("\n"), start=1)
            if line.strip()
        ]
        records: list[StepRecord] = []
        last_idx = len(non_empty) - 1
        for idx, (line_no, raw) in enumerate(non_empty):
            try:
                data = json.loads(raw)
            except (ValueError, RecursionError):
                continue
            try:
                record = StepRecord.from_dict(data)
            except (ValueError, TypeError) as exc:
                if idx == last_idx:
                    break
                raise ValueError(f"invalid journal line {line_no}") from exc
            records.append(record)
        return records


__all__ = [
    "OUTCOMES",
    "SCHEMA_VERSION",
    "Journal",
    "StepRecord",
    "default_path",
    "mods_hash",
]
