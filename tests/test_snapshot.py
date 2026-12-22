"""Offline tests for reference text files (check_snapshot)."""

from __future__ import annotations

import math
from pathlib import Path

import pytest
from save_files import fixture_bytes, write_save

from puppetking.paradox_text import parse
from puppetking.save import Save
from puppetking.save_values import read_values
from puppetking.snapshot import HEADER, SnapshotError, SnapshotFormatError, check_snapshot


@pytest.fixture
def ref(tmp_path: Path) -> Path:
    return tmp_path / "snapshots" / "ref.txt"


def test_missing_reference_fails_and_is_not_written(ref: Path):
    with pytest.raises(SnapshotError) as caught:
        check_snapshot({"gold": 215.5}, ref)
    assert str(caught.value) == (
        f"no reference ref.txt yet; 1 value(s) read:\n  gold: 215.5\nreference: {ref}"
    )
    assert not ref.parent.exists()


def test_update_writes_a_readable_file_that_then_matches(ref: Path):
    values = {
        "gold": 215.5,
        "alive": True,
        "house": None,
        "name": "Édith \"x\"\nend",
        "traits": ("brave", "charming"),
        "tags": {"b", "a"},
        "skills": {"diplomacy": 8, "martial": 11},
        "nothing": [],
    }
    assert check_snapshot(values, ref, update=True) == "created"
    assert ref.read_bytes().decode("utf-8") == (
        f"{HEADER}\n"
        "gold = 215.5\n"
        "alive = true\n"
        "house = null\n"
        'name = "Édith \\"x\\"\\nend"\n'
        'traits = ["brave", "charming"]\n'
        'tags = ["a", "b"]\n'
        "skills > diplomacy = 8\n"
        "skills > martial = 11\n"
        "nothing = []\n"
    )
    assert check_snapshot(values, ref) == "matched"
    assert check_snapshot(dict(reversed(values.items())), ref) == "matched"


def test_differences_are_listed_and_the_reference_is_kept(ref: Path, tmp_path: Path):
    check_snapshot(
        {"gold": 1, "traits": ["a", "b"], "order": [1, 2], "gone": "x", "flag": 1},
        ref,
        update=True,
    )
    before = ref.read_bytes()
    received = tmp_path / "out" / "ref.txt"
    new = {"gold": 2, "traits": ["b", "c"], "order": [2, 1], "extra": 5, "flag": True}
    with pytest.raises(SnapshotError) as caught:
        check_snapshot(new, ref, received=received)
    assert str(caught.value).splitlines() == [
        "6 difference(s) with the reference ref.txt:",
        "  gold: expected 1, got 2",
        '  traits: missing ["a"], new ["c"]',
        "  order: same items in another order, got [2, 1]",
        "  extra: not in the reference, got 5",
        "  flag: expected 1, got true",
        '  gone: expected "x", got no value',
        f"reference: {ref}",
        f"values read: {received} (copy it over the reference to accept them)",
    ]
    assert ref.read_bytes() == before
    ref.write_bytes(received.read_bytes())
    assert check_snapshot(new, ref, received=received) == "matched"
    assert not received.exists()


def test_long_failures_are_cut(ref: Path):
    with pytest.raises(SnapshotError) as caught:
        check_snapshot({f"v{i}": "x" * 500 for i in range(40)}, ref)
    lines = str(caught.value).splitlines()
    assert lines[-2] == "  … and 28 more"
    assert len(lines) == 15
    assert max(map(len, lines[:-1])) < 140


def test_tolerance_for_all_or_per_name(ref: Path):
    check_snapshot({"gold": 100, "me": {"stress": 10.0, "xs": [1.0]}}, ref, update=True)
    close = {"gold": 101.0, "me": {"stress": 10.5, "xs": [1.5]}}
    assert check_snapshot(close, ref, tolerance=1) == "matched"
    with pytest.raises(SnapshotError, match=r"^1 difference.*\n  gold"):
        check_snapshot(close, ref, tolerance={"me": 0.5})


@pytest.mark.parametrize(
    "tolerance", [-1, math.nan, math.inf, True, "1", {"gold": -1}, {"silver": 1}]
)
def test_bad_tolerance_is_refused(ref: Path, tolerance):
    with pytest.raises(ValueError, match="tolerance"):
        check_snapshot({"gold": 1}, ref, tolerance=tolerance)


def test_update_changes_only_the_lines_that_differ(ref: Path):
    check_snapshot({"gold": 100.0, "piety": 5, "old": 1}, ref, update=True)
    values = {"gold": 100.4, "piety": 9}
    assert check_snapshot(values, ref, update=True, tolerance=1) == "updated"
    assert ref.read_text(encoding="utf-8") == f"{HEADER}\ngold = 100.0\npiety = 9\n"


def test_update_leaves_a_matching_file_untouched(ref: Path):
    ref.parent.mkdir()
    text = f"\ufeff{HEADER}\r\n# my note\r\n\r\ngold   =  1.0\r\n"
    ref.write_bytes(text.encode("utf-8"))
    assert check_snapshot({"gold": 1}, ref, update=True) == "matched"
    assert ref.read_bytes() == text.encode("utf-8")


def test_never_replaces_a_file_that_is_not_a_snapshot(tmp_path: Path):
    other = tmp_path / "campaign.ck3"
    other.write_bytes(b"SAV0100")
    with pytest.raises(SnapshotFormatError, match="not a snapshot"):
        check_snapshot({"gold": 1}, other, update=True)
    with pytest.raises(SnapshotFormatError, match="not replaced"):
        check_snapshot({"gold": 1}, tmp_path / "none.txt", received=other)
    assert other.read_bytes() == b"SAV0100"


@pytest.mark.parametrize(
    ("line", "message"),
    [
        ("<<<<<<< HEAD", "line 3: expected 'name = value'"),
        ("gold = ", "line 3"),
        ("gold = 1 2", "line 3"),
        ("= 1", "line 3"),
        ('"gold = 1', "line 3"),
        ('gold = {"a": 1}', "a value is"),
        ("a = 2", "'a' appears twice"),
        ("x = " + "[" * 100_000, "line 3"),
    ],
)
def test_broken_reference_says_where_and_can_be_updated(ref: Path, line: str, message: str):
    ref.parent.mkdir()
    ref.write_text(f"{HEADER}\na = 1\n{line}\n", encoding="utf-8")
    with pytest.raises(SnapshotFormatError, match=message):
        check_snapshot({"a": 1}, ref)
    assert check_snapshot({"a": 1}, ref, update=True) == "updated"
    assert check_snapshot({"a": 1}, ref) == "matched"


def test_reference_that_is_not_utf8(ref: Path):
    ref.parent.mkdir()
    ref.write_bytes(HEADER.encode() + b"\na = \"\xe9\"\n")
    with pytest.raises(SnapshotFormatError, match="UTF-8"):
        check_snapshot({"a": 1}, ref)


def test_unusual_names_and_numbers_survive_the_file(ref: Path):
    values = {
        "a = b": 1,
        "# x": 2,
        '"q"': 3,
        "line\nbreak": 4,
        " edge ": 5,
        "c_île > é": 6,
        "nan": math.nan,
        "inf": -math.inf,
        "big": 10**30,
        "odd": "\ud800\u2028\x85",
        "nested": [[1, 2], {"k": "v"}],
    }
    check_snapshot(values, ref, update=True)
    assert check_snapshot(values, ref) == "matched"


def test_save_blocks_repeated_keys_colours_and_operators(ref: Path):
    block = parse(b"a=1 a=2 c=rgb { 1 2 3 } d>=4 e={} f={ x=1 7 8 }")
    check_snapshot({"b": block}, ref, update=True)
    assert ref.read_text(encoding="utf-8").splitlines()[1:] == [
        "b > a[0] = 1",
        "b > a[1] = 2",
        "b > c > rgb = [1, 2, 3]",
        '"b > d > >=" = 4',
        "b > e = {}",
        "b > f > x = 1",
        "b > f > (no key) = [7, 8]",
    ]
    assert check_snapshot({"b": block}, ref) == "matched"


def test_empty_block_equals_empty_list(ref: Path):
    check_snapshot({"traits": {}}, ref, update=True)
    assert check_snapshot({"traits": []}, ref) == "matched"
    with pytest.raises(SnapshotError, match=r"expected \{\}, got 0"):
        check_snapshot({"traits": 0}, ref)


@pytest.mark.parametrize(
    ("values", "error"),
    [
        ({}, ValueError),
        ([1], TypeError),
        ({"": 1}, ValueError),
        ({3: 1}, ValueError),
        ({"x": object()}, TypeError),
        ({"x": {1, "a"}}, TypeError),
        ({"a > b": 1, "a": {"b": 2}}, ValueError),
    ],
)
def test_invalid_values_are_refused(ref: Path, values, error):
    with pytest.raises(error):
        check_snapshot(values, ref, update=True)
    assert not ref.exists()


def test_values_of_a_save(tmp_path: Path, ref: Path):
    state = fixture_bytes("characters_1066_gamestate.txt")
    before = write_save(tmp_path / "a.ck3", state)
    after = write_save(tmp_path / "b.ck3", state.replace(b"value=215.5", b"value=315.5"))
    wanted = {"me": ("character", "player")}
    with Save.open(before) as save:
        check_snapshot({"me": save.character(50001)}, ref, update=True)
    assert check_snapshot(read_values(before, wanted), ref) == "matched"
    with pytest.raises(SnapshotError, match=r"\n  me > gold: expected 215\.5, got 315\.5\n"):
        check_snapshot(read_values(after, wanted), ref)
