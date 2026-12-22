"""The record of files written by a run, and the checks made before touching one."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from puppetking import output_files, status
from puppetking.output_files import (
    RECORD_FILE,
    append_entry,
    check_file,
    check_folder,
    read_record,
    record_file,
    remove_file,
    session_in_folder,
    why_in_use,
)


@pytest.fixture
def out(tmp_path) -> Path:
    folder = tmp_path / "out"
    folder.mkdir()
    return folder


def _save(out: Path, name: str = "a.ck3", text: str = "content"):
    path = out / name
    path.write_text(text, encoding="utf-8")
    return record_file(out, path, "save")


def _symlink(link: Path, target: Path, folder: bool = False) -> None:
    try:
        link.symlink_to(target, target_is_directory=folder)
    except OSError:
        pytest.skip("symbolic links are not allowed here")


def test_record_and_read_back(out):
    entry = _save(out)
    assert read_record(out) == [entry]
    assert entry.pid == os.getpid()
    assert entry.run.endswith(f"-{os.getpid()}")
    assert check_file(out, entry) is None


def test_the_record_holds_no_absolute_path_and_no_computer_name(out):
    import platform

    _save(out)
    text = (out / RECORD_FILE).read_text(encoding="utf-8")
    assert str(out) not in text
    if len(platform.node()) > 3:
        assert platform.node() not in text


def test_all_files_of_a_process_share_a_run(out):
    assert _save(out, "a.ck3").run == _save(out, "b.ck3").run


def test_only_known_places_can_be_recorded(out, tmp_path):
    outside = tmp_path / "outside.ck3"
    outside.write_text("x", encoding="utf-8")
    with pytest.raises(ValueError):
        record_file(out, outside, "save")
    (out / "notes.txt").write_text("x", encoding="utf-8")
    with pytest.raises(ValueError, match="not a file Puppet King records"):
        record_file(out, out / "notes.txt", "save")
    assert read_record(out) == []


@pytest.mark.parametrize(
    "path",
    [
        "../a.ck3",
        "/a.ck3",
        "C:/a.ck3",
        "C:a.ck3",
        "..\\a.ck3",
        "sub/a.ck3",
        "_guardian_backup/root/last_save.ck3",
        "_guardian_backup/save games/autosave.ck3",
        "a.ck3:stream",
        "a.ck3 ",
        "a.ck3\n",
        "A~1.ck3 .ck3",
        "",
    ],
)
def test_a_record_cannot_name_another_place(out, path):
    entry = _save(out)
    line = json.dumps({**entry.to_dict(), "path": path})
    (out / RECORD_FILE).write_text(line + "\n", encoding="utf-8")
    assert read_record(out) == []


@pytest.mark.parametrize(
    "change",
    [
        {"v": 2},
        {"kind": "folder"},
        {"size": "7"},
        {"size": True},
        {"mtime_ns": None},
        {"run": "../../x"},
        {"at": "yesterday"},
        {"at": "2026-12-22T10:00:00"},
        {"pid": 1.5},
    ],
)
def test_invalid_lines_are_ignored(out, change):
    entry = _save(out)
    line = json.dumps({**entry.to_dict(), **change})
    with (out / RECORD_FILE).open("a", encoding="utf-8") as f:
        f.write(line + "\n[]\nnot json\n\n")
    assert read_record(out) == [entry]


def test_append_after_a_line_cut_short(out):
    first = _save(out, "a.ck3")
    with (out / RECORD_FILE).open("ab") as f:
        f.write(b'{"v":1,"path":"b.c')
    second = _save(out, "c.ck3")
    assert read_record(out) == [first, second]


def test_no_record(out):
    assert read_record(out) == []


def test_a_record_that_is_a_link_is_refused(out, tmp_path):
    entry = _save(out)
    target = tmp_path / "elsewhere.jsonl"
    (out / RECORD_FILE).replace(target)
    _symlink(out / RECORD_FILE, target)
    before = target.read_bytes()
    with pytest.raises(OSError, match="not a regular file"):
        read_record(out)
    with pytest.raises(OSError, match="not a regular file"):
        append_entry(out, entry)
    assert target.read_bytes() == before


# --- recognising a file -----------------------------------------------------------
def test_a_replaced_file_is_not_recognised(out):
    entry = _save(out)
    (out / "a.ck3").write_text("player", encoding="utf-8")
    assert check_file(out, entry) == "changed since Puppet King wrote it"
    assert remove_file(out, entry) == "changed since Puppet King wrote it"
    assert (out / "a.ck3").exists()


def test_same_size_but_another_date_is_not_recognised(out):
    entry = _save(out)
    os.utime(out / "a.ck3", ns=(entry.mtime_ns + 10**9, entry.mtime_ns + 10**9))
    assert remove_file(out, entry) == "changed since Puppet King wrote it"


def test_the_file_id_is_recorded(out):
    entry = _save(out)
    assert entry.file_id == os.lstat(out / "a.ck3").st_ino
    assert read_record(out)[0].file_id == entry.file_id


def test_a_copy_with_the_same_name_size_and_date_is_not_recognised(out):
    import shutil

    entry = _save(out)
    shutil.copy2(out / "a.ck3", out / "mine.ck3")  # keeps size and date
    os.replace(out / "mine.ck3", out / "a.ck3")
    assert os.lstat(out / "a.ck3").st_mtime_ns == entry.mtime_ns
    assert remove_file(out, entry) == "replaced or copied since Puppet King wrote it"
    assert (out / "a.ck3").exists()


def test_a_copied_output_folder_is_not_recognised(out, tmp_path):
    import shutil

    entry = _save(out)
    shutil.copytree(out, tmp_path / "copy")  # like Windows Explorer: keeps the dates
    assert check_file(tmp_path / "copy", entry) == "replaced or copied since Puppet King wrote it"
    assert check_file(out, entry) is None


def test_a_line_without_file_id_is_still_read(out):
    entry = replace(_save(out), file_id=None)
    data = entry.to_dict()
    assert "file_id" not in data
    assert output_files.OutputFile.from_dict(data) == entry
    assert check_file(out, entry) is None


def test_missing_file(out):
    entry = _save(out)
    assert remove_file(out, entry) is None
    assert remove_file(out, entry) == "missing"


def test_a_link_is_never_followed(out, tmp_path):
    entry = _save(out)
    target = tmp_path / "player.ck3"
    (out / "a.ck3").replace(target)
    _symlink(out / "a.ck3", target)
    assert remove_file(out, entry) == "a link, not a regular file"
    assert target.exists() and (out / "a.ck3").is_symlink()


def test_a_linked_captures_folder_is_not_entered(out, tmp_path):
    captures = out / "captures"
    captures.mkdir()
    (captures / "failure_1.png").write_bytes(b"png")
    entry = record_file(out, captures / "failure_1.png", "capture")
    assert check_file(out, entry) is None
    elsewhere = tmp_path / "elsewhere"
    captures.replace(elsewhere)
    _symlink(captures, elsewhere, folder=True)
    assert remove_file(out, entry) == "captures is a link, not a folder"
    assert (elsewhere / "failure_1.png").exists()


@pytest.mark.skipif(os.name != "nt", reason="junctions exist on Windows only")
def test_a_junction_is_not_entered(out, tmp_path):
    captures = out / "captures"
    captures.mkdir()
    (captures / "failure_1.png").write_bytes(b"png")
    entry = record_file(out, captures / "failure_1.png", "capture")
    elsewhere = tmp_path / "elsewhere"
    captures.replace(elsewhere)
    subprocess.run(  # noqa: S603  temporary folders of this test
        ["cmd", "/c", "mklink", "/J", str(captures), str(elsewhere)],  # noqa: S607
        check=True,
        capture_output=True,
    )
    assert remove_file(out, entry) == "captures is a link, not a folder"
    assert (elsewhere / "failure_1.png").exists()


def test_reparse_points_count_as_links():
    regular = 0o100644
    assert output_files._is_link(SimpleNamespace(st_mode=regular, st_file_attributes=0x420))
    assert not output_files._is_link(SimpleNamespace(st_mode=regular, st_file_attributes=0x20))


def test_a_hard_link_is_kept(out, tmp_path):
    entry = _save(out)
    try:
        os.link(out / "a.ck3", tmp_path / "other.ck3")
    except OSError:
        pytest.skip("hard links are not allowed here")
    assert "hard link" in (remove_file(out, entry) or "")
    assert (out / "a.ck3").exists()


@pytest.mark.skipif(os.name != "nt", reason="an open file can be deleted outside Windows")
def test_an_open_file_is_kept(out):
    entry = _save(out)
    with (out / "a.ck3").open("rb"):
        assert remove_file(out, entry) == "open in another program, or read-only"
    assert (out / "a.ck3").exists()


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (PermissionError(13, "denied"), "open in another program, or read-only"),
        (FileNotFoundError(2, "gone"), "missing"),
        (OSError(5, "I/O error"), "cannot be deleted (I/O error)"),
    ],
)
def test_a_failed_deletion_is_explained(out, monkeypatch, error, reason):
    entry = _save(out)

    def _fail(path):
        raise error

    monkeypatch.setattr(output_files.os, "unlink", _fail)
    assert remove_file(out, entry) == reason


# --- folders -----------------------------------------------------------------------
def test_check_folder(out, tmp_path):
    assert check_folder(out / ".." / "out") == out.resolve()
    with pytest.raises(FileNotFoundError):
        check_folder(tmp_path / "absent")
    (tmp_path / "file").write_text("x", encoding="utf-8")
    with pytest.raises(NotADirectoryError):
        check_folder(tmp_path / "file")
    with pytest.raises(ValueError, match="root of a drive"):
        check_folder(tmp_path.anchor)


def test_save_games_is_refused_also_through_a_link(tmp_path):
    folder = tmp_path / "Save Games" / "sub"
    folder.mkdir(parents=True)
    for path in (folder, folder.parent):
        with pytest.raises(ValueError, match="save games"):
            check_folder(path)
    _symlink(tmp_path / "results", folder.parent, folder=True)
    with pytest.raises(ValueError, match="save games"):
        check_folder(tmp_path / "results")


def test_session_in_folder(out, tmp_path):
    assert not session_in_folder(out)
    backup = out / "_guardian_backup"
    backup.mkdir()
    assert not session_in_folder(out)
    (backup / "snapshot.json").write_text("{}", encoding="utf-8")
    assert session_in_folder(out)


def test_a_guardian_folder_that_is_a_link_blocks(out, tmp_path):
    (tmp_path / "empty").mkdir()
    _symlink(out / "_guardian_backup", tmp_path / "empty", folder=True)
    assert session_in_folder(out)


# --- runs in progress ---------------------------------------------------------------
def test_the_current_process_is_in_use(out):
    assert why_in_use(_save(out)) == "its run is still going on"


def test_a_finished_process_is_not_in_use(out):
    code = (
        "import sys; from pathlib import Path; from puppetking import output_files as o;"
        "out = Path(sys.argv[1]); (out / 'b.ck3').write_text('x');"
        "o.record_file(out, out / 'b.ck3', 'save')"
    )
    src = str(Path(output_files.__file__).resolve().parents[1])
    env = {**os.environ, "PYTHONPATH": src}
    subprocess.run(  # noqa: S603  this Python, fixed code
        [sys.executable, "-c", code, str(out)], check=True, env=env
    )
    (entry,) = read_record(out)
    assert entry.pid != os.getpid()
    assert why_in_use(entry) is None


def test_a_reused_process_id_is_not_in_use(out, monkeypatch):
    entry = replace(_save(out), pid_started=100.0)
    monkeypatch.setattr(status, "_process_start", lambda pid: 200.0)
    assert why_in_use(entry) is None
    assert why_in_use(replace(entry, pid_started=None)) == "its run is still going on"


def test_doubt_counts_as_in_use(out, monkeypatch):
    entry = _save(out)
    assert "another computer" in (why_in_use(replace(entry, host="0" * 12)) or "")
    monkeypatch.setattr(status, "_process_start", lambda pid: None)
    monkeypatch.setattr(output_files, "_access_denied", lambda pid: True)
    assert why_in_use(entry) == "its run may still be going on"


def test_access_denied_answers_without_raising():
    assert output_files._access_denied(os.getpid()) is False
