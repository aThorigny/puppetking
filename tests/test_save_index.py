"""Offline unit tests for the lazy Paradox block indexer and Save cache."""

from __future__ import annotations

import dataclasses
import io
import time
import zipfile
from pathlib import Path

import pytest

from puppetking import save_index
from puppetking.paradox_text import Block, Tagged, parse, parse_value
from puppetking.save import Save
from puppetking.save_errors import SaveError, SaveFormatError, SavePathError
from puppetking.save_index import Entry, index_block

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
    meta_text: str | bytes,
    state_text: str | bytes,
    *,
    name: str = "pk_test.ck3",
) -> Path:
    meta_bytes = meta_text.encode("utf-8") if isinstance(meta_text, str) else meta_text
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


def _iter_fixture_payloads() -> list[tuple[str, bytes]]:
    payloads: list[tuple[str, bytes]] = []
    for path in sorted(FIXTURES.iterdir()):
        if not path.is_file():
            continue
        if path.name.endswith("_save.txt") and path.name != "no_header_save.txt":
            with Save.open(path) as save:
                payloads.append((path.name, save._gamestate()))
        else:
            payloads.append((path.name, path.read_bytes()))
    return payloads


def _open_full_fixture(tmp_path: Path) -> Save:
    meta_bytes = _load_fixture_lf("plain_1066_meta.txt")
    state_bytes = _load_fixture_lf("plain_1066_gamestate.txt")
    return Save.open(_make_save(tmp_path, meta_bytes, state_bytes))


def test_top_level_index_of_fixture(tmp_path):
    with _open_full_fixture(tmp_path) as save:
        data = save._gamestate()
        entries = index_block(data, 0, len(data))

        assert [e.key for e in entries] == [
            "playthrough_id",
            "playthrough_timer",
            "date",
            "bookmark_date",
            "current_date",
            "speed",
            "living",
            "landed_titles",
            "provinces",
            "dynasties",
        ]
        # Nested keys must not leak into the top-level index.
        keys = {e.key for e in entries}
        assert "90001" not in keys
        assert "first_name" not in keys

        first = entries[0]
        assert isinstance(first, Entry)
        with pytest.raises(dataclasses.FrozenInstanceError):
            first.key = "other"  # type: ignore[misc]

        by_key = {e.key: e for e in entries}
        assert parse_value(data, by_key["date"].start, by_key["date"].end) == "1066.9.15"
        assert parse_value(data, by_key["speed"].start, by_key["speed"].end) == 2
        living_entry = by_key["living"]
        assert data[living_entry.start : living_entry.start + 1] == b"{"
        assert data[living_entry.end - 1 : living_entry.end] == b"}"


def test_nested_lookup_on_fixture(tmp_path):
    with _open_full_fixture(tmp_path) as save:
        data = save._gamestate()

        (date_entry,) = save._lookup(("date",))
        assert parse_value(data, date_entry.start, date_entry.end) == "1066.9.15"

        (name_entry,) = save._lookup(("living", "90001", "first_name"))
        assert parse_value(data, name_entry.start, name_entry.end) == "Aldric"

        (gold_entry,) = save._lookup(("living", "90001", "alive_data", "gold", "value"))
        assert parse_value(data, gold_entry.start, gold_entry.end) == 142.5

        (traits_entry,) = save._lookup(("living", "90001", "traits"))
        assert parse_value(data, traits_entry.start, traits_entry.end) == [12, 45, 88]

        (title_entry,) = save._lookup(("landed_titles", "landed_titles", "5001", "key"))
        assert parse_value(data, title_entry.start, title_entry.end) == "d_valmont"

        (holding_entry,) = save._lookup(("provinces", "3002", "holding", "type"))
        assert parse_value(data, holding_entry.start, holding_entry.end) == "city_holding"


def test_repeated_keys_preserved_in_order_and_intermediate_error(tmp_path: Path):
    meta_bytes = _load_fixture_lf("plain_1066_meta.txt")
    state_bytes = (
        b"claim=100\n"
        b"other=yes\n"
        b"claim=200\n"
        b"section={ id=1 }\n"
        b"claim=300\n"
        b"section={ id=2 }\n"
    )
    save_path = _make_save(tmp_path, meta_bytes, state_bytes, name="repeated.ck3")

    entries = index_block(state_bytes, 0, len(state_bytes))
    assert [e.key for e in entries] == [
        "claim",
        "other",
        "claim",
        "section",
        "claim",
        "section",
    ]

    with Save.open(save_path) as save:
        data = save._gamestate()

        claim_entries = save._lookup(("claim",))
        assert [parse_value(data, e.start, e.end) for e in claim_entries] == [100, 200, 300]

        section_entries = save._lookup(("section",))
        assert [parse_value(data, e.start, e.end) for e in section_entries] == [
            Block([("id", 1)]),
            Block([("id", 2)]),
        ]

        with pytest.raises(SavePathError) as exc_info:
            save._lookup(("section", "id"))
        assert isinstance(exc_info.value, LookupError)
        assert isinstance(exc_info.value, SaveError)
        msg = str(exc_info.value)
        assert "section" in msg
        assert "2" in msg


def test_braces_inside_quoted_strings_and_comments():
    raw = (
        b"# top comment with { and } and \"\n"
        b'first={\n'
        b'\ta="closing } and opening { inside string"\n'
        b'\tb="escaped quote \\" } still inside"\n'
        b'\tc="trailing slash before close \\\\"\n'
        b'\td="slash and escaped quote \\\\\\" } inside"\n'
        b'\te="hash # not a comment }"\n'
        b'\tf="multi\nline { } string"\n'
        b'\t# comment inside block with } and "unclosed\r\n'
        b"\tnested={ x=1 } # trailing }\n"
        b"}\n"
        b'after="still } ok"\n'
        b"last=42 # comment at EOF without newline }"
    )
    entries = index_block(raw, 0, len(raw))
    assert [e.key for e in entries] == ["first", "after", "last"]

    full = parse(raw)
    assert len(entries) == len(full)
    for entry, (expected_key, expected_val) in zip(entries, full.items(), strict=True):
        assert entry.key == expected_key
        assert parse_value(raw, entry.start, entry.end) == expected_val


def test_value_kinds_word_list_block_tagged_bare_and_operators():
    raw = (
        b"\xef\xbb\xbf"
        b"42\n"
        b"word=feudal\n"
        b"num=-7\n"
        b"flt=28.5\n"
        b"flag=yes\n"
        b"date=1066.9.15\n"
        b'quoted="hello \\"world\\""\n'
        b'empty_str=""\n'
        b'"quoted \\"key\\""=99\n'
        b"nums={ 1 2 3 }\n"
        b"empty_blk={ }\n"
        b"nested={ inner=1 }\n"
        b"mixed={ 10 a=1 { ignored=9 } 20 b=2 }\n"
        b"c1=rgb { 10 20 30 }\n"
        b"c2=my_tag # comment\n{ a=1 }\n"
        b"{ bare_block_key=123 }\n"
        b"rgb { 1 2 3 }\n"
        b'n1=1 { b1=1 } n2=yes { b2=2 } n3=1066.9.15 { b3=3 } n4="rgb" { 1 2 }\n'
        b"trailing_bare\n"
    )
    entries = index_block(raw, 0, len(raw))
    full = parse(raw)

    assert len(entries) == len(full)
    for entry, (expected_key, expected_val) in zip(entries, full.items(), strict=True):
        assert entry.key == expected_key
        assert parse_value(raw, entry.start, entry.end) == expected_val

    by_key = {e.key: e for e in entries}
    assert "bare_block_key" not in by_key
    assert "b1" not in by_key
    assert "b2" not in by_key
    assert "b3" not in by_key
    assert by_key['quoted "key"'].key == 'quoted "key"'

    # Bare values inside a mixed block are ignored by index_block, yet preserved by parse_value.
    mixed_entry = by_key["mixed"]
    mixed_children = index_block(raw, mixed_entry.start + 1, mixed_entry.end - 1)
    assert [e.key for e in mixed_children] == ["a", "b"]
    mixed_val = parse_value(raw, mixed_entry.start, mixed_entry.end)
    assert mixed_val == Block([("a", 1), ("b", 2)], extra=[10, Block([("ignored", 9)]), 20])

    # Non-'=' operators: entry slice excludes the operator and covers the value only.
    op_raw = (
        b"lt<2 gt>3 le<=4 ge>=5 ne!=6 ex?=yes "
        b"blk?={ a=1 } col!=rgb { 1 2 3 }"
    )
    op_entries = index_block(op_raw, 0, len(op_raw))
    assert [
        (e.key, parse_value(op_raw, e.start, e.end))
        for e in op_entries
    ] == [
        ("lt", 2),
        ("gt", 3),
        ("le", 4),
        ("ge", 5),
        ("ne", 6),
        ("ex", True),
        ("blk", Block([("a", 1)])),
        ("col", Tagged("rgb", [1, 2, 3])),
    ]

    # Empty or comment-only blocks and explicit non-zero sub-slices.
    assert index_block(b"", 0, 0) == []
    assert index_block(b"   # comment only\n  ", 0, 20) == []
    framed = b"PREFIX { x=1 y={ z=2 } } SUFFIX"
    inner_start = framed.index(b"{") + 1
    inner_end = framed.rindex(b"}")
    sub_entries = index_block(framed, inner_start, inner_end)
    assert [
        (e.key, parse_value(framed, e.start, e.end))
        for e in sub_entries
    ] == [("x", 1), ("y", Block([("z", 2)]))]


def test_cache_hit_and_only_path_blocks_scanned(monkeypatch: pytest.MonkeyPatch):
    calls: list[tuple[int, int]] = []
    real_index_block = save_index.index_block

    def _spy(data: bytes, start: int = 0, end: int | None = None) -> list[Entry]:
        resolved_end = len(data) if end is None else end
        calls.append((start, resolved_end))
        return real_index_block(data, start, end)

    monkeypatch.setattr(save_index, "index_block", _spy)

    with Save.open(FIXTURES / "plain_1066_save.txt") as save:
        data = save._gamestate()

        # First lookup: scans top level and 'living' only.
        (char_90001,) = save._lookup(("living", "90001"))
        (living_entry,) = [e for e in save._index_cache[(0, len(data))] if e.key == "living"]
        living_span = (living_entry.start + 1, living_entry.end - 1)
        assert calls == [(0, len(data)), living_span]

        # Second lookup in the same block: cache hit, no extra scan.
        (char_90002,) = save._lookup(("living", "90002"))
        assert len(calls) == 2
        assert parse_value(data, char_90002.start, char_90002.end)["first_name"] == "Solene"

        # Descending into 90001 scans only 90001 (top level and living stay cached).
        (first_name,) = save._lookup(("living", "90001", "first_name"))
        char_span = (char_90001.start + 1, char_90001.end - 1)
        assert calls == [(0, len(data)), living_span, char_span]
        assert parse_value(data, first_name.start, first_name.end) == "Aldric"

        # Another lookup inside 90001 is also a cache hit.
        (birth,) = save._lookup(("living", "90001", "birth"))
        assert len(calls) == 3
        assert parse_value(data, birth.start, birth.end) == "1034.4.12"

    # Exiting the context manager releases both the raw state and the block index cache.
    assert save._state is None
    assert save._index_cache == {}


def test_lookup_errors_missing_non_block_and_empty_path(tmp_path: Path):
    meta_bytes = _load_fixture_lf("plain_1066_meta.txt")
    state_bytes = (
        b"living={\n"
        b'\t90001={ first_name="Aldric" culture=101 traits={ 12 45 } }\n'
        b"}\n"
        b"color=rgb { 10 20 30 }\n"
        b"empty={ }\n"
    )
    save_path = _make_save(tmp_path, meta_bytes, state_bytes, name="errors.ck3")

    with Save.open(save_path) as save:
        with pytest.raises(SavePathError):
            save._lookup(())

        with pytest.raises(SavePathError) as missing_top:
            save._lookup(("nonexistent",))
        assert isinstance(missing_top.value, LookupError)
        assert "nonexistent" in str(missing_top.value)

        with pytest.raises(SavePathError) as missing_nested:
            save._lookup(("living", "99999"))
        assert "living" in str(missing_nested.value)
        assert "99999" in str(missing_nested.value)

        with pytest.raises(SavePathError) as missing_mid:
            save._lookup(("missing_root", "child"))
        assert "missing_root" in str(missing_mid.value)

        # Descending through non-block values (word, string, tagged value).
        for bad_path in [
            ("living", "90001", "culture", "sub"),
            ("living", "90001", "first_name", "sub"),
            ("color", "sub"),
        ]:
            with pytest.raises(SavePathError) as non_blk:
                save._lookup(bad_path)
            assert isinstance(non_blk.value, LookupError)
            assert "block" in str(non_blk.value).lower()

        # Descending into a list or empty block finds no key.
        with pytest.raises(SavePathError) as list_exc:
            save._lookup(("living", "90001", "traits", "sub"))
        assert "traits" in str(list_exc.value)

        with pytest.raises(SavePathError) as empty_exc:
            save._lookup(("empty", "sub"))
        assert "empty" in str(empty_exc.value)


def test_lookup_on_compressed_zip_save_with_bom(tmp_path: Path):
    meta_bytes = _load_fixture_lf("plain_1066_meta.txt")
    state_body = _load_fixture_lf("plain_1066_gamestate.txt")
    gamestate = b"\xef\xbb\xbf" + meta_bytes + b"\n" + state_body
    zip_path = tmp_path / "compressed.ck3"
    zip_path.write_bytes(_make_header(0, kind="02") + _build_zip({"gamestate": gamestate}))

    with Save.open(zip_path) as save:
        (entry,) = save._lookup(("living", "90001", "first_name"))
        assert parse_value(save._gamestate(), entry.start, entry.end) == "Aldric"
    assert save._index_cache == {}


def test_slice_parse_value_equals_full_parse_on_all_fixtures():
    payloads = _iter_fixture_payloads()
    names = {name for name, _ in payloads}
    assert {"plain_1066_save.txt", "plain_1066_meta.txt", "plain_1066_gamestate.txt"} <= names

    for name, data in payloads:
        full = parse(data)
        entries = index_block(data, 0, len(data))
        assert len(entries) == len(full), f"entry count mismatch in {name}"
        for entry, (expected_key, expected_val) in zip(entries, full.items(), strict=True):
            assert entry.key == expected_key, f"key mismatch in {name}"
            parsed_slice = parse_value(data, entry.start, entry.end)
            assert parsed_slice == expected_val, f"value mismatch for {entry.key!r} in {name}"

            # Also verify one level deeper for every block child.
            if isinstance(expected_val, Block) and data[entry.start] == 123:
                child_entries = index_block(data, entry.start + 1, entry.end - 1)
                assert len(child_entries) == len(expected_val)
                for child_entry, (ck, cv) in zip(
                    child_entries, expected_val.items(), strict=True
                ):
                    assert child_entry.key == ck
                    assert parse_value(data, child_entry.start, child_entry.end) == cv


@pytest.mark.parametrize(
    ("data", "expected_offset"),
    [
        (b"a={ b=1", 2),
        (b"a={ b={ c=1 }", 2),
        (b"a=1 }", 4),
        (b"a={ b=1 } }", 10),
        (b"}", 0),
        (b"foo }", 4),
        (b"a=foo}", 5),
        (b"color=rgb { 1 2", 10),
        (b"{ a=1", 0),
        (b"a={ # comment without newline", 2),
        (b'a={ s="unclosed }', 6),
        (b'a={ s="escaped\\"}', 6),
        (b"a=", 2),
        (b"a=}", 2),
        (b"a = = 1", 4),
        (b"= 1", 0),
        (b'a="unclosed', 2),
        (b'a=1 "unclosed', 4),
    ],
)
def test_unbalanced_braces_and_malformed_inputs(data: bytes, expected_offset: int):
    with pytest.raises(SaveFormatError) as exc_info:
        index_block(data, 0, len(data))
    assert isinstance(exc_info.value, SaveError)
    assert exc_info.value.offset == expected_offset
    assert str(expected_offset) in str(exc_info.value)


def test_error_offset_is_absolute_in_subslice_and_save_lookup(tmp_path: Path):
    buf = b"0123456789 a={ b=1"
    with pytest.raises(SaveFormatError) as exc_info:
        index_block(buf, 11, len(buf))
    assert exc_info.value.offset == 13

    meta_bytes = _load_fixture_lf("plain_1066_meta.txt")
    bad_save = _make_save(tmp_path, meta_bytes, b"ok=1\nbroken={ a=1\n", name="broken.ck3")
    with Save.open(bad_save) as save:
        with pytest.raises(SaveFormatError) as save_exc:
            save._lookup(("ok",))
        assert save_exc.value.offset == 12


def test_large_20mb_generated_save(tmp_path: Path):
    meta_bytes = _load_fixture_lf("plain_1066_meta.txt")
    entry_chunk = (
        b"\t10001={\n"
        b'\t\tname="Duke {Aldric} \\"Bold\\\\\\" # not a comment"\n'
        b'\t\tpath="trail\\\\"\n'
        b'\t\t# comment with { unclosed brace and " quote }\n'
        b"\t\tstats={ 9 14 11 7 10 12 }\n"
        b"\t\tgold={ value=142.5 }\n"
        b"\t\tcolor=rgb { 180 32 32 }\n"
        b"\t}\n"
    )
    per_block = (5 * 1024 * 1024) // len(entry_chunk) + 1
    body = entry_chunk * per_block
    parts = [
        b"buildings={\n",
        body,
        b"}\n",
        b"living={\n",
        body,
        b"}\n",
        b"coat_of_arms={\n",
        body,
        b"}\n",
        b"dead_unprunable={\n",
        body,
        b"}\n",
        b'tail_marker={ count=7 label="reached end {}" }\n',
    ]
    state_bytes = b"".join(parts)
    assert len(state_bytes) >= 20 * 1024 * 1024

    save_path = _make_save(tmp_path, meta_bytes, state_bytes, name="large_20mb.ck3")
    with Save.open(save_path) as save:
        data = save._gamestate()
        t0 = time.perf_counter()
        (tail_entry,) = save._lookup(("tail_marker",))
        elapsed = time.perf_counter() - t0

        assert parse_value(data, tail_entry.start, tail_entry.end) == Block(
            [("count", 7), ("label", "reached end {}")]
        )
        assert len(save._index_cache) == 1
        assert elapsed < 10.0, f"indexing 20 MB took {elapsed:.2f}s (limit: 10s)"
