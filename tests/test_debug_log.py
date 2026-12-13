"""Offline unit tests for DebugLog incremental reading and skip_existing."""

from __future__ import annotations

from puppetking.debug_log import DebugLog


def test_read_without_skip_existing_reads_from_beginning(tmp_path):
    log_path = tmp_path / "debug.log"
    log_path.write_text("line 1\nline 2\n", encoding="utf-8")

    reader = DebugLog(log_path)
    assert reader.read() == ["line 1", "line 2"]
    assert reader.lines == ["line 1", "line 2"]

    with log_path.open("a", encoding="utf-8") as f:
        f.write("line 3\n")
    assert reader.read() == ["line 3"]
    assert reader.lines == ["line 1", "line 2", "line 3"]


def test_skip_existing_on_existing_file_reads_only_appended_lines(tmp_path):
    log_path = tmp_path / "error.log"
    log_path.write_text("old 1\nold 2\n", encoding="utf-8")

    reader = DebugLog(log_path)
    reader.skip_existing()
    assert reader.read() == []
    assert reader.lines == []

    with log_path.open("a", encoding="utf-8") as f:
        f.write("new 1\nnew 2\n")
    assert reader.read() == ["new 1", "new 2"]
    assert reader.lines == ["new 1", "new 2"]


def test_skip_existing_on_missing_file_reads_all_once_created(tmp_path):
    log_path = tmp_path / "error.log"
    reader = DebugLog(log_path)
    reader.skip_existing()
    assert reader.read() == []

    log_path.write_text("first\nsecond\n", encoding="utf-8")
    assert reader.read() == ["first", "second"]
    assert reader.lines == ["first", "second"]


def test_skip_existing_recreated_shorter_file_reads_all_new_content(tmp_path):
    log_path = tmp_path / "error.log"
    log_path.write_text("previous session line 1\nprevious session line 2\n", encoding="utf-8")

    reader = DebugLog(log_path)
    reader.skip_existing()

    log_path.write_text("fresh\n", encoding="utf-8")
    assert reader.read() == ["fresh"]
    assert reader.lines == ["fresh"]


def test_skip_existing_recreated_longer_file_with_different_head_reads_all_new_content(tmp_path):
    log_path = tmp_path / "error.log"
    log_path.write_text("old session start\n", encoding="utf-8")

    reader = DebugLog(log_path)
    reader.skip_existing()

    log_path.write_text("new session start\nsecond new line\nthird new line\n", encoding="utf-8")
    assert reader.read() == ["new session start", "second new line", "third new line"]
    assert reader.lines == ["new session start", "second new line", "third new line"]


def test_skip_existing_appended_file_with_same_head_reads_only_new_lines(tmp_path):
    log_path = tmp_path / "error.log"
    header = "A" * 80 + "\n"
    log_path.write_text(header + "old tail\n", encoding="utf-8")

    reader = DebugLog(log_path)
    reader.skip_existing()

    with log_path.open("a", encoding="utf-8") as f:
        f.write("appended 1\n")
    assert reader.read() == ["appended 1"]

    with log_path.open("a", encoding="utf-8") as f:
        f.write("appended 2\n")
    assert reader.read() == ["appended 2"]
    assert reader.lines == ["appended 1", "appended 2"]


def test_unterminated_line_waits_for_newline(tmp_path):
    log_path = tmp_path / "error.log"
    log_path.write_text("abc", encoding="utf-8")

    reader = DebugLog(log_path)
    assert reader.read() == []
    assert reader.lines == []

    with log_path.open("a", encoding="utf-8") as f:
        f.write("def\n")
    assert reader.read() == ["abcdef"]
    assert reader.lines == ["abcdef"]
