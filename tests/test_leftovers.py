"""Records of the sessions, and refusal to start while an earlier one was not restored."""

from __future__ import annotations

import json
import multiprocessing
import os
import time
from pathlib import Path

import pytest

import puppetking.guardian as guardian_mod
from puppetking import leftovers
from puppetking.guardian import Guardian, ProcessId, RestoreBusy, needs_restore, record_watcher
from puppetking.leftovers import LeftoverFiles

ME = ProcessId.current()
GONE = {"pid": 2**22 + 5, "start": 1.0}  # no such process, on Windows or Linux
REUSED = {"pid": os.getpid(), "start": 1.0}  # the number of a living process, used again


class Runs:
    """Runs with different output folders, on one CK3 user folder."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.user = root / "ck3"
        self.saves = self.user / "save games"
        self.saves.mkdir(parents=True)
        (self.saves / "autosave.ck3").write_text("player", encoding="utf-8")
        (self.saves / "campaign.ck3").write_text("campaign", encoding="utf-8")
        (self.user / "dlc_load.json").write_text("mods of the player", encoding="utf-8")

    def output(self, name: str) -> Path:
        return self.root / name

    def start(self, name: str, user: Path | None = None) -> Guardian:
        guardian = Guardian(user or self.user, self.output(name) / "_guardian_backup")
        guardian.protect()
        (guardian.user_dir / "dlc_load.json").write_text(f"mods of {name}", encoding="utf-8")
        return guardian

    def stop(self, name: str, session: dict = GONE, **snapshot: object) -> Guardian:
        """Start a run, then pretend that its process is ``session``."""
        guardian = self.start(name)
        edit(self.record(guardian), session=session)
        edit(guardian.backup_dir / "snapshot.json", session=session, **snapshot)
        return guardian

    @staticmethod
    def record(guardian: Guardian) -> Path:
        return leftovers.folder() / f"{guardian._id}.json"

    def refusal(self, name: str = "second") -> str:
        """Try to start a run that must be refused, and change nothing."""
        before = files(self.root)
        with pytest.raises(LeftoverFiles) as exc_info:
            self.start(name)
        assert files(self.root) == before
        return str(exc_info.value)

    def log(self, name: str) -> str:
        path = self.output(name) / "pilot_log.txt"
        return path.read_text(encoding="utf-8") if path.exists() else ""


def edit(path: Path, **changes: object) -> None:
    data = json.loads(path.read_text(encoding="utf-8")) | changes
    path.write_text(json.dumps(data), encoding="utf-8")


def files(root: Path) -> dict[str, bytes]:
    return {str(p): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


@pytest.fixture
def runs(tmp_path) -> Runs:
    return Runs(tmp_path)


def test_a_stopped_run_prevents_a_launch_into_another_folder(runs):
    first = runs.stop("first")
    message = runs.refusal()
    assert str(first.backup_dir) in message
    command = f'python -m puppetking restore "{runs.output("first")}" --user-dir "{runs.user}"'
    assert command in message

    Guardian.resume(runs.user, first.backup_dir).restore(runs.output("first"))
    second = runs.start("second")
    copy = second.backup_dir / "root" / "dlc_load.json"
    assert copy.read_text(encoding="utf-8") == "mods of the player"


def test_a_session_leaves_no_record_once_restored(runs):
    first = runs.start("first")
    record = json.loads(runs.record(first).read_text(encoding="utf-8"))
    assert record["user_dir"] == str(runs.user)
    assert record["backup_dir"] == str(first.backup_dir)
    assert record["session"] == {"pid": ME.pid, "start": ME.start}
    assert first.restore(runs.output("first")).anomalies == []
    assert list(leftovers.folder().glob("*.json")) == []
    assert not needs_restore(first.backup_dir)  # even before it is deleted


def test_a_launch_undone_leaves_no_record(runs, monkeypatch):
    first = runs.start("first")
    monkeypatch.setattr(Guardian, "discard", lambda self: False)  # Windows refuses to delete it
    assert first.undo_mod_list() is None
    assert not needs_restore(first.backup_dir)
    runs.start("second")


def test_the_same_process_is_refused_after_a_restoration_that_failed(runs):
    first = runs.start("first")
    message = runs.refusal()
    assert "call close() on that game again" in message and "puppetking restore" not in message
    assert "end this process" in message  # a close() that gave its report does nothing more
    with first.locked():
        first.restore(runs.output("first"))
    runs.start("second")


def test_a_living_session_is_named(runs):
    child = multiprocessing.get_context("spawn").Process(target=time.sleep, args=(60,))
    child.start()
    try:
        start = guardian_mod._process_start(child.pid)
        runs.stop("first", session={"pid": child.pid, "start": start})
        message = runs.refusal()
        assert f"process {child.pid}" in message and "puppetking restore" not in message
    finally:
        child.kill()
        child.join()
    assert "puppetking restore" in runs.refusal()


def test_a_watch_at_work_asks_for_a_moment(runs):
    first = runs.stop("first")
    record_watcher(first.backup_dir)  # this process stands for the watching one
    message = runs.refusal()
    assert "close any open CK3, then try again in a moment" in message
    assert "puppetking restore" not in message


def test_a_reused_process_number_is_not_the_session(runs):
    runs.stop("first", session=REUSED, watcher=REUSED)
    assert "puppetking restore" in runs.refusal()


def test_a_backup_deleted_by_the_player_is_forgotten(runs):
    first = runs.stop("first")
    guardian_mod.shutil.rmtree(runs.output("first"))
    second = runs.start("second")
    assert "dropped, its backup was deleted" in runs.log("second")
    assert list(leftovers.folder().glob("*.json")) == [runs.record(second)]
    assert first.backup_dir != second.backup_dir


def test_a_backup_replaced_by_the_one_of_a_later_run_is_forgotten(runs):
    first = runs.stop("first")
    old = runs.record(first).read_bytes()
    first.discard()
    later = runs.start("first")
    runs.record(first).write_bytes(old)
    assert [item.record.backup for item in leftovers.find(runs.user).leftovers] == [later._id]


@pytest.mark.parametrize("how", ["not found", "not ready", "link"])
def test_a_missing_drive_refuses_the_launch(runs, monkeypatch, how):
    first = runs.stop("first")
    drive = runs.output("first")
    if how == "link":
        drive.rename(runs.root / "elsewhere")
        try:
            drive.symlink_to(runs.root / "unplugged", target_is_directory=True)
        except OSError:
            pytest.skip("this account may not create links")
    else:
        # Windows says one or the other for a drive that is not there.
        error = FileNotFoundError if how == "not found" else PermissionError
        real_stat, real_read = Path.stat, Path.read_text

        def _stat(self, **kwargs):
            if self in (first.backup_dir, *first.backup_dir.parents):
                raise error(self)
            return real_stat(self, **kwargs)

        def _read(self, *args, **kwargs):
            if drive in self.parents:
                raise error(self)
            return real_read(self, *args, **kwargs)

        monkeypatch.setattr(Path, "stat", _stat)
        monkeypatch.setattr(Path, "read_text", _read)
        monkeypatch.setattr(leftovers.os.path, "lexists", lambda path: False)
    with pytest.raises(LeftoverFiles) as exc_info:
        leftovers.refuse(runs.user)
    message = str(exc_info.value)
    assert f"delete {runs.record(first)}" in message and str(first.backup_dir) in message
    assert runs.record(first).is_file()


@pytest.mark.parametrize(
    "text",
    ["", "{", "[]", "{}", '{"v": 99}', "[" * 100_000, "\udcff", '{"v": 1, "backup": 3}'],
)
def test_a_record_that_cannot_be_read_refuses_the_launch(runs, text):
    leftovers.folder().mkdir(parents=True)
    path = leftovers.folder() / "damaged.json"
    path.write_bytes(text.encode("utf-8", "surrogateescape"))
    assert str(path) in runs.refusal()
    path.unlink()
    runs.start("second")


@pytest.mark.parametrize(
    "changes",
    [
        {"user_dir": "relative"},
        {"backup_dir": "relative"},
        {"backup_dir": "a\0b"},
        {"user_dir": ""},
        {"session": {"pid": "1"}},
        {"session": None},
    ],
)
def test_a_record_with_a_wrong_field_refuses_the_launch(runs, changes):
    path = runs.record(runs.stop("first"))
    edit(path, **changes)
    assert str(path) in runs.refusal() and "cannot be read" in runs.refusal()


def test_a_damaged_backup_refuses_the_launch_without_the_command(runs):
    first = runs.stop("first")
    (first.backup_dir / "snapshot.json").write_text("{", encoding="utf-8")
    message = runs.refusal()
    assert "is damaged" in message and "python -m puppetking" not in message


def test_a_backup_with_another_name_has_no_command(runs):
    guardian = Guardian(runs.user, runs.root / "my backup")
    guardian.protect()
    edit(runs.record(guardian), session=GONE)
    message = runs.refusal()
    assert "docs/safety.md" in message and "python -m puppetking" not in message


def test_another_user_folder_is_not_concerned(runs, tmp_path):
    runs.stop("first")
    other = tmp_path / "other"
    other.mkdir()
    runs.start("second", user=other)


def test_a_user_folder_reached_through_a_link_is_the_same(runs, tmp_path):
    runs.stop("first")
    link = tmp_path / "link"
    try:
        link.symlink_to(runs.user, target_is_directory=True)
    except OSError:
        pytest.skip("this account may not create links")
    with pytest.raises(LeftoverFiles):
        Guardian(link, runs.output("second") / "_guardian_backup").protect()


def test_a_backup_kept_for_another_save_no_longer_prevents_a_launch(runs):
    first = runs.start("first")
    (runs.saves / "campaign.ck3").unlink()
    report = first.restore(runs.output("first"))
    assert report.anomalies == ["missing save: campaign.ck3"] and report.unrestored == []
    assert first.backup_dir.is_dir()
    with pytest.raises(FileExistsError, match="move or delete that folder") as exc_info:
        runs.start("first")
    assert not isinstance(exc_info.value, LeftoverFiles)
    runs.start("second")


@pytest.mark.parametrize("broken", ["copy", "move"])
def test_a_file_that_was_not_put_back_still_prevents_a_launch(runs, monkeypatch, broken):
    first = runs.start("first")
    (runs.saves / "new.ck3").write_text("new", encoding="utf-8")

    def _fail(*args, **kwargs):
        raise PermissionError("open in another program")

    with monkeypatch.context() as patch:
        if broken == "copy":
            patch.setattr(guardian_mod.shutil, "copy2", _fail)
        else:
            patch.setattr(guardian_mod, "move_file", _fail)
        report = first.restore(runs.output("first"))
    assert report.unrestored == report.anomalies != []
    assert needs_restore(first.backup_dir)
    runs.refusal()

    assert first.restore(runs.output("first")).anomalies == []
    runs.start("second")


def test_a_temporary_user_folder_has_no_record(runs, tmp_path):
    runs.stop("first")
    guardian = Guardian(runs.user, tmp_path / "x" / "_guardian_backup", temporary_user_dir=True)
    guardian.protect()  # not even refused: nothing of the player is there
    assert len(list(leftovers.folder().glob("*.json"))) == 1
    assert guardian.restore(tmp_path / "x").anomalies == []


def test_nothing_starts_when_the_record_cannot_be_written(runs, monkeypatch):
    def _fail(*args):
        raise OSError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(leftovers.os, "replace", _fail)
        with pytest.raises(OSError, match="cannot write the record of this session"):
            runs.start("first")
    assert not (runs.output("first") / "_guardian_backup" / "snapshot.json").exists()
    assert [path.name for path in leftovers.folder().iterdir()] in ([], [leftovers.LOCK_NAME])
    runs.start("first")


def test_a_backup_that_cannot_be_written_leaves_no_record(runs, monkeypatch):
    def _fail(*args):
        raise OSError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(guardian_mod, "_write_snapshot", _fail)
        with pytest.raises(OSError, match="disk full"):
            runs.start("first")
    assert list(leftovers.folder().glob("*.json")) == []


def test_two_sessions_never_start_together(runs, monkeypatch):
    monkeypatch.setattr(leftovers, "LOCK_WAIT", 0)
    with leftovers.locked(), pytest.raises(RestoreBusy, match="try again in a moment"):
        with leftovers.locked(0):
            pass


@pytest.mark.parametrize("name", ["../../victim", "C:\\victim", "", "A" * 32])
def test_the_name_of_a_backup_never_leads_to_another_file(runs, name):
    """``snapshot.json`` can come from someone else: its ``id`` is not trusted as a file name."""
    leftovers.folder().mkdir(parents=True)
    victim = leftovers.folder().parent.parent / "victim.json"
    victim.write_text("x", encoding="utf-8")
    leftovers.forget(name)
    assert victim.is_file()
    with pytest.raises(ValueError, match="identifier"):
        leftovers.write(name, runs.root, runs.user)
