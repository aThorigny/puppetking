"""The lock that lets a single process restore a backup."""

from __future__ import annotations

import errno
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from puppetking import restore_lock
from puppetking.restore_lock import LockBusy, file_lock, read_holder

_HOLD = """
import sys, time
sys.path.insert(0, sys.argv[1])
from puppetking.restore_lock import file_lock
from pathlib import Path
with file_lock(Path(sys.argv[2]), {"pid": 77}, 0):
    print("held", flush=True)
    sys.stdin.read()
"""


@pytest.fixture
def other_process(tmp_path):
    """Another process that holds the lock until its input is closed."""
    lock = tmp_path / "backup.lock"
    src = Path(restore_lock.__file__).resolve().parents[1]
    process = subprocess.Popen(  # noqa: S603  fixed argument list, no shell
        [sys.executable, "-c", _HOLD, str(src), str(lock)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    )
    assert process.stdout.readline().strip() == b"held"
    yield lock, process
    process.kill()
    process.communicate()


def test_the_lock_file_names_its_holder_and_goes_away(tmp_path):
    lock = tmp_path / "backup.lock"
    with file_lock(lock, {"pid": 12, "start": 3.5}, 0):
        assert read_holder(lock) == {"pid": 12, "start": 3.5}
    assert not lock.exists()


def test_only_one_process_has_the_lock(other_process):
    lock, process = other_process
    with pytest.raises(LockBusy) as busy, file_lock(lock, {}, 0):
        pass
    assert busy.value.holder == {"pid": 77}
    process.stdin.close()
    with file_lock(lock, {}, 20):
        pass


def test_a_killed_process_does_not_keep_the_lock(other_process):
    lock, process = other_process
    process.kill()
    process.wait(10)
    assert lock.exists()
    with file_lock(lock, {"pid": 1}, 20):
        assert read_holder(lock) == {"pid": 1}
    assert not lock.exists()


def test_the_wait_is_limited(tmp_path):
    lock = tmp_path / "backup.lock"
    with file_lock(lock, {}, 0):
        started = time.monotonic()
        with pytest.raises(LockBusy), file_lock(lock, {}, 0.3):
            pass
        assert 0.3 <= time.monotonic() - started < 5


def test_the_lock_is_released_after_an_error(tmp_path):
    lock = tmp_path / "backup.lock"
    with pytest.raises(RuntimeError), file_lock(lock, {}, 0):
        raise RuntimeError("no")
    with file_lock(lock, {}, 0):
        pass


def test_the_lock_works_when_its_holder_cannot_be_written(tmp_path, monkeypatch):
    def disk_full(*_args):
        raise OSError(errno.ENOSPC, "no space left")

    lock = tmp_path / "backup.lock"
    monkeypatch.setattr(restore_lock.os, "write", disk_full)
    with file_lock(lock, {"pid": 1}, 0):
        with pytest.raises(LockBusy) as busy, file_lock(lock, {}, 0):
            pass
    assert busy.value.holder == {}


@pytest.mark.skipif(os.name == "nt", reason="Windows cannot delete an open file")
def test_a_deleted_lock_file_is_not_a_lock(tmp_path, monkeypatch):
    """Opened just before its last holder deleted it: locking it would exclude no one."""
    lock = tmp_path / "backup.lock"
    really_open, opened = restore_lock._open, []

    def open_then_deleted(path):
        fd = really_open(path)
        opened.append(fd)
        if len(opened) == 1:
            path.unlink()
        return fd

    monkeypatch.setattr(restore_lock, "_open", open_then_deleted)
    with file_lock(lock, {"pid": 5}, 5):
        assert len(opened) == 2
        assert read_holder(lock) == {"pid": 5}


def test_a_lock_file_that_is_a_link_is_refused(tmp_path):
    lock, target = tmp_path / "backup.lock", tmp_path / "other.txt"
    target.write_text("keep me", encoding="utf-8")
    try:
        lock.symlink_to(target)
    except OSError:
        pytest.skip("symbolic links are not allowed here")
    with pytest.raises(OSError, match="not a regular file"), file_lock(lock, {}, 0):
        pass
    assert target.read_text(encoding="utf-8") == "keep me"


def test_a_folder_that_does_not_exist_is_an_error(tmp_path):
    with pytest.raises(FileNotFoundError), file_lock(tmp_path / "none" / "x.lock", {}, 0):
        pass


@pytest.mark.parametrize("text", ["", "{", "[1]"])
def test_an_unreadable_holder_is_unknown(tmp_path, text):
    lock = tmp_path / "backup.lock"
    lock.write_text(text, encoding="utf-8")
    assert read_holder(lock) == {}


def test_many_processes_never_hold_it_together(tmp_path):
    """Each one writes that it is in, checks that it is alone, then leaves."""
    code = (
        "import sys, time\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "from pathlib import Path\n"
        "from puppetking import restore_lock as r\n"
        "r.POLL_SECONDS = 0.001\n"
        "folder = Path(sys.argv[2])\n"
        "for _ in range(40):\n"
        "    with r.file_lock(folder / 'backup.lock', {}, 60):\n"
        "        (folder / 'inside').open('x').close()\n"
        "        time.sleep(0.001)\n"
        "        (folder / 'inside').unlink()\n"
    )
    src = Path(restore_lock.__file__).resolve().parents[1]
    processes = [
        subprocess.Popen(  # noqa: S603  fixed argument list, no shell
            [sys.executable, "-c", code, str(src), str(tmp_path)], stderr=subprocess.PIPE
        )
        for _ in range(4)
    ]
    assert [(p.communicate()[1], p.returncode) for p in processes] == [(b"", 0)] * 4
