"""Compressing saves: the exact save can always be read back, whatever goes wrong."""

from __future__ import annotations

import gzip
import os
from pathlib import Path

import pytest

from puppetking import cleanup, output_files, save_archive
from puppetking.cleanup import CleanupPolicy, plan_cleanup, run_cleanup
from puppetking.output_files import OutputFile, append_entry, read_record
from puppetking.save_archive import (
    ArchiveError,
    archive_path,
    compress_save,
    is_compressible,
    unpack_save,
)

DEAD_PID = 2**22 + 12345


def _content(kind: str = "00", number: int = 1) -> bytes:
    body = "".join(f"character_{i}={{ gold={i * number} }}\n" for i in range(2000))
    return f"SAV01{kind}{0:08x}{0:08x}\n".encode() + body.encode()


def _run(day: int) -> str:
    return f"202612{day:02d}-100000-7"


def _add(root: Path, name: str, day: int, content: bytes | None = None) -> OutputFile:
    data = _content(number=day) if content is None else content
    (root / name).write_bytes(data)
    st = (root / name).lstat()
    entry = OutputFile(
        path=name,
        kind="save",
        size=st.st_size,
        mtime_ns=st.st_mtime_ns,
        run=_run(day),
        at=f"2026-12-{day:02d}T10:00:00+01:00",
        pid=DEAD_PID,
        pid_started=1.0,
        host=output_files._host(),
    )
    append_entry(root, entry)
    return entry


@pytest.fixture
def out(tmp_path, monkeypatch) -> Path:
    monkeypatch.setattr(output_files.status, "_process_start", lambda pid: None)
    monkeypatch.setattr(output_files, "_access_denied", lambda pid: False)
    folder = tmp_path / "out"
    folder.mkdir()
    return folder


def _files(out: Path) -> set[str]:
    return {p.name for p in out.iterdir() if ".ck3" in p.name}


COMPRESS = CleanupPolicy(compress=True)


def test_round_trip(out):
    entry = _add(out, "a.ck3", 1)
    archive = compress_save(out, entry)
    assert archive.path == f"a_{_run(1)}.ck3.gz" == archive_path(entry)
    assert _files(out) == {archive.path}
    assert archive.size < entry.size
    assert (archive.run, archive.at, archive.original_size) == (entry.run, entry.at, entry.size)
    assert output_files.check_file(out, read_record(out)[-1]) is None
    assert archive.file_id == os.lstat(out / archive.path).st_ino
    restored = unpack_save(out / archive.path)
    assert restored == out / f"a_{_run(1)}.ck3"
    assert restored.read_bytes() == _content()
    assert (out / archive.path).exists()


def test_cleanup_compresses_all_but_the_most_recent_run(out):
    _add(out, "a.ck3", 1)
    _add(out, "b.ck3", 2)
    _add(out, "last.ck3", 3)
    assert [i.path for i in plan_cleanup(out, COMPRESS).compress] == ["a.ck3", "b.ck3"]
    result = run_cleanup(out, COMPRESS)
    assert [i.path for i in result.compressed] == ["a.ck3", "b.ck3"]
    assert result.freed > 0
    assert _files(out) == {f"a_{_run(1)}.ck3.gz", f"b_{_run(2)}.ck3.gz", "last.ck3"}
    again = run_cleanup(out, COMPRESS)
    assert again.compressed == again.deleted == again.kept == []


def test_archives_of_runs_that_reuse_a_name_do_not_collide(out):
    _add(out, "checkpoint.ck3", 1)
    _add(out, "other.ck3", 2)
    run_cleanup(out, COMPRESS)
    _add(out, "checkpoint.ck3", 3)
    _add(out, "last.ck3", 4)
    run_cleanup(out, COMPRESS)
    assert _files(out) == {
        f"checkpoint_{_run(1)}.ck3.gz",
        f"other_{_run(2)}.ck3.gz",
        f"checkpoint_{_run(3)}.ck3.gz",
        "last.ck3",
    }
    for day in (1, 3):
        data = gzip.decompress((out / f"checkpoint_{_run(day)}.ck3.gz").read_bytes())
        assert data == _content(number=day)


def test_archives_keep_the_age_of_their_run(out):
    _add(out, "a.ck3", 1)
    _add(out, "b.ck3", 2)
    _add(out, "last.ck3", 3)
    run_cleanup(out, COMPRESS)
    result = run_cleanup(out, CleanupPolicy(max_runs=2))
    assert [i.path for i in result.deleted] == [f"a_{_run(1)}.ck3.gz"]


def test_compressing_can_make_deleting_useless(out):
    entry = _add(out, "a.ck3", 1)
    last = _add(out, "last.ck3", 2)
    policy = CleanupPolicy(compress=True, max_size=last.size + entry.size - 1)
    plan = plan_cleanup(out, policy)
    assert [i.path for i in plan.over_size] == ["a.ck3"]
    result = run_cleanup(out, policy)
    assert result.deleted == []
    assert _files(out) == {f"a_{_run(1)}.ck3.gz", "last.ck3"}


def test_an_archive_is_deleted_when_still_over_the_size(out):
    _add(out, "a.ck3", 1)
    last = _add(out, "last.ck3", 2)
    result = run_cleanup(out, CleanupPolicy(compress=True, max_size=last.size))
    assert [i.path for i in result.deleted] == [f"a_{_run(1)}.ck3.gz"]
    assert _files(out) == {"last.ck3"}


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (_content("00"), True),
        (_content("01"), True),
        (_content("02"), False),
        (_content("03"), False),
        (b"not a save", False),
        (b"", False),
    ],
)
def test_only_uncompressed_saves(out, content, expected):
    (out / "a.ck3").write_bytes(content)
    assert is_compressible(out / "a.ck3") is expected


def test_missing_save_is_not_compressible(out):
    assert not is_compressible(out / "absent.ck3")


# --- interruptions ------------------------------------------------------------------------
def test_a_crash_while_writing_leaves_the_save_and_a_leftover_cleaned_later(out, monkeypatch):
    entry = _add(out, "a.ck3", 1)
    _add(out, "last.ck3", 2)

    class PowerCut(BaseException):
        pass

    def _die(source, entry, stream, should_stop):
        stream.write(b"half an archive")
        raise PowerCut

    with monkeypatch.context() as m:
        m.setattr(save_archive, "_write_archive", _die)
        m.setattr(Path, "unlink", lambda self, missing_ok=False: None)  # nothing runs after it
        with pytest.raises(PowerCut):
            compress_save(out, entry)
    assert (out / "a.ck3").read_bytes() == _content()
    (leftover,) = [n for n in _files(out) if n.endswith(".part")]
    plan = plan_cleanup(out, COMPRESS)
    assert [(i.path, i.reason) for i in plan.delete] == [(leftover, "unfinished archive")]
    run_cleanup(out, COMPRESS)
    assert _files(out) == {f"a_{_run(1)}.ck3.gz", "last.ck3"}


def test_a_crash_before_deleting_the_save_is_finished_later(out, monkeypatch):
    entry = _add(out, "a.ck3", 1)
    _add(out, "last.ck3", 2)
    copy = (out / "a.ck3").read_bytes()
    archive = compress_save(out, entry)
    (out / "a.ck3").write_bytes(copy)
    os.utime(out / "a.ck3", ns=(entry.mtime_ns, entry.mtime_ns))
    before = (out / archive.path).stat().st_mtime_ns
    result = run_cleanup(out, COMPRESS)
    assert [i.path for i in result.compressed] == ["a.ck3"]
    assert _files(out) == {archive.path, "last.ck3"}
    assert (out / archive.path).stat().st_mtime_ns == before


def test_an_unknown_file_in_the_way_is_never_replaced(out):
    entry = _add(out, "a.ck3", 1)
    (out / archive_path(entry)).write_bytes(b"someone else's file")
    with pytest.raises(ArchiveError, match="already exists"):
        compress_save(out, entry)
    assert (out / archive_path(entry)).read_bytes() == b"someone else's file"
    assert (out / "a.ck3").read_bytes() == _content()


def test_an_archive_with_another_content_is_not_trusted(out):
    entry = _add(out, "a.ck3", 1)
    archive = compress_save(out, entry)
    other = _add(out, "a.ck3", 1, _content(number=5))
    with pytest.raises(ArchiveError, match="another content"):
        compress_save(out, other)
    assert _files(out) == {"a.ck3", archive.path}


def test_a_damaged_archive_never_replaces_the_save(out, monkeypatch):
    entry = _add(out, "a.ck3", 1)
    real = save_archive._write_archive

    def _damage(source, entry, stream, should_stop):
        written = real(source, entry, stream, should_stop)
        stream.seek(200)
        stream.write(b"\0" * 50)
        return written

    monkeypatch.setattr(save_archive, "_write_archive", _damage)
    with pytest.raises(ArchiveError):
        compress_save(out, entry)
    assert _files(out) == {"a.ck3"}
    assert (out / "a.ck3").read_bytes() == _content()


def test_a_full_disk_leaves_the_save(out, monkeypatch):
    entry = _add(out, "a.ck3", 1)
    _add(out, "last.ck3", 2)

    def _full(source, entry, stream, should_stop):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(save_archive, "_write_archive", _full)
    result = run_cleanup(out, COMPRESS)
    assert "No space left" in result.kept[0].reason
    assert _files(out) == {"a.ck3", "last.ck3"}
    assert (out / entry.path).read_bytes() == _content()


def test_a_save_replaced_while_compressing_is_kept(out, monkeypatch):
    entry = _add(out, "a.ck3", 1)
    real = save_archive._create

    def _replace_after(root, entry, target, should_stop):
        archive = real(root, entry, target, should_stop)
        (root / "a.ck3").write_bytes(b"written by a new run")
        return archive

    monkeypatch.setattr(save_archive, "_create", _replace_after)
    with pytest.raises(ArchiveError, match="changed"):
        compress_save(out, entry)
    assert (out / "a.ck3").read_bytes() == b"written by a new run"
    assert _files(out) == {"a.ck3"}


def test_a_session_starting_stops_the_compression(out, monkeypatch):
    _add(out, "a.ck3", 1)
    _add(out, "b.ck3", 2)
    _add(out, "last.ck3", 3)
    real = save_archive._write_archive

    def _launch(source, entry, stream, should_stop):
        (out / "_guardian_backup").mkdir()
        (out / "_guardian_backup" / "snapshot.json").write_text("{}", encoding="utf-8")
        return real(source, entry, stream, should_stop)

    monkeypatch.setattr(save_archive, "_write_archive", _launch)
    result = run_cleanup(out, COMPRESS)
    assert result.blocked is not None
    assert result.compressed == []
    assert _files(out) == {"a.ck3", "b.ck3", "last.ck3"}


# --- unpacking ------------------------------------------------------------------------------
def test_unpack_never_replaces_a_file(out):
    archive = compress_save(out, _add(out, "a.ck3", 1))
    (out / "mine.ck3").write_bytes(b"mine")
    with pytest.raises(FileExistsError):
        unpack_save(out / archive.path, out / "mine.ck3")
    assert (out / "mine.ck3").read_bytes() == b"mine"


def test_unpack_a_damaged_archive_leaves_nothing(out):
    archive = compress_save(out, _add(out, "a.ck3", 1))
    data = (out / archive.path).read_bytes()
    (out / archive.path).write_bytes(data[: len(data) // 2])
    with pytest.raises(ArchiveError, match="damaged"):
        unpack_save(out / archive.path)
    assert _files(out) == {archive.path}
    with pytest.raises(ValueError, match="not a .ck3.gz"):
        unpack_save(out / "a.ck3")


def test_an_unpacked_save_belongs_to_the_user(out):
    archive = compress_save(out, _add(out, "a.ck3", 1))
    unpack_save(out / archive.path, out / "a.ck3")
    _add(out, "last.ck3", 2)
    policy = CleanupPolicy(max_runs=1, max_size=1, compress=True)
    result = run_cleanup(out, policy)
    assert [i.path for i in result.deleted] == [archive.path]
    assert _files(out) == {"a.ck3", "last.ck3"}
    assert cleanup.plan_cleanup(out, policy).kept[0].path == "a.ck3"
