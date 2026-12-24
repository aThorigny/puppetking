"""Moving a file into the output folder never loses the file already there."""

from __future__ import annotations

import errno
import os
from pathlib import Path

import pytest

from puppetking import safe_move
from puppetking.safe_move import SAVES_RECORD, is_run_save, move_file, record_run_save


@pytest.fixture
def src(tmp_path) -> Path:
    path = tmp_path / "saves" / "a.ck3"
    path.parent.mkdir()
    path.write_text("new", encoding="utf-8")
    return path


@pytest.fixture
def dest(tmp_path) -> Path:
    path = tmp_path / "out" / "a.ck3"
    path.parent.mkdir()
    return path


@pytest.fixture
def other_drive(monkeypatch):
    real_replace = os.replace

    def _replace(source, target):
        if Path(source).parent != Path(target).parent:
            raise OSError(errno.EXDEV, "not the same drive")
        real_replace(source, target)

    monkeypatch.setattr(safe_move.os, "replace", _replace)


def test_a_file_that_cannot_be_looked_at_is_never_replaced(src, dest, monkeypatch):
    dest.write_text("of the player", encoding="utf-8")
    real_lstat = os.lstat

    def _lstat(path, **kwargs):
        if Path(path) == dest:
            raise PermissionError(13, "access denied")
        return real_lstat(path, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(os, "lstat", _lstat)
        with pytest.raises(PermissionError):
            move_file(src, dest)
    assert src.read_text(encoding="utf-8") == "new"
    assert dest.read_text(encoding="utf-8") == "of the player"


def _files(folder: Path) -> dict[str, str]:
    return {p.name: p.read_text(encoding="utf-8") for p in folder.iterdir()}


def test_move_to_a_free_name(src, dest):
    assert move_file(src, dest) is None
    assert _files(dest.parent) == {"a.ck3": "new"}
    assert not src.exists()


def test_each_unknown_file_gets_its_own_name(src, dest):
    for text in ("one", "two"):
        dest.write_text(text, encoding="utf-8")
        src.write_text("new", encoding="utf-8")
        assert move_file(src, dest) is not None
    assert _files(dest.parent) == {"a.ck3": "new", "a_kept1.ck3": "one", "a_kept2.ck3": "two"}


def test_a_recorded_save_is_replaced_until_it_changes(src, dest):
    dest.write_text("run", encoding="utf-8")
    record_run_save(dest)
    assert is_run_save(dest)
    dest.write_text("changed by the player", encoding="utf-8")
    assert not is_run_save(dest)
    assert move_file(src, dest) == dest.with_name("a_kept1.ck3")


@pytest.mark.parametrize("text", ["", "[]", "{", '{"a.ck3": 3}', '{"a.ck3": ["x", 1]}', "\xff"])
def test_a_damaged_record_keeps_the_file(src, dest, text):
    dest.write_text("run", encoding="utf-8")
    (dest.parent / SAVES_RECORD).write_text(text, encoding="latin-1")
    assert move_file(src, dest) is not None
    record_run_save(dest)
    assert is_run_save(dest)


def test_the_record_forgets_deleted_saves(dest):
    for name in ("a.ck3", "B.ck3", "c.ck3"):
        dest.with_name(name).write_text(name, encoding="utf-8")
        record_run_save(dest.with_name(name))
    dest.unlink()
    record_run_save(dest.with_name("c.ck3"))
    assert set(safe_move._read_record(dest.parent)) == {"B.ck3", "c.ck3"}


def test_a_failed_move_changes_nothing(src, dest, monkeypatch):
    dest.write_text("player", encoding="utf-8")

    def _locked(*_args):
        raise PermissionError("in use")

    monkeypatch.setattr(safe_move.os, "replace", _locked)
    with pytest.raises(PermissionError):
        move_file(src, dest)
    assert _files(dest.parent) == {"a.ck3": "player"}
    assert src.exists()


def test_other_drive(src, dest, other_drive):
    dest.write_text("player", encoding="utf-8")
    assert move_file(src, dest) == dest.with_name("a_kept1.ck3")
    assert _files(dest.parent) == {"a.ck3": "new", "a_kept1.ck3": "player"}
    assert not src.exists()


def test_other_drive_full(src, dest, other_drive, monkeypatch):
    dest.write_text("player", encoding="utf-8")

    def _full(_source, target):
        Path(target).write_text("ne", encoding="utf-8")
        raise OSError(errno.ENOSPC, "disk full")

    monkeypatch.setattr(safe_move.shutil, "copy2", _full)
    with pytest.raises(OSError, match="disk full"):
        move_file(src, dest)
    assert _files(dest.parent) == {"a.ck3": "player"}
    assert src.read_text(encoding="utf-8") == "new"


def test_other_drive_with_the_source_still_open(src, dest, other_drive, monkeypatch):
    dest.write_text("player", encoding="utf-8")
    real_unlink = Path.unlink

    def _unlink(self, *args, **kwargs):
        if self == src:
            raise PermissionError("in use")
        real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", _unlink)
    with pytest.raises(PermissionError):
        move_file(src, dest)
    assert _files(dest.parent) == {"a.ck3": "player"}
    assert src.exists()


class _NotSameDevice(OSError):
    winerror = 17  # ERROR_NOT_SAME_DEVICE, whatever errno Python maps it to


def test_windows_error_for_another_drive(src, dest, monkeypatch):
    real_replace = os.replace

    def _replace(source, target):
        if Path(source).parent != Path(target).parent:
            raise _NotSameDevice(0, "The system cannot move the file to a different disk drive")
        real_replace(source, target)

    monkeypatch.setattr(safe_move.os, "replace", _replace)
    assert move_file(src, dest) is None
    assert _files(dest.parent) == {"a.ck3": "new"}


def test_a_record_that_cannot_be_written_leaves_no_temporary_file(dest, monkeypatch):
    dest.write_text("run", encoding="utf-8")

    def _full(*_args):
        raise OSError(28, "disk full")

    monkeypatch.setattr(safe_move.os, "replace", _full)
    with pytest.raises(OSError, match="disk full"):
        record_run_save(dest)
    assert _files(dest.parent) == {"a.ck3": "run"}
