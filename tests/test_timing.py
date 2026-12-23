"""Offline unit tests for StepRecord, Journal, and timing helpers."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from puppetking import timing
from puppetking.timing import SCHEMA_VERSION, Journal, StepRecord, default_path, mods_hash

_FIXED_AT = datetime(2026, 12, 17, 10, 0, tzinfo=timezone(timedelta(hours=1))).isoformat(
    timespec="seconds"
)


def _sample_record(**overrides) -> StepRecord:
    defaults = {
        "id": 1,
        "parent": None,
        "at": _FIXED_AT,
        "kind": "run",
        "label": "observe",
        "seconds": 1.25,
        "ok": True,
        "pk": "0.2.0",
    }
    defaults.update(overrides)
    return StepRecord(**defaults)


def test_to_dict_advance_key_order_rounding_and_fields():
    record = StepRecord(
        id=4,
        parent=1,
        at=_FIXED_AT,
        kind="advance",
        label="advance 30",
        seconds=12.34567,
        ok=True,
        pk="0.2.0",
        mods="abcdef012345",
        series="bench",
        run="r1",
        scenario="s1",
        game="1.21.1.1",
        days=30,
        seconds_per_day=0.4115223,
    )
    data = record.to_dict()
    assert list(data.keys()) == [
        "v",
        "id",
        "parent",
        "at",
        "series",
        "run",
        "scenario",
        "kind",
        "label",
        "seconds",
        "ok",
        "game",
        "pk",
        "mods",
        "days",
        "seconds_per_day",
    ]
    assert data["v"] == SCHEMA_VERSION
    assert data["id"] == 4
    assert data["parent"] == 1
    assert data["at"] == _FIXED_AT
    assert data["series"] == "bench"
    assert data["run"] == "r1"
    assert data["scenario"] == "s1"
    assert data["kind"] == "advance"
    assert data["label"] == "advance 30"
    assert data["seconds"] == 12.346
    assert data["ok"] is True
    assert data["game"] == "1.21.1.1"
    assert data["pk"] == "0.2.0"
    assert data["mods"] == "abcdef012345"
    assert data["days"] == 30
    assert data["seconds_per_day"] == 0.4115
    assert "save" not in data
    assert "size_bytes" not in data


def test_to_dict_run_omits_type_specific_fields():
    record = _sample_record(kind="run", label="tick_day 1", seconds=0.5)
    data = record.to_dict()
    assert list(data.keys()) == [
        "v",
        "id",
        "parent",
        "at",
        "series",
        "run",
        "scenario",
        "kind",
        "label",
        "seconds",
        "ok",
        "game",
        "pk",
        "mods",
    ]
    assert data["v"] == 1
    assert data["series"] is None
    assert data["run"] is None
    assert data["scenario"] is None
    assert data["game"] is None
    for absent in ("days", "seconds_per_day", "save", "size_bytes"):
        assert absent not in data


def test_from_dict_round_trip_and_unknown_keys():
    records = [
        _sample_record(),
        _sample_record(
            id=2,
            parent=1,
            kind="advance",
            label="advance 10",
            seconds=4.125,
            days=10,
            seconds_per_day=0.4125,
        ),
        _sample_record(
            id=3,
            kind="save",
            label="save ckpt",
            seconds=2.5,
            save="ckpt",
            size_bytes=65536,
        ),
    ]
    for record in records:
        raw = record.to_dict()
        assert StepRecord.from_dict(raw) == record
        with_extra = {**raw, "future_field": "ignored", "another": 42}
        assert StepRecord.from_dict(with_extra) == record

    minimal = {
        "id": 7,
        "at": _FIXED_AT,
        "kind": "run",
        "label": "observe",
        "seconds": 0.25,
        "ok": True,
    }
    parsed = StepRecord.from_dict(minimal)
    assert parsed.id == 7
    assert parsed.parent is None
    assert parsed.mods is None
    assert parsed.days is None
    assert parsed.save is None
    assert parsed.v == SCHEMA_VERSION


@pytest.mark.parametrize("missing_key", ["id", "at", "kind", "label", "seconds", "ok"])
def test_from_dict_missing_required_key_raises(missing_key):
    data = _sample_record().to_dict()
    del data[missing_key]
    with pytest.raises(ValueError, match=missing_key):
        StepRecord.from_dict(data)


def test_from_dict_rejects_non_mapping():
    with pytest.raises(TypeError):
        StepRecord.from_dict([1, 2, 3])  # type: ignore[arg-type]


def test_mods_hash_empty_order_independent_and_normalized():
    assert mods_hash(()) is None
    assert mods_hash([]) is None

    h1 = mods_hash(("mod/b.mod", "mod/a.mod"))
    h2 = mods_hash(("mod/a.mod", "mod/b.mod"))
    h3 = mods_hash(("  mod\\b.mod ", "mod\\a.mod"))
    assert h1 is not None
    assert h1 == h2 == h3
    assert len(h1) == 12
    assert all(ch in "0123456789abcdef" for ch in h1)


def test_default_path_uses_localappdata_or_home_fallback(tmp_path, monkeypatch):
    local_dir = tmp_path / "LocalAppData"
    monkeypatch.setenv("LOCALAPPDATA", str(local_dir))
    assert default_path() == local_dir / "puppetking" / "timings.jsonl"

    fake_home = tmp_path / "home_dir"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    assert default_path() == fake_home / "AppData" / "Local" / "puppetking" / "timings.jsonl"

    monkeypatch.setenv("LOCALAPPDATA", "")
    assert default_path() == fake_home / "AppData" / "Local" / "puppetking" / "timings.jsonl"


def test_journal_append_and_read_round_trip(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    journal = Journal()
    assert journal.path == tmp_path / "local" / "puppetking" / "timings.jsonl"
    assert journal.read() == []

    r1 = _sample_record(id=1, kind="run", label="observe", seconds=1.5)
    r2 = _sample_record(
        id=2,
        kind="save",
        label="save état",
        seconds=2.25,
        save="ckpt",
        size_bytes=1024,
    )
    journal.append(r1)
    journal.append(r2)

    assert journal.path.is_file()
    raw_bytes = journal.path.read_bytes()
    assert b"\r\n" not in raw_bytes
    lines = raw_bytes.decode("utf-8").splitlines()
    assert len(lines) == 2
    assert json.loads(lines[0]) == r1.to_dict()
    assert json.loads(lines[1]) == r2.to_dict()
    assert journal.read() == [r1, r2]


def test_journal_ignores_truncated_last_line_and_rejects_middle_corruption(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    path = tmp_path / "nested" / "timings.jsonl"
    journal = Journal(path)

    r1 = _sample_record(id=1, label="first")
    r2 = _sample_record(id=2, label="second")
    journal.append(r1)
    journal.append(r2)

    with path.open("a", encoding="utf-8", newline="\n") as f:
        f.write('{"v":1,"id":3,"at')
    assert journal.read() == [r1, r2]

    trailing_non_record = tmp_path / "nested" / "trailing_non_record.jsonl"
    journal_trailing = Journal(trailing_non_record)
    journal_trailing.append(r1)
    with trailing_non_record.open("a", encoding="utf-8", newline="\n") as f:
        f.write('{"foo": 1}\n')
    assert journal_trailing.read() == [r1]

    corrupted = tmp_path / "nested" / "corrupted.jsonl"
    journal_bad = Journal(corrupted)
    journal_bad.append(r1)
    with corrupted.open("a", encoding="utf-8", newline="\n") as f:
        f.write('{"foo": 1}\n')
    journal_bad.append(r2)

    with pytest.raises(ValueError, match=r"^invalid journal line 2$") as exc_info:
        journal_bad.read()
    assert str(corrupted) not in str(exc_info.value)


def test_journal_append_after_truncated_line_keeps_it_isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    path = tmp_path / "timings.jsonl"
    journal = Journal(path)

    r1 = _sample_record(id=1, label="first")
    r3 = _sample_record(id=3, label="third")
    journal.append(r1)
    with path.open("a", encoding="utf-8", newline="\n") as f:
        f.write('{"v":1,"id":2,"at')
    journal.append(r3)

    assert journal.read() == [r1, r3]
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 3
    assert json.loads(lines[0]) == r1.to_dict()
    assert lines[1] == '{"v":1,"id":2,"at'
    assert json.loads(lines[2]) == r3.to_dict()


def test_journal_append_to_empty_file_adds_no_leading_blank_line(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    path = tmp_path / "empty.jsonl"
    path.write_bytes(b"")
    journal = Journal(path)

    r1 = _sample_record(id=1, label="only")
    journal.append(r1)

    raw = path.read_bytes()
    assert not raw.startswith(b"\n")
    lines = raw.decode("utf-8").splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0]) == r1.to_dict()
    assert journal.read() == [r1]


def test_clean_label_sanitizes_home_output_and_newlines(tmp_path, monkeypatch):
    fake_home = tmp_path / "someone_home"
    output_dir = tmp_path / "session_out"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))

    cmd_home = f"run {fake_home}\\Documents\\x.txt"
    cleaned_home = timing.clean_label(cmd_home, output_dir)
    assert str(fake_home) not in cleaned_home
    assert "someone_home" not in cleaned_home
    assert "x.txt" in cleaned_home

    cmd_out = f"run {output_dir / 'scripts' / 'a.txt'}\nline2\r\nline3"
    cleaned_out = timing.clean_label(cmd_out, output_dir)
    assert str(output_dir) not in cleaned_out
    assert "session_out" not in cleaned_out
    assert "\n" not in cleaned_out
    assert "\r" not in cleaned_out
    assert "scripts" in cleaned_out
    assert "line2 line3" in cleaned_out


def test_outcome_and_series_kinds_round_trip():
    assert "scenario" in StepRecord.KINDS
    assert "series" in StepRecord.KINDS
    assert timing.OUTCOMES == ("passed", "failed", "interrupted")
    assert "OUTCOMES" in timing.__all__

    without_outcome = _sample_record()
    assert "outcome" not in without_outcome.to_dict()

    record = _sample_record(
        id=0,
        kind="scenario",
        label="c1-1066",
        series="bench-c1",
        run="20261217-100005",
        scenario="c1-1066",
        ok=False,
        outcome="failed",
    )
    data = record.to_dict()
    assert list(data.keys())[-1] == "outcome"
    assert data["outcome"] == "failed"
    assert StepRecord.from_dict(data) == record


def test_journal_keeps_a_label_with_a_unicode_line_separator(tmp_path):
    journal = Journal(tmp_path / "timings.jsonl")
    record = _sample_record(label="first\u2028second\x85third")
    journal.append(record)
    assert journal.read() == [record]
