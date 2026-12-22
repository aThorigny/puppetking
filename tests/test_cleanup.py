"""Plans and cleanups of an output folder shared by several runs."""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from puppetking import cleanup, output_files
from puppetking.cleanup import (
    CleanupPolicy,
    format_size,
    parse_size,
    plan_cleanup,
    run_cleanup,
)
from puppetking.output_files import OutputFile, append_entry

NOW = datetime(2026, 12, 22, 12, 0).astimezone()
DEAD_PID = 2**22 + 12345  # above the highest process id of Linux


class Folder:
    """An output folder filled by invented runs that have ended."""

    def __init__(self, root: Path) -> None:
        self.root = root
        root.mkdir()

    def add(self, name: str, days_ago: float, size: int = 100, **fields) -> OutputFile:
        kind = "capture" if name.endswith(".png") else "save"
        path = self.root / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b"x" * size)
        at = NOW - timedelta(days=days_ago)
        st = path.lstat()
        data = {
            "path": name,
            "kind": kind,
            "size": st.st_size,
            "mtime_ns": st.st_mtime_ns,
            "run": f"{at:%Y%m%d-%H%M%S}-7",
            "at": at.isoformat(),
            "pid": DEAD_PID,
            "pid_started": 1.0,
            "host": output_files._host(),
            **fields,
        }
        entry = OutputFile(**data)
        append_entry(self.root, entry)
        return entry

    def names(self) -> set[str]:
        ours = {output_files.RECORD_FILE, cleanup.LOCK_FILE, "pilot_log.txt"}
        found = {p.relative_to(self.root).as_posix() for p in self.root.rglob("*") if p.is_file()}
        return found - ours


@pytest.fixture
def out(tmp_path, monkeypatch) -> Folder:
    monkeypatch.setattr(cleanup, "_now", lambda: NOW)
    monkeypatch.setattr(output_files.status, "_process_start", lambda pid: None)
    monkeypatch.setattr(output_files, "_access_denied", lambda pid: False)
    return Folder(tmp_path / "out")


def _paths(items) -> list[str]:
    return [item.path for item in items]


# --- policy -------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("text", "size"),
    [("5GB", 5 * 1024**3), ("1.5 mb", 1572864), ("10KiB", 10240), ("7", 7), (12, 12)],
)
def test_parse_size(text, size):
    assert parse_size(text) == size


@pytest.mark.parametrize("text", ["", "GB", "-5GB", "5 cats", "0", "1e9", 0, -1])
def test_parse_size_refuses(text):
    with pytest.raises(ValueError):
        parse_size(text)


def test_format_size():
    assert [format_size(n) for n in (5, 2048, 167 * 1024**2, 1400 * 1024**2)] == [
        "5 bytes",
        "2 KB",
        "167 MB",
        "1.4 GB",
    ]


@pytest.mark.parametrize(
    "fields",
    [
        {"max_runs": 0},
        {"max_runs": -1},
        {"max_runs": True},
        {"max_runs": 1.5},
        {"max_age_days": 0},
        {"max_age_days": float("nan")},
        {"max_age_days": float("inf")},
        {"max_size": "lots"},
    ],
)
def test_policy_refuses(fields):
    with pytest.raises(ValueError):
        CleanupPolicy(**fields)


def test_policy_types():
    with pytest.raises(TypeError):
        CleanupPolicy(keep="baseline_*")
    with pytest.raises(TypeError):
        CleanupPolicy(max_size=True)
    assert CleanupPolicy(max_size="1KB").max_size == 1024
    assert not CleanupPolicy(keep=("a*",)).active


# --- nothing by default ---------------------------------------------------------------
def test_without_a_limit_nothing_is_done(out):
    out.add("a.ck3", 900)
    out.add("b.ck3", 1)
    plan = plan_cleanup(out.root, CleanupPolicy())
    assert plan.delete == plan.compress == plan.over_size == []
    assert plan.recorded_size == 200
    with pytest.raises(ValueError, match="nothing to do"):
        run_cleanup(out.root, CleanupPolicy())


def test_a_plan_writes_nothing(out):
    out.add("a.ck3", 9)
    out.add("b.ck3", 1)
    before = {p.name: p.stat().st_mtime_ns for p in out.root.iterdir()}
    policy = CleanupPolicy(max_runs=1, max_age_days=2, max_size=1, compress=True)
    assert _paths(plan_cleanup(out.root, policy).delete) == ["a.ck3"]
    assert {p.name: p.stat().st_mtime_ns for p in out.root.iterdir()} == before


def test_a_folder_without_a_record_is_left_alone(out):
    (out.root / "old.ck3").write_bytes(b"x" * 500)
    policy = CleanupPolicy(max_runs=1, max_age_days=1, max_size=1, compress=True)
    plan = plan_cleanup(out.root, policy)
    assert _paths(plan.unknown) == ["old.ck3"]
    assert run_cleanup(out.root, policy).deleted == []
    assert out.names() == {"old.ck3"}


# --- limits ---------------------------------------------------------------------------
def test_max_runs(out):
    for i, days in enumerate((5, 4, 3, 2)):
        out.add(f"s{i}.ck3", days)
        out.add(f"captures/c{i}.png", days, size=10)
    result = run_cleanup(out.root, CleanupPolicy(max_runs=2))
    assert _paths(result.deleted) == ["s0.ck3", "captures/c0.png", "s1.ck3", "captures/c1.png"]
    assert result.freed == 220
    assert out.names() == {"s2.ck3", "captures/c2.png", "s3.ck3", "captures/c3.png"}
    log = (out.root / "pilot_log.txt").read_text(encoding="utf-8")
    assert "cleanup: deleted s0.ck3 (100 bytes): older than the last 2 run(s)" in log


def test_max_age_never_deletes_the_most_recent_run(out):
    out.add("old.ck3", 90)
    out.add("last.ck3", 60)
    plan = plan_cleanup(out.root, CleanupPolicy(max_age_days=30))
    assert [(i.path, i.reason) for i in plan.kept] == [("last.ck3", "part of the most recent run")]
    run_cleanup(out.root, CleanupPolicy(max_age_days=30))
    assert out.names() == {"last.ck3"}


def test_the_most_recent_run_follows_the_record_not_the_clock(out):
    out.add("wrong_clock.ck3", -400)
    out.add("last.ck3", 3)
    assert _paths(plan_cleanup(out.root, CleanupPolicy(max_runs=1)).delete) == ["wrong_clock.ck3"]


def test_max_size_deletes_oldest_first_and_saves_before_captures(out):
    out.add("captures/c.png", 5, size=10)
    out.add("a.ck3", 5)
    out.add("b.ck3", 4)
    out.add("last.ck3", 1)
    plan = plan_cleanup(out.root, CleanupPolicy(max_size=250))
    assert _paths(plan.over_size) == ["a.ck3"]
    run_cleanup(out.root, CleanupPolicy(max_size=250))
    assert out.names() == {"captures/c.png", "b.ck3", "last.ck3"}


def test_max_size_says_what_it_cannot_free(out):
    out.add("a.ck3", 5)
    out.add("last.ck3", 1, size=300)
    plan = plan_cleanup(out.root, CleanupPolicy(max_size=100))
    assert _paths(plan.over_size) == ["a.ck3"]
    assert plan.excess == 200
    run_cleanup(out.root, CleanupPolicy(max_size=100))
    assert out.names() == {"last.ck3"}


def test_limits_add_up_without_counting_a_file_twice(out):
    out.add("a.ck3", 50)
    out.add("b.ck3", 5)
    out.add("c.ck3", 4)
    out.add("d.ck3", 1)
    plan = plan_cleanup(out.root, CleanupPolicy(max_age_days=30, max_size=250))
    assert _paths(plan.delete) == ["a.ck3"]
    assert _paths(plan.over_size) == ["b.ck3"]
    run_cleanup(out.root, CleanupPolicy(max_age_days=30, max_size=250))
    assert out.names() == {"c.ck3", "d.ck3"}


def test_keep_patterns(out):
    out.add("Baseline_1.ck3", 9)
    out.add("a.ck3", 8)
    out.add("last.ck3", 1)
    run_cleanup(out.root, CleanupPolicy(max_runs=1, keep=("baseline_*",)))
    assert out.names() == {"Baseline_1.ck3", "last.ck3"}


# --- what is never touched --------------------------------------------------------------
def test_files_puppet_king_did_not_write_are_never_deleted(out):
    out.add("a.ck3", 9)
    out.add("last.ck3", 1)
    for name in ("my_campaign.ck3", "autosave.ck3", "captures/mine.png", "notes.txt"):
        path = out.root / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b"player")
    policy = CleanupPolicy(max_runs=1, max_age_days=0.001, max_size=1)
    plan = plan_cleanup(out.root, policy)
    assert _paths(plan.unknown) == ["autosave.ck3", "my_campaign.ck3"]
    run_cleanup(out.root, policy)
    assert out.names() == {
        "my_campaign.ck3",
        "autosave.ck3",
        "captures/mine.png",
        "notes.txt",
        "last.ck3",
    }


def test_a_name_reused_by_the_player_is_kept(out):
    out.add("checkpoint.ck3", 9)
    out.add("last.ck3", 1)
    (out.root / "checkpoint.ck3").write_bytes(b"player save under the same name")
    result = run_cleanup(out.root, CleanupPolicy(max_runs=1))
    assert result.deleted == []
    plan = plan_cleanup(out.root, CleanupPolicy(max_runs=1))
    assert [(i.path, i.reason) for i in plan.kept] == [
        ("checkpoint.ck3", "changed since Puppet King wrote it")
    ]
    assert plan.unknown == []


def test_a_name_reused_by_a_newer_run_belongs_to_that_run(out):
    out.add("checkpoint.ck3", 9)
    out.add("middle.ck3", 5)
    out.add("checkpoint.ck3", 1)
    run_cleanup(out.root, CleanupPolicy(max_runs=1))
    assert out.names() == {"checkpoint.ck3"}


def test_guardian_backups_block_everything(out):
    out.add("a.ck3", 9)
    out.add("last.ck3", 1)
    backup = out.root / "_guardian_backup" / "save games"
    backup.mkdir(parents=True)
    (backup / "autosave.ck3").write_bytes(b"the only copy")
    policy = CleanupPolicy(max_runs=1, max_size=1, compress=True)
    plan = plan_cleanup(out.root, policy)
    assert "_guardian_backup" in (plan.blocked or "")
    assert plan.delete == plan.compress == plan.over_size == []
    result = run_cleanup(out.root, policy)
    assert result.blocked == plan.blocked
    assert out.names() == {"a.ck3", "last.ck3", "_guardian_backup/save games/autosave.ck3"}


def test_a_session_starting_during_the_cleanup_stops_it(out, monkeypatch):
    out.add("a.ck3", 9)
    out.add("b.ck3", 8)
    out.add("last.ck3", 1)
    real = cleanup.remove_file

    def _remove_then_launch(root, entry):
        problem = real(root, entry)
        (root / "_guardian_backup").mkdir()
        (root / "_guardian_backup" / "snapshot.json").write_text("{}", encoding="utf-8")
        return problem

    monkeypatch.setattr(cleanup, "remove_file", _remove_then_launch)
    result = run_cleanup(out.root, CleanupPolicy(max_runs=1))
    assert _paths(result.deleted) == ["a.ck3"]
    assert result.blocked is not None
    assert (out.root / "b.ck3").exists()


def test_a_run_still_going_on_is_kept(out, monkeypatch):
    out.add("live.ck3", 9, pid=77, pid_started=5.0)
    out.add("dead.ck3", 8)
    out.add("last.ck3", 1)
    monkeypatch.setattr(
        output_files.status, "_process_start", lambda pid: 5.0 if pid == 77 else None
    )
    policy = CleanupPolicy(max_runs=1, max_size=1)
    plan = plan_cleanup(out.root, policy)
    assert [(i.path, i.reason) for i in plan.kept] == [
        ("live.ck3", "its run is still going on")
    ]
    run_cleanup(out.root, policy)
    assert out.names() == {"live.ck3", "last.ck3"}


def test_a_file_replaced_after_the_plan_is_kept(out, monkeypatch):
    out.add("a.ck3", 9)
    out.add("last.ck3", 1)
    real = cleanup.plan_cleanup

    def _plan_then_replace(folder, policy):
        plan = real(folder, policy)
        (out.root / "a.ck3").write_bytes(b"written by a new run")
        return plan

    monkeypatch.setattr(cleanup, "plan_cleanup", _plan_then_replace)
    result = run_cleanup(out.root, CleanupPolicy(max_runs=1))
    assert [(i.path, i.reason) for i in result.kept] == [
        ("a.ck3", "changed since Puppet King wrote it")
    ]
    assert (out.root / "a.ck3").read_bytes() == b"written by a new run"


def test_a_file_that_cannot_be_deleted_does_not_stop_the_others(out, monkeypatch):
    out.add("open.ck3", 9)
    out.add("b.ck3", 8)
    out.add("last.ck3", 1)
    real = os.unlink

    def _unlink(path, *args, **kwargs):
        if Path(path).name == "open.ck3":
            raise PermissionError(13, "in use")
        real(path, *args, **kwargs)

    monkeypatch.setattr(output_files.os, "unlink", _unlink)
    result = run_cleanup(out.root, CleanupPolicy(max_runs=1))
    assert _paths(result.deleted) == ["b.ck3"]
    assert _paths(result.kept) == ["open.ck3"]
    assert result.freed == 100


def test_max_size_goes_on_when_a_file_cannot_be_deleted(out, monkeypatch):
    """Only files of the plan are deleted, even when one of them stays."""
    out.add("open.ck3", 9)
    out.add("b.ck3", 8)
    out.add("c.ck3", 7)
    out.add("last.ck3", 1)
    monkeypatch.setattr(
        cleanup,
        "remove_file",
        lambda root, entry: "open" if entry.path == "open.ck3" else (root / entry.path).unlink(),
    )
    planned = _paths(plan_cleanup(out.root, CleanupPolicy(max_size=200)).over_size)
    result = run_cleanup(out.root, CleanupPolicy(max_size=200))
    assert planned == ["open.ck3", "b.ck3"]
    assert _paths(result.deleted) == ["b.ck3"]
    assert (out.root / "c.ck3").exists()


# --- two cleanups at once -----------------------------------------------------------------
def test_a_second_cleanup_does_nothing(out):
    out.add("a.ck3", 9)
    out.add("last.ck3", 1)
    code = (
        "import sys; from pathlib import Path; from puppetking.cleanup import _lock\n"
        "with _lock(Path(sys.argv[1])) as alone:\n"
        "    print(alone, flush=True); sys.stdin.readline()"
    )
    src = str(Path(cleanup.__file__).resolve().parents[1])
    other = subprocess.Popen(  # noqa: S603  this Python, fixed code
        [sys.executable, "-c", code, str(out.root)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        env={**os.environ, "PYTHONPATH": src},
    )
    try:
        assert other.stdout.readline().strip() == "True"
        result = run_cleanup(out.root, CleanupPolicy(max_runs=1))
        assert result.blocked == "another cleanup is running in this folder"
        assert (out.root / "a.ck3").exists()
    finally:
        other.kill()  # the lock goes with the process, even without a clean exit
        other.communicate()
    assert _paths(run_cleanup(out.root, CleanupPolicy(max_runs=1)).deleted) == ["a.ck3"]


def test_a_lock_file_that_is_a_link_is_refused(out, tmp_path):
    out.add("a.ck3", 9)
    try:
        (out.root / cleanup.LOCK_FILE).symlink_to(tmp_path / "elsewhere")
    except OSError:
        pytest.skip("symbolic links are not allowed here")
    with pytest.raises(OSError, match="not a regular file"):
        run_cleanup(out.root, CleanupPolicy(max_runs=1))
    assert not (tmp_path / "elsewhere").exists()
