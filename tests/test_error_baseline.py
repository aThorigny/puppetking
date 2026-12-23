"""Offline unit tests for error baselines."""

from __future__ import annotations

import json
import os

import pytest

from puppetking.error_baseline import (
    Baseline,
    BaselineError,
    compare,
    read_baseline,
    write_baseline,
)
from puppetking.error_groups import group_errors


def _groups(*lines: str):
    return group_errors([f"[10:00:01][E][x.cpp:1]: {line}" for line in lines])


def test_round_trip(tmp_path):
    path = tmp_path / "sub" / "base.json"
    write_baseline(
        path,
        _groups("é one", "é one", "two"),
        created="2026-12-22T14:00:00+01:00",
        game_version="1.21.1.1",
        mods=("mod/a.mod",),
    )
    assert read_baseline(path) == Baseline(
        counts={"[E][x.cpp:#]: é one": 2, "[E][x.cpp:#]: two": 1},
        created="2026-12-22T14:00:00+01:00",
        game_version="1.21.1.1",
        mods=("mod/a.mod",),
    )
    assert [p.name for p in path.parent.iterdir()] == ["base.json"]


def test_compare_sorts_new_more_known_and_gone():
    before = _groups("same", "often", "gone", "less", "less")
    baseline = Baseline({g.signature: g.count for g in before}, created="")
    result = compare(_groups("same", "often", "often", "less", "new"), baseline)

    assert [g.example.split(": ")[1] for g in result.new] == ["new"]
    assert [(g.count, was) for g, was in result.more] == [(2, 1)]
    assert [g.example.split(": ")[1] for g in result.known] == ["same", "less"]
    assert result.gone == ["[E][x.cpp:#]: gone"]


def test_existing_file_is_kept_unless_asked(tmp_path):
    path = tmp_path / "base.json"
    path.write_text("mine", encoding="utf-8")
    with pytest.raises(BaselineError, match="already exists"):
        write_baseline(path, [], created="")
    assert path.read_text(encoding="utf-8") == "mine"
    write_baseline(path, [], created="", overwrite=True)
    assert read_baseline(path).counts == {}


def test_failed_write_keeps_the_earlier_file(tmp_path, monkeypatch):
    path = tmp_path / "base.json"
    path.write_text("mine", encoding="utf-8")

    def _fail(*args):
        raise PermissionError("in use")

    monkeypatch.setattr(os, "replace", _fail)
    with pytest.raises(BaselineError, match="cannot write"):
        write_baseline(path, [], created="", overwrite=True)
    assert path.read_text(encoding="utf-8") == "mine"
    assert [p.name for p in tmp_path.iterdir()] == ["base.json"]


@pytest.mark.parametrize(
    "content",
    [
        "not json",
        "[]",
        json.dumps({"format": 1}),
        json.dumps({"format": 2, "errors": []}),
        json.dumps({"format": 1, "errors": [{"count": 1}]}),
        json.dumps({"format": 1, "errors": ["x"]}),
        pytest.param("[" * 100_000, id="nested"),
    ],
)
def test_invalid_baseline_is_refused(tmp_path, content):
    path = tmp_path / "base.json"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(BaselineError):
        read_baseline(path)


def test_missing_baseline_is_refused(tmp_path):
    with pytest.raises(BaselineError, match="cannot read"):
        read_baseline(tmp_path / "none.json")
