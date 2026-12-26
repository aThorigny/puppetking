"""JSON files that can come from elsewhere, or be damaged, give the documented error only.

As in ``test_damaged_files.py``, the damage is drawn with a fixed seed.
"""

from __future__ import annotations

import copy
import json
import random
from pathlib import Path
from typing import Any

import pytest

from puppetking import leftovers
from puppetking.agent import keeper
from puppetking.error_baseline import BaselineError, read_baseline
from puppetking.guardian import AlreadyRestored, Guardian, recorded_process
from puppetking.output_files import RECORD_FILE, read_record
from puppetking.run_results import ResultsError, read_results
from puppetking.status import STATUS_FILE, format_status, read_status
from puppetking.timing import Journal

CASES = 300
WHEN = "2026-12-23T18:00:00+01:00"
RESULTS = {
    "format": 1,
    "puppetking_version": "0.4.0",
    "game_version": "1.21.2",
    "date": WHEN,
    "save": "Test",
    "mods": ["mod/a.mod"],
    "stopped": False,
    "tests": [{"test": "a", "status": "passed", "seconds": 1.5, "flaky": False, "error": None}],
}
BASELINE = {
    "format": 1,
    "created": "2026-12-23",
    "game_version": "1.21.2",
    "mods": ["mod/a.mod"],
    "errors": [{"signature": "x", "count": 2}],
}
STATUS = {
    "schema": 1,
    "state": "running",
    "series": "s",
    "run": "r",
    "pid": 4,
    "pid_started": 1.5,
    "scenario": {"index": 1, "total": 2, "name": "n"},
    "step": {"label": "l", "started": WHEN, "expected_s": 3.0},
    "done": 1,
    "failed": 0,
    "remaining": 1,
    "eta_s": 12.0,
    "eta_basis": "b",
}
RECORD = {
    "v": 1,
    "path": "a.ck3",
    "kind": "save",
    "size": 1,
    "mtime_ns": 2,
    "run": "20261223-180000-4",
    "at": WHEN,
    "pid": 4,
    "pid_started": 1.5,
    "host": "h",
    "file_id": 5,
}
STEP = {"id": 1, "at": WHEN, "kind": "step", "label": "l", "seconds": 1.5, "ok": True}
ORDERS = {"attempt": "a", "server": [4, 1.5], "game": [5, None], "state": "watch", "tied": False}
SESSION = {
    "alive": 1.5,
    "user_dir": str(Path("ck3").resolve()),
    "game_ended": 2.5,
    "left": None,
}
LAUNCH = {
    "v": 1,
    "backup": "0" * 32,
    "backup_dir": str(Path("out/_guardian_backup").resolve()),
    "user_dir": str(Path("ck3").resolve()),
    "session": {"pid": 4, "start": 1.5},
}
ODD = [
    *(None, True, -1, 0, 10**400, 1.5, float("inf"), float("nan"), "", "x", "../x", "9" * 5000),
    *("\0", "\ud800", "C:\\x", "\\\\server\\share", [], {}, [[]], [1, 2, 3], {"a": 1}),
]
RAW = [b"", b"{", b"[" * 100_000, b"9" * 5000, b"null", b"[]", b"\xff\xfe", b'{"format": 1e999}']


def _places(value: Any, path: tuple = ()) -> list[tuple]:
    found = [path] if path else []
    if not isinstance(value, (dict, list)):
        return found
    for key, child in value.items() if isinstance(value, dict) else enumerate(value):
        found += _places(child, (*path, key))
    return found


def _damaged(good: dict[str, Any], seed: int) -> bytes:
    if seed < len(RAW):
        return RAW[seed]
    draw = random.Random(seed)  # noqa: S311  not for security
    data = copy.deepcopy(good)
    for _ in range(draw.randint(1, 3)):
        *parents, last = draw.choice(_places(data))
        target = data
        for key in parents:
            target = target[key]
        if draw.random() < 0.2:
            del target[last]
        else:
            target[last] = copy.deepcopy(draw.choice(ODD))  # a later draw may damage it too
        if not data:
            break
    return json.dumps(data).encode("ascii")


def _baseline(path: Path) -> None:
    read_baseline(path)


def _results(path: Path) -> None:
    read_results(path)


def _status(path: Path) -> None:
    path.replace(path.with_name(STATUS_FILE))
    data = read_status(path.parent)
    if data is not None:
        format_status(data)


def _record(path: Path) -> None:
    path.replace(path.with_name(RECORD_FILE))
    read_record(path.parent)


def _session(path: Path) -> None:
    session = path.parent / "session"
    backup = session / keeper.BACKUP_NAME
    backup.mkdir(parents=True, exist_ok=True)
    (backup / "snapshot.json").write_text("{}", encoding="utf-8")
    path.replace(session / keeper.RECORD_NAME)
    [left] = keeper.recover_all(path.parent, is_running=lambda: False)
    assert left.status in ("failed", "active", "left")


def _launch(path: Path) -> None:
    # conftest.py gives each test its own folder of records.
    folder = leftovers.folder()
    folder.mkdir(parents=True, exist_ok=True)
    path.replace(folder / f"{LAUNCH['backup']}.json")
    found = leftovers.find()
    assert len(found.leftovers) + len(found.stale) == 1  # reported or dropped, never missed


def _orders(path: Path) -> None:
    path.replace(path.with_name(keeper.ORDERS_NAME))
    orders = keeper.Orders.read(path.parent)
    if orders is not None:
        orders.server.is_alive()
        if orders.game is not None:
            orders.game.is_alive()


def _journal(path: Path) -> None:
    Journal(path).read()


@pytest.mark.parametrize(
    ("good", "read", "expected"),
    [
        (RESULTS, _results, ResultsError),
        (BASELINE, _baseline, BaselineError),
        (STATUS, _status, ()),
        (RECORD, _record, ()),
        (SESSION, _session, ()),
        (LAUNCH, _launch, ()),
        (ORDERS, _orders, ()),
        (STEP, _journal, ValueError),
    ],
    ids=["results", "baseline", "status", "record", "session", "launch", "orders", "journal"],
)
def test_a_damaged_json_file_raises_only_the_documented_error(tmp_path, good, read, expected):
    path = tmp_path / "damaged.json"
    path.write_text(json.dumps(good), encoding="utf-8")
    read(path)  # the undamaged file is valid
    problems = {}
    for seed in range(CASES):
        data = _damaged(good, seed)
        path.write_bytes(data)
        try:
            read(path)
        except expected:
            pass
        except Exception as exc:  # noqa: BLE001  the point of the test
            problems.setdefault(f"{type(exc).__name__}: {str(exc)[:80]}", data[:300])
    assert problems == {}


def test_a_damaged_snapshot_restores_nothing_outside_of_the_user_folder(tmp_path):
    user_dir = tmp_path / "ck3"
    autosave = user_dir / "save games" / "autosave.ck3"
    autosave.parent.mkdir(parents=True)
    autosave.write_text("before", encoding="utf-8")
    outside = tmp_path / "outside.ck3"
    outside.write_text("mine", encoding="utf-8")
    backup = tmp_path / "out" / "_guardian_backup"
    Guardian(user_dir, backup).protect()
    snapshot = backup / "snapshot.json"
    good = json.loads(snapshot.read_text(encoding="utf-8"))
    problems = {}
    for seed in range(CASES):
        data = _damaged(good, seed)
        snapshot.write_bytes(data)
        try:
            guardian = Guardian.resume(user_dir, backup)
            for role in ("session", "watcher"):
                process = recorded_process(json.loads(data), role)
                assert process is None or process.is_alive() in (True, False)
            plan = guardian.preview()
        except (ValueError, AlreadyRestored):
            continue
        except Exception as exc:  # noqa: BLE001  the point of the test
            problems.setdefault(f"{type(exc).__name__}: {str(exc)[:80]}", data[:600])
            continue
        touched = [*plan.put_back, *plan.aside, *plan.moved]
        assert all(user_dir in path.parents for path in touched), data
    assert problems == {}
