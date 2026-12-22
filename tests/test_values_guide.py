"""The commands and outputs shown in docs/values.md, checked on invented saves."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from save_files import fixture_bytes, write_save

import puppetking
from puppetking import SnapshotError, check_snapshot, read_values, track_saves

GUIDE = Path(__file__).resolve().parents[1] / "docs" / "values.md"


def test_guide_values_and_snapshot_texts(tmp_path: Path):
    guide = GUIDE.read_text(encoding="utf-8")
    state = fixture_bytes("characters_1066_gamestate.txt")
    before = write_save(tmp_path / "a.ck3", state)
    changed = state.replace(b"value=215.5", b"value=315.5").replace(b"{ 0 2 4 }", b"{ 0 2 5 }")
    after = write_save(tmp_path / "b.ck3", changed)
    wanted = {name: ("character", 50001, name) for name in ("gold", "stress", "traits")}

    reference = tmp_path / "test_my_event.txt"
    check_snapshot(read_values(before, wanted), reference, update=True)
    assert reference.read_text(encoding="utf-8") in guide

    with pytest.raises(SnapshotError) as caught:
        check_snapshot(read_values(after, wanted), reference)
    assert str(caught.value).partition("\nreference:")[0] in guide


def test_guide_reads_the_example_values(tmp_path: Path):
    path = write_save(tmp_path / "a.ck3", fixture_bytes("characters_1066_gamestate.txt"))
    block = re.search(
        r'read_values\("results/after_effect\.ck3", (\{.*?\n\})\)', GUIDE.read_text("utf-8"), re.S
    )
    assert block is not None
    wanted = eval(block[1])  # noqa: S307  text of this repository
    assert list(read_values(path, wanted).values()) == [215.5, 8, 50001, 3]
    assert track_saves([path], {"gold": wanted["gold"]})["gold"] == [215.5]


@pytest.mark.parametrize(
    "name",
    ["SnapshotError", "SnapshotFormatError", "Track", "TrackError", "TrackPoint", "track_values"],
)
def test_public_names(name: str):
    assert name in puppetking.__all__
    assert getattr(puppetking, name).__name__ == name
