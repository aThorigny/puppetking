"""Offline unit tests for scoped save diffing (Save.diff, SaveDiff, Change)."""

from __future__ import annotations

import dataclasses
import io
import math
import os
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

import puppetking
from puppetking import Change, Save, SaveDiff, SaveFormatError, SavePathError
from puppetking import save as save_mod
from puppetking import save_index
from puppetking.paradox_text import Block, Op, Tagged
from puppetking.save_diff import _compare

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "saves"


def _load_fixture_lf(name: str) -> bytes:
    return (FIXTURES / name).read_bytes().replace(b"\r\n", b"\n")


def _make_header(
    meta_length: int,
    *,
    version: str = "01",
    kind: str = "00",
    seed: str = "5d8326f0",
    line_ending: bytes = b"\n",
) -> bytes:
    return f"SAV{version}{kind}{seed}{meta_length:08x}".encode("ascii") + line_ending


def _make_save(
    tmp_path: Path,
    state_text: str | bytes,
    *,
    meta_text: str | bytes | None = None,
    name: str = "pk_diff.ck3",
) -> Path:
    if meta_text is None:
        meta_bytes = _load_fixture_lf("plain_1066_meta.txt")
    elif isinstance(meta_text, str):
        meta_bytes = meta_text.encode("utf-8")
    else:
        meta_bytes = meta_text
    state_bytes = state_text.encode("utf-8") if isinstance(state_text, str) else state_text
    header = _make_header(len(meta_bytes))
    path = tmp_path / name
    path.write_bytes(header + meta_bytes + state_bytes)
    return path


def _build_zip(members: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for member_name, payload in members.items():
            zf.writestr(member_name, payload)
    return buf.getvalue()


def _diff_pair(tmp_path: Path) -> tuple[Path, Path]:
    before = _make_save(
        tmp_path,
        _load_fixture_lf("diff_before_gamestate.txt"),
        name="before.ck3",
    )
    after = _make_save(
        tmp_path,
        _load_fixture_lf("diff_after_gamestate.txt"),
        name="after.ck3",
    )
    return before, after


# ---------------------------------------------------------------------------
# Pure unit tests on _compare (no save files)
# ---------------------------------------------------------------------------


def test_compare_scalars_and_float_tolerance():
    out: list[Change] = []
    assert _compare(10, 10, ("x",), out) == 0
    assert _compare("a", "a", ("x",), out) == 0
    assert _compare(True, True, ("x",), out) == 0
    assert _compare(1.0, 1.0 + 5e-10, ("x",), out) == 0
    assert _compare(1, 1.0, ("x",), out) == 0
    assert _compare(1, 1.0 + 5e-10, ("x",), out) == 0
    assert _compare(0.1 + 0.2, 0.3, ("x",), out) == 0
    assert out == []

    # Outside 1e-9 tolerance, including large numbers where rel_tol would hide it.
    assert _compare(1.0, 1.0 + 5e-9, ("a",), out) == 1
    assert _compare(10000.0, 10000.0 + 5e-9, ("b",), out) == 1
    assert _compare(1, 1.0 + 5e-9, ("c",), out) == 1
    # bool is never equal to int or float.
    assert _compare(True, 1, ("d",), out) == 1
    assert _compare(False, 0.0, ("e",), out) == 1
    assert [c.path for c in out] == [("a",), ("b",), ("c",), ("d",), ("e",)]
    assert all(c.kind == "changed" for c in out)


def test_compare_blocks_nested_added_removed_repeated_and_extra():
    a = Block(
        [
            ("same", 1),
            ("changed", "old"),
            ("removed", 99),
            ("nested", Block([("k1", 10), ("k2", 20)])),
            ("rep", 1),
            ("rep", 2),
            ("rep_only_a", "x"),
            ("rep_only_a", "y"),
        ],
        extra=["alpha", "beta"],
    )
    b = Block(
        [
            ("same", 1),
            ("changed", "new"),
            ("added", 42),
            ("nested", Block([("k1", 10), ("k2", 25), ("k3", 30)])),
            ("rep", 1),
            ("rep", 3),
            ("rep", 4),
            ("rep_only_b", "p"),
            ("rep_only_b", "q"),
        ],
        extra=["beta", "gamma"],
    )
    out: list[Change] = []
    total = _compare(a, b, ("root",), out)
    assert total == len(out)
    assert set(out) == {
        Change(("root", "changed"), "changed", "old", "new"),
        Change(("root", "removed"), "removed", 99, None),
        Change(("root", "added"), "added", None, 42),
        Change(("root", "nested", "k2"), "changed", 20, 25),
        Change(("root", "nested", "k3"), "added", None, 30),
        Change(("root", "rep", 1), "changed", 2, 3),
        Change(("root", "rep", 2), "added", None, 4),
        Change(("root", "rep_only_a", 0), "removed", "x", None),
        Change(("root", "rep_only_a", 1), "removed", "y", None),
        Change(("root", "rep_only_b", 0), "added", None, "p"),
        Change(("root", "rep_only_b", 1), "added", None, "q"),
        Change(("root", "extra"), "added", None, "gamma"),
        Change(("root", "extra"), "removed", "alpha", None),
    }


def test_compare_lists_multisets_and_positional():
    # Plain-value lists ignore order and preserve multiplicity.
    out: list[Change] = []
    assert _compare(["a", "b", "a"], ["b", "a", "a"], ("tags",), out) == 0
    assert out == []

    total = _compare(["a", "a", "b"], ["a", "c", "c"], ("tags",), out)
    assert total == 4
    assert out == [
        Change(("tags",), "added", None, "c"),
        Change(("tags",), "added", None, "c"),
        Change(("tags",), "removed", "a", None),
        Change(("tags",), "removed", "b", None),
    ]

    # Plain-value lists distinguish bool from int and handle float tolerance + NaN.
    out2: list[Change] = []
    _compare([True, 1, 2.5, math.nan], [1.0, 1, 2.5 + 5e-10], ("mix",), out2)
    assert Change(("mix",), "removed", True, None) in out2
    assert Change(("mix",), "added", None, 1) in out2
    assert any(
        c.kind == "removed" and isinstance(c.before, float) and math.isnan(c.before)
        for c in out2
    )
    assert len(out2) == 3

    # Empty Block() compared against a plain list behaves as an empty list.
    out3: list[Change] = []
    _compare(Block(), ["brave"], ("traits",), out3)
    assert out3 == [Change(("traits",), "added", None, "brave")]

    out4: list[Change] = []
    _compare(["brave"], Block(), ("traits",), out4)
    assert out4 == [Change(("traits",), "removed", "brave", None)]

    # Lists of blocks are compared by position.
    out5: list[Change] = []
    _compare(
        [Block([("id", 1), ("v", 10)]), Block([("id", 2), ("v", 20)])],
        [Block([("id", 1), ("v", 15)])],
        ("items",),
        out5,
    )
    assert out5 == [
        Change(("items", 0, "v"), "changed", 10, 15),
        Change(("items", 1), "removed", Block([("id", 2), ("v", 20)]), None),
    ]


def test_compare_tagged_op_and_limit():
    out: list[Change] = []
    rgb_a = Tagged("rgb", [180, 32, 32])
    rgb_b = Tagged("rgb", [180.0, 32, 32])
    assert _compare(rgb_a, rgb_b, ("c",), out) == 0
    assert _compare(Op(">", 5), Op(">", 5.0), ("op",), out) == 0
    assert out == []

    # Order matters for Tagged lists (e.g. rgb color channels) and tags must match.
    _compare(Tagged("rgb", [180, 32, 32]), Tagged("rgb", [32, 180, 32]), ("c1",), out)
    _compare(Tagged("rgb", [1, 2, 3]), Tagged("hsv", [1, 2, 3]), ("c2",), out)
    _compare(Op(">", 5), Op(">=", 5), ("op1",), out)
    _compare(Op(">", 5), Op(">", 6), ("op2",), out)
    assert [c.path for c in out] == [("c1",), ("c2",), ("op1",), ("op2",)]

    # Passing limit caps out while returning the full change count.
    limited: list[Change] = []
    a = Block([(f"k{i}", i) for i in range(6)])
    b = Block([(f"k{i}", i + 10) for i in range(6)])
    total = _compare(a, b, ("s",), limited, limit=2)
    assert total == 6
    assert len(limited) == 2


# ---------------------------------------------------------------------------
# End-to-end Save.diff tests with hand-written fixture pairs
# ---------------------------------------------------------------------------


def test_character_diff_exact_documented_output(tmp_path: Path):
    before, after = _diff_pair(tmp_path)

    diff = Save.diff(before, after, scope=("character", 36884))

    assert isinstance(diff, SaveDiff)
    assert isinstance(diff, list)
    assert diff.truncated == 0
    assert diff == [
        Change(
            ("character", 36884, "alive_data", "gold", "value"),
            "changed",
            28.51557,
            128.51557,
        ),
        Change(("character", 36884, "traits"), "added", None, "brave"),
    ]
    assert str(diff) == (
        "character.36884.alive_data.gold.value: 28.51557 -> 128.51557\n"
        "character.36884.traits: added 'brave'"
    )

    # String character id produces the exact same normalized path and output.
    diff_str = Save.diff(str(before), str(after), scope=("character", "36884"))
    assert diff_str == diff
    assert str(diff_str) == str(diff)


def test_character_died_between_saves(tmp_path: Path):
    before, after = _diff_pair(tmp_path)

    diff = Save.diff(before, after, scope=("character", 50001))

    assert diff.truncated == 0
    assert [c.path for c in diff] == [
        ("character", 50001, "alive"),
        ("character", 50001, "alive_data"),
        ("character", 50001, "dead_data"),
    ]
    assert diff[0] == Change(("character", 50001, "alive"), "changed", True, False)
    assert diff[1].kind == "removed"
    assert diff[2].kind == "added"
    assert str(diff) == (
        "character.50001.alive: True -> False\n"
        "character.50001.alive_data: removed Block(2 pairs, keys=['gold', 'health'])\n"
        "character.50001.dead_data: added Block(2 pairs, keys=['date', 'reason'])"
    )

    # Reverse direction reports alive: False -> True.
    rev = Save.diff(after, before, scope=("character", 50001))
    assert rev[0] == Change(("character", 50001, "alive"), "changed", False, True)
    assert str(rev).splitlines()[0] == "character.50001.alive: False -> True"


def test_unchanged_character_with_float_tolerance_and_shuffled_traits_lookup(tmp_path: Path):
    before, after = _diff_pair(tmp_path)

    # 50004 has gold within 1e-9, stress 10 vs 10.0, reordered skill list,
    # and different trait indexes pointing to the same names in each save.
    diff_live = Save.diff(before, after, scope=("character", 50004))
    assert diff_live == []
    assert diff_live.truncated == 0
    assert str(diff_live) == "no change"

    # 50090 is dead in both saves with different trait indexes for the same names.
    diff_dead = Save.diff(before, after, scope=("character", 50090))
    assert diff_dead == []
    assert str(diff_dead) == "no change"


def test_nested_blocks_added_removed_keys_and_plain_list(tmp_path: Path):
    before, after = _diff_pair(tmp_path)

    diff = Save.diff(before, after, scope=("landed_titles", "landed_titles", 4001))

    assert diff.truncated == 0
    assert diff == [
        Change(
            ("landed_titles", "landed_titles", 4001, "de_jure_liege"),
            "removed",
            4000,
            None,
        ),
        Change(("landed_titles", "landed_titles", 4001, "holder"), "changed", 50001, 36884),
        Change(
            ("landed_titles", "landed_titles", 4001, "laws"),
            "added",
            None,
            "feudal_elective",
        ),
        Change(
            ("landed_titles", "landed_titles", 4001, "laws"),
            "removed",
            "male_preference_law",
            None,
        ),
        Change(
            ("landed_titles", "landed_titles", 4001, "succession"),
            "added",
            None,
            "elective",
        ),
    ]
    assert str(diff) == (
        "landed_titles.landed_titles.4001.de_jure_liege: removed 4000\n"
        "landed_titles.landed_titles.4001.holder: 50001 -> 36884\n"
        "landed_titles.landed_titles.4001.laws: added 'feudal_elective'\n"
        "landed_titles.landed_titles.4001.laws: removed 'male_preference_law'\n"
        "landed_titles.landed_titles.4001.succession: added 'elective'"
    )


def test_repeated_keys_and_lists_of_blocks(tmp_path: Path):
    before, after = _diff_pair(tmp_path)

    diff = Save.diff(before, after, scope=("wars", 7001))

    assert diff.truncated == 0
    assert str(diff) == (
        "wars.7001.attacker.1: 50002 -> 36884\n"
        "wars.7001.attacker.2: added 50003\n"
        "wars.7001.battles.0.casualties: 120 -> 145\n"
        "wars.7001.battles.2: added Block(2 pairs, keys=['id', 'casualties'])\n"
        "wars.7001.participants: added 50003\n"
        "wars.7001.participants: removed 50002"
    )


def test_scope_missing_on_one_side_and_both_sides(tmp_path: Path):
    before, after = _diff_pair(tmp_path)

    # Non-character scope added in after.
    added_title = Save.diff(before, after, scope=("landed_titles", "landed_titles", 4002))
    assert len(added_title) == 1
    assert added_title[0].path == ("landed_titles", "landed_titles", 4002)
    assert added_title[0].kind == "added"
    assert added_title[0].before is None
    assert added_title[0].after["key"] == "c_vermont"
    assert str(added_title) == (
        "landed_titles.landed_titles.4002: added Block(2 pairs, keys=['key', 'holder'])"
    )

    # Non-character scope removed in after.
    removed_title = Save.diff(before, after, scope=("landed_titles", "landed_titles", 4003))
    assert len(removed_title) == 1
    assert removed_title[0].path == ("landed_titles", "landed_titles", 4003)
    assert removed_title[0].kind == "removed"
    assert removed_title[0].before["key"] == "c_brienne"
    assert removed_title[0].after is None
    assert str(removed_title) == (
        "landed_titles.landed_titles.4003: removed Block(2 pairs, keys=['key', 'holder'])"
    )

    # Character scope added in after (with traits resolved to names).
    added_char = Save.diff(before, after, scope=("character", 50003))
    assert len(added_char) == 1
    assert added_char[0].path == ("character", 50003)
    assert added_char[0].kind == "added"
    assert added_char[0].after["traits"] == ["brave"]

    # Character scope removed in after.
    removed_char = Save.diff(before, after, scope=("character", 50002))
    assert len(removed_char) == 1
    assert removed_char[0].path == ("character", 50002)
    assert removed_char[0].kind == "removed"
    assert removed_char[0].before["first_name"] == "Edith"

    # Missing in both saves raises SavePathError.
    with pytest.raises(SavePathError):
        Save.diff(before, after, scope=("landed_titles", "landed_titles", 9999))
    with pytest.raises(SavePathError):
        Save.diff(before, after, scope=("character", 99999))


def test_max_changes_truncation_and_long_repr_cutoff(tmp_path: Path):
    before, after = _diff_pair(tmp_path)

    # 5 changes in title 4001 -> keep first 2 sorted by path, truncated == 3.
    diff = Save.diff(
        before,
        after,
        scope=("landed_titles", "landed_titles", 4001),
        max_changes=2,
    )
    assert len(diff) == 2
    assert diff.truncated == 3
    assert str(diff) == (
        "landed_titles.landed_titles.4001.de_jure_liege: removed 4000\n"
        "landed_titles.landed_titles.4001.holder: 50001 -> 36884\n"
        "… and 3 more changes"
    )

    # Exact fit has truncated == 0 and no ellipsis line.
    exact = Save.diff(
        before,
        after,
        scope=("landed_titles", "landed_titles", 4001),
        max_changes=5,
    )
    assert len(exact) == 5
    assert exact.truncated == 0
    assert "more changes" not in str(exact)

    # max_changes=0 keeps no entries but still reports remaining count.
    zero = Save.diff(
        before,
        after,
        scope=("landed_titles", "landed_titles", 4001),
        max_changes=0,
    )
    assert len(zero) == 0
    assert zero.truncated == 5
    assert str(zero) == "… and 5 more changes"

    # Value repr cut to 80 characters (with trailing '…').
    exact_80 = "b" * 78  # repr has quotes -> length 80
    over_80 = "a" * 100  # repr length 102 -> cut to 79 chars + '…' = 80
    s1 = _make_save(
        tmp_path,
        f'notes={{ exact="{exact_80}" long="short" }}\n',
        name="long_before.ck3",
    )
    s2 = _make_save(
        tmp_path,
        f'notes={{ exact="x" long="{over_80}" }}\n',
        name="long_after.ck3",
    )
    long_diff = Save.diff(s1, s2, scope=("notes",))
    expected_cut = "'" + ("a" * 78) + "…"
    assert len(expected_cut) == 80
    assert str(long_diff) == (
        f"notes.exact: '{exact_80}' -> 'x'\n"
        f"notes.long: 'short' -> {expected_cut}"
    )


def test_character_traits_edge_cases(tmp_path: Path):
    # Character gaining traits from no traits key, and losing traits to empty {}.
    s1 = _make_save(
        tmp_path,
        (
            'traits_lookup={ "brave" "shy" }\n'
            "living={\n"
            "\t100={ first_name=\"Ada\" }\n"
            "\t101={ first_name=\"Ben\" traits={ 0 1 } }\n"
            "\t102={ first_name=\"Cid\" traits={ } }\n"
            "}\n"
        ),
        name="traits_before.ck3",
    )
    s2 = _make_save(
        tmp_path,
        (
            'traits_lookup={ "shy" "brave" }\n'
            "living={\n"
            "\t100={ first_name=\"Ada\" traits={ 1 } }\n"
            "\t101={ first_name=\"Ben\" traits={ } }\n"
            "\t102={ first_name=\"Cid\" }\n"
            "}\n"
        ),
        name="traits_after.ck3",
    )
    diff_100 = Save.diff(s1, s2, scope=("character", 100))
    assert str(diff_100) == "character.100.traits: added 'brave'"
    assert str(Save.diff(s1, s2, scope=("character", 101))) == (
        "character.101.traits: removed 'brave'\n"
        "character.101.traits: removed 'shy'"
    )
    assert str(Save.diff(s1, s2, scope=("character", 102))) == "no change"

    # Out-of-range trait index or missing traits_lookup raises SaveFormatError.
    bad = _make_save(
        tmp_path,
        'traits_lookup={ "brave" }\nliving={ 100={ traits={ 9 } } }\n',
        name="traits_bad.ck3",
    )
    with pytest.raises(SaveFormatError):
        Save.diff(s1, bad, scope=("character", 100))

    no_lookup = _make_save(
        tmp_path,
        "living={ 100={ traits={ 0 } } }\n",
        name="traits_no_lookup.ck3",
    )
    with pytest.raises(SaveFormatError):
        Save.diff(s1, no_lookup, scope=("character", 100))


def test_accepts_save_objects_paths_and_closes_only_opened_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    before, after = _diff_pair(tmp_path)
    opened: list[Save] = []
    real_open = Save.open

    def _spy_open(path):
        save = real_open(path)
        opened.append(save)
        return save

    monkeypatch.setattr(Save, "open", staticmethod(_spy_open))

    # Passing two paths opens and closes both.
    diff_paths = Save.diff(before, after, scope=("character", 36884))
    assert len(opened) == 2
    assert opened[0]._state is None
    assert opened[1]._state is None

    # Passing an open Save and a Path closes only the Path.
    opened.clear()
    with real_open(before) as sa:
        diff_mixed = Save.diff(sa, after, scope=("character", 36884))
        assert diff_mixed == diff_paths
        assert sa._state is not None
        assert len(opened) == 1
        assert opened[0]._state is None

    # Passing two open Save objects opens nothing and leaves both open.
    opened.clear()
    with real_open(before) as sa, real_open(after) as sb:
        diff_saves = Save.diff(sa, sb, scope=("character", 36884))
        assert diff_saves == diff_paths
        assert opened == []
        assert sa._state is not None
        assert sb._state is not None


def test_diff_lazy_indexing_and_parsing_spy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    before, after = _diff_pair(tmp_path)
    indexed_spans: list[tuple[int, int]] = []
    parsed_spans: list[tuple[int, int]] = []

    real_index_block = save_index.index_block
    real_parse_value = save_mod.parse_value

    def _spy_index(
        data: bytes, start: int = 0, end: int | None = None
    ) -> list[save_index.Entry]:
        resolved_end = len(data) if end is None else end
        indexed_spans.append((start, resolved_end))
        return real_index_block(data, start, end)

    def _spy_parse(data: bytes, start: int = 0, end: int | None = None):
        resolved_end = len(data) if end is None else end
        parsed_spans.append((start, resolved_end))
        return real_parse_value(data, start, end)

    monkeypatch.setattr(save_index, "index_block", _spy_index)
    monkeypatch.setattr(save_mod, "parse_value", _spy_parse)

    # General scope: only path blocks indexed and only the scope leaf parsed.
    with Save.open(before) as sa, Save.open(after) as sb:
        diff = Save.diff(sa, sb, scope=("landed_titles", "landed_titles", 4001))
        assert len(diff) == 5
        assert len(indexed_spans) == 6
        assert len(parsed_spans) == 2

        for save in (sa, sb):
            top = (0, len(save._gamestate()))
            for sibling_key in ("living", "dead_unprunable", "wars", "dynasties", "traits_lookup"):
                (entry,) = [e for e in save._index_cache[top] if e.key == sibling_key]
                assert (entry.start + 1, entry.end - 1) not in save._index_cache

    # Character scope: only top-level + living indexed; only character + traits_lookup parsed.
    indexed_spans.clear()
    parsed_spans.clear()
    with Save.open(before) as sa, Save.open(after) as sb:
        diff = Save.diff(sa, sb, scope=("character", 36884))
        assert len(diff) == 2
        assert len(indexed_spans) == 4
        assert len(parsed_spans) == 4

        for save in (sa, sb):
            top = (0, len(save._gamestate()))
            for sibling_key in ("dead_unprunable", "landed_titles", "wars", "dynasties"):
                (entry,) = [e for e in save._index_cache[top] if e.key == sibling_key]
                assert (entry.start + 1, entry.end - 1) not in save._index_cache


def test_diff_on_zip_saves(tmp_path: Path):
    meta_bytes = _load_fixture_lf("plain_1066_meta.txt")
    before_gs = _load_fixture_lf("diff_before_gamestate.txt")
    after_gs = _load_fixture_lf("diff_after_gamestate.txt")

    zip_a = tmp_path / "zip_before.ck3"
    zip_b = tmp_path / "zip_after.ck3"
    zip_a.write_bytes(
        _make_header(len(meta_bytes), kind="02")
        + meta_bytes
        + _build_zip({"gamestate": before_gs})
    )
    zip_b.write_bytes(
        _make_header(len(meta_bytes), kind="02")
        + meta_bytes
        + _build_zip({"gamestate": after_gs})
    )

    diff = Save.diff(zip_a, zip_b, scope=("character", 36884))
    assert str(diff) == (
        "character.36884.alive_data.gold.value: 28.51557 -> 128.51557\n"
        "character.36884.traits: added 'brave'"
    )


def test_validation_errors_and_repeated_scope_key(tmp_path: Path):
    before, after = _diff_pair(tmp_path)

    for bad_scope in ((), "living", b"living", 123, (True,), (1.5,)):
        with pytest.raises(TypeError):
            Save.diff(before, after, scope=bad_scope)  # type: ignore[arg-type]

    with pytest.raises(ValueError):
        Save.diff(before, after, scope=("character", "not_an_id"))

    for bad_max in (True, 1.5, "10"):
        with pytest.raises(TypeError):
            Save.diff(
                before,
                after,
                scope=("date",),
                max_changes=bad_max,  # type: ignore[arg-type]
            )

    with pytest.raises(ValueError):
        Save.diff(before, after, scope=("date",), max_changes=-1)

    with pytest.raises(TypeError):
        Save.diff(123, after, scope=("date",))  # type: ignore[arg-type]

    # Repeated key at scope raises SavePathError rather than treating scope as missing.
    rep_a = _make_save(tmp_path, "claim=1\nclaim=2\n", name="rep_a.ck3")
    rep_b = _make_save(tmp_path, "claim=1\n", name="rep_b.ck3")
    with pytest.raises(SavePathError) as exc_info:
        Save.diff(rep_a, rep_b, scope=("claim",))
    assert "raw_all()" in str(exc_info.value)


def test_change_frozen_savediff_repr_and_exports_without_winreg(tmp_path: Path):
    change = Change(("date",), "changed", "1066.9.15", "1067.5.1")
    with pytest.raises(dataclasses.FrozenInstanceError):
        change.kind = "added"  # type: ignore[misc]

    empty = SaveDiff()
    assert str(empty) == "no change"
    assert repr(empty) == "SaveDiff([], truncated=0)"

    assert "Change" in puppetking.__all__
    assert "SaveDiff" in puppetking.__all__
    assert puppetking.__all__ == sorted(puppetking.__all__)

    before, after = _diff_pair(tmp_path)
    src_dir = Path(__file__).resolve().parents[1] / "src"
    code = (
        "import sys\n"
        "class _BlockWinreg:\n"
        "    def find_spec(self, fullname, path=None, target=None):\n"
        "        if fullname == 'winreg':\n"
        "            raise ImportError('winreg blocked')\n"
        "        return None\n"
        "sys.modules.pop('winreg', None)\n"
        "sys.meta_path.insert(0, _BlockWinreg())\n"
        "from puppetking import Change, Save, SaveDiff\n"
        "assert 'winreg' not in sys.modules\n"
        "assert 'puppetking.game' not in sys.modules\n"
        f"diff = Save.diff({str(before)!r}, {str(after)!r}, scope=('character', 36884))\n"
        "assert isinstance(diff, SaveDiff)\n"
        "assert all(isinstance(c, Change) for c in diff)\n"
        "assert len(diff) == 2\n"
    )
    env = os.environ.copy()
    existing = env.get("PYTHONPATH")
    env["PYTHONPATH"] = str(src_dir) if not existing else f"{src_dir}{os.pathsep}{existing}"
    result = subprocess.run(  # noqa: S603  fixed Python executable and inline test snippet
        [sys.executable, "-c", code],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
