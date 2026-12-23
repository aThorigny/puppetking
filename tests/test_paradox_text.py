"""Offline unit tests for the Paradox text format parser."""

from __future__ import annotations

import os
import subprocess
import sys
import time
import tracemalloc
from pathlib import Path

import pytest

from puppetking.paradox_text import Block, Op, Tagged, parse, parse_value
from puppetking.save_errors import SaveError, SaveFormatError, SavePathError
from puppetking.save_index import index_block


def test_example_from_spec():
    block = parse(b'gold={ value=28.5 } traits={ 3 39 } name="Ottone"')
    assert block["gold"]["value"] == 28.5
    assert block["traits"] == [3, 39]
    assert block["name"] == "Ottone"


def test_numbers_dates_and_quoted_values():
    block = parse(
        b'i=42 neg=-7 zero=0 pos=+5 '
        b'f=28.5 negf=-0.25 leadf=.5 '
        b'd1=1066.9.15 d2=-5000.1.1 '
        b'qi="42" qf="28.5" qd="1066.9.15" '
        b'word=feudal under=1_000 inf_word=inf nan_word=nan'
    )
    assert block["i"] == 42 and type(block["i"]) is int
    assert block["neg"] == -7 and type(block["neg"]) is int
    assert block["zero"] == 0 and type(block["zero"]) is int
    assert block["pos"] == 5 and type(block["pos"]) is int
    assert block["f"] == 28.5 and type(block["f"]) is float
    assert block["negf"] == -0.25 and type(block["negf"]) is float
    assert block["leadf"] == 0.5 and type(block["leadf"]) is float
    assert block["d1"] == "1066.9.15" and type(block["d1"]) is str
    assert block["d2"] == "-5000.1.1" and type(block["d2"]) is str
    assert block["qi"] == "42" and type(block["qi"]) is str
    assert block["qf"] == "28.5" and type(block["qf"]) is str
    assert block["qd"] == "1066.9.15" and type(block["qd"]) is str
    assert block["word"] == "feudal"
    assert block["under"] == "1_000"
    assert block["inf_word"] == "inf"
    assert block["nan_word"] == "nan"


def test_booleans_yes_and_no():
    block = parse(b'a=yes b=no qa="yes" qb="no" cap=Yes yes=1 no=2')
    assert block["a"] is True
    assert block["b"] is False
    assert block["qa"] == "yes"
    assert block["qb"] == "no"
    assert block["cap"] == "Yes"
    assert block["yes"] == 1
    assert block["no"] == 2


def test_nested_blocks_and_string_keys():
    block = parse(
        b'36884={ name="Ottone" "language"={ value="l_french" } '
        b'deep={ a={ b=1 } } }'
    )
    char = block["36884"]
    assert isinstance(char, Block)
    assert char["name"] == "Ottone"
    assert char["language"]["value"] == "l_french"
    assert char["deep"]["a"]["b"] == 1


def test_lists_of_values_and_blocks():
    block = parse(
        b'nums={ 1 2 3 } '
        b'words={ "a" "b" c } '
        b'blocks={ { a=1 } { b=2 } } '
        b'empties={ { } { } }'
    )
    assert block["nums"] == [1, 2, 3]
    assert block["words"] == ["a", "b", "c"]
    assert block["blocks"] == [Block([("a", 1)]), Block([("b", 2)])]
    assert block["empties"] == [Block(), Block()]


def test_empty_block_and_mixed_block():
    assert parse(b"") == Block()
    assert parse(b"   \t\r\n # comment only") == Block()
    block = parse(b"empty={ } mixed={ 10 a=1 20 b=2 { c=3 } }")
    assert block["empty"] == Block()
    assert isinstance(block["empty"], Block)
    assert not isinstance(block["empty"], dict)
    assert len(block["empty"]) == 0
    assert block["empty"].extra == []

    mixed = block["mixed"]
    assert isinstance(mixed, Block)
    assert mixed["a"] == 1
    assert mixed["b"] == 2
    assert mixed.extra == [10, 20, Block([("c", 3)])]

    top_bare = parse(b"42 key=1 99")
    assert top_bare["key"] == 1
    assert top_bare.extra == [42, 99]


def test_tagged_values_rgb_hsv_and_custom():
    block = parse(
        b"c1=rgb { 10 20 30 } "
        b"c2=hsv { 0.1 0.5 0.9 } "
        b"c3=hsv360{180 50 50} "
        b"custom=my_tag { a=1 } "
        b"empty_tag=rgb { } "
        b"palette={ rgb { 1 2 3 } hsv { 0.2 0.3 0.4 } }"
    )
    assert block["c1"] == Tagged("rgb", [10, 20, 30])
    assert block["c2"] == Tagged("hsv", [0.1, 0.5, 0.9])
    assert block["c3"] == Tagged("hsv360", [180, 50, 50])
    assert block["custom"] == Tagged("my_tag", Block([("a", 1)]))
    assert block["empty_tag"] == Tagged("rgb", Block())
    assert block["palette"] == [
        Tagged("rgb", [1, 2, 3]),
        Tagged("hsv", [0.2, 0.3, 0.4]),
    ]


def test_non_tag_followed_by_block():
    block = parse(b'a=1 { b=2 } c=yes { d=3 } e=1066.9.15 { f=4 } g="rgb" { 1 2 }')
    assert block["a"] == 1
    assert block["c"] is True
    assert block["e"] == "1066.9.15"
    assert block["g"] == "rgb"
    assert block.extra == [
        Block([("b", 2)]),
        Block([("d", 3)]),
        Block([("f", 4)]),
        [1, 2],
    ]


def test_repeated_keys_and_block_api():
    block = parse(b"a=1 b=2 a=3 c=4 b=5 a=6")
    assert not isinstance(block, dict)
    assert len(block) == 6
    assert "a" in block
    assert "missing" not in block
    assert block["c"] == 4
    assert block.get("c") == 4
    assert block.get("missing") is None
    assert block.get("missing", "fallback") == "fallback"
    assert block.keys() == ["a", "b", "c"]
    assert list(block) == ["a", "b", "c"]
    assert block.items() == [
        ("a", 1),
        ("b", 2),
        ("a", 3),
        ("c", 4),
        ("b", 5),
        ("a", 6),
    ]
    assert block.get_all("a") == [1, 3, 6]
    assert block.get_all("c") == [4]
    assert block.get_all("missing") == []

    with pytest.raises(KeyError):
        _ = block["missing"]

    with pytest.raises(SavePathError) as exc_info:
        _ = block["a"]
    assert isinstance(exc_info.value, SaveError)
    assert isinstance(exc_info.value, LookupError)
    msg = str(exc_info.value)
    assert "'a'" in msg
    assert "3" in msg
    assert "get_all" in msg

    with pytest.raises(SavePathError) as get_exc:
        block.get("b", 0)
    assert "'b'" in str(get_exc.value)
    assert "2" in str(get_exc.value)
    assert "get_all" in str(get_exc.value)

    assert block == Block(block.items())
    assert block != Block([("b", 2), ("a", 1), ("a", 3), ("c", 4), ("b", 5), ("a", 6)])
    assert block != Block(block.items(), extra=[99])
    assert block != {"c": 4}

    big = parse(b" ".join(f"k{i}={i}".encode() for i in range(20)))
    assert repr(Block()) == "Block()"
    assert "+15" in repr(big)
    assert len(repr(big)) < 120


def test_operators():
    block = parse(
        b"eq=1 lt<2 gt>3 le<=4 ge>=5 ne!=6 ex?=yes "
        b"blk?={ a=1 } col!=rgb { 1 2 3 } "
        b"word_q?mark=7 word_bang!mark=8"
    )
    assert block["eq"] == 1
    assert block["lt"] == Op("<", 2)
    assert block["gt"] == Op(">", 3)
    assert block["le"] == Op("<=", 4)
    assert block["ge"] == Op(">=", 5)
    assert block["ne"] == Op("!=", 6)
    assert block["ex"] == Op("?=", True)
    assert block["blk"] == Op("?=", Block([("a", 1)]))
    assert block["col"] == Op("!=", Tagged("rgb", [1, 2, 3]))
    assert block["word_q?mark"] == 7
    assert block["word_bang!mark"] == 8


def test_comments_and_hash_in_strings():
    raw = (
        b"# leading comment\r\n"
        b"a=1#comment right after token\n"
        b's="not # a comment" # trailing comment\n'
        b"b={ # inside block\n"
        b"  1 # one\n"
        b"  2\n"
        b"} # end without newline"
    )
    block = parse(raw)
    assert block["a"] == 1
    assert block["s"] == "not # a comment"
    assert block["b"] == [1, 2]


def test_tokens_separated_by_tabs_only():
    # Observed in CK3 1.21.1.1 saves: pairs separated by tabs only.
    block = parse(b'a=1\tb=2\tc={ 10\t20\t30 }\td="x"\te=yes')
    assert block["a"] == 1
    assert block["b"] == 2
    assert block["c"] == [10, 20, 30]
    assert block["d"] == "x"
    assert block["e"] is True


def test_string_escapes():
    raw = (
        rb'empty="" '
        rb'quote="say \"hi\"" '
        rb'slash="a\\b" '
        rb'both="a\\\"b" '
        rb'trail="end\\" '
        rb'other="line\nkept" '
        b'multi="line1\nline2"'
    )
    block = parse(raw)
    assert block["empty"] == ""
    assert block["quote"] == 'say "hi"'
    assert block["slash"] == "a\\b"
    assert block["both"] == 'a\\"b'
    assert block["trail"] == "end\\"
    assert block["other"] == r"line\nkept"
    assert block["multi"] == "line1\nline2"


def test_invalid_utf8_and_bom():
    raw = b'\xef\xbb\xbfk\xff="v\xfe\xff" bare=w\x80z'
    block = parse(raw)
    assert block["k\ufffd"] == "v\ufffd\ufffd"
    assert block["bare"] == "w\ufffdz"


def test_start_and_end_slices():
    buf = b"IGNORED_PREFIX { a=1 b={ 2 3 } } IGNORED_SUFFIX"
    start = buf.index(b"{")
    end = buf.rindex(b"}") + 1

    val = parse_value(buf, start=start, end=end)
    assert val == Block([("a", 1), ("b", [2, 3])])

    inner = parse(buf, start=start + 1, end=end - 1)
    assert inner == Block([("a", 1), ("b", [2, 3])])

    bad_buf = b"0123456789 a=}"
    with pytest.raises(SaveFormatError) as exc_info:
        parse(bad_buf, start=11, end=len(bad_buf))
    assert exc_info.value.offset == 13
    assert "13" in str(exc_info.value)


def test_parse_value_all_kinds_and_trailing():
    assert parse_value(b"  42  # comment\n") == 42
    assert parse_value(b"-3.14") == -3.14
    assert parse_value(b"yes") is True
    assert parse_value(b"no") is False
    assert parse_value(b"1066.9.15") == "1066.9.15"
    assert parse_value(b"-5000.1.1") == "-5000.1.1"
    assert parse_value(b"feudal") == "feudal"
    assert parse_value(b'"42"') == "42"
    assert parse_value(b"{ }") == Block()
    assert parse_value(b"{ a=1 b=2 }") == Block([("a", 1), ("b", 2)])
    assert parse_value(b"{ 1 2 3 }") == [1, 2, 3]
    assert parse_value(b"{ { a=1 } { b=2 } }") == [Block([("a", 1)]), Block([("b", 2)])]
    assert parse_value(b"rgb { 1 2 3 }  # ok\n") == Tagged("rgb", [1, 2, 3])

    for data, expected_offset in [
        (b"42 43", 3),
        (b"a=1", 1),
        (b"{ a=1 } extra", 8),
        (b"rgb { 1 2 3 } extra", 14),
        (b'yes { 1 }', 4),
        (b'"rgb" { 1 }', 6),
        (b"", 0),
        (b"   # comment", 12),
        (b"}", 0),
        (b"=", 0),
    ]:
        with pytest.raises(SaveFormatError) as exc_info:
            parse_value(data)
        assert exc_info.value.offset == expected_offset
        assert str(expected_offset) in str(exc_info.value)


@pytest.mark.parametrize(
    ("data", "expected_offset"),
    [
        (b"a={ b=1", 2),
        (b"a={ b={ c=1 }", 2),
        (b"a=1 }", 4),
        (b"}", 0),
        (b"a=", 2),
        (b"{ a = }", 6),
        (b"a = = 1", 4),
        (b"a <", 3),
        (b"= 1", 0),
        (b"{ <= 2 }", 2),
        (b'name="unclosed', 5),
        (b'name="escaped\\"', 5),
        (b"color=rgb { 1 2", 10),
    ],
)
def test_malformed_inputs_and_offsets(data: bytes, expected_offset: int):
    with pytest.raises(SaveFormatError) as exc_info:
        parse(data)
    assert isinstance(exc_info.value, SaveError)
    assert exc_info.value.offset == expected_offset
    assert str(expected_offset) in str(exc_info.value)


def test_nesting_depth_limit():
    # Depth 1000 succeeds; depth 1001 is rejected with SaveFormatError at the 1001st '{'.
    ok_depth = b"{" * 1000 + b"}" * 1000
    parsed = parse(ok_depth)
    assert len(parsed.extra) == 1

    too_deep = b"{" * 1001 + b"}" * 1001
    with pytest.raises(SaveFormatError) as exc_info:
        parse(too_deep)
    assert exc_info.value.offset == 1000

    with pytest.raises(SaveFormatError) as val_exc:
        parse_value(too_deep)
    assert val_exc.value.offset == 1000


def test_import_without_winreg():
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
        "import puppetking.paradox_text as pt\n"
        "assert 'winreg' not in sys.modules\n"
        "assert 'puppetking.game' not in sys.modules\n"
        "assert pt.parse(b'a=1')['a'] == 1\n"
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


def test_parse_10mb_generated_text():
    template = (
        b"={\n"
        b'\tfirst_name="Ottone"\n'
        b"\tbirth=1066.9.15\n"
        b"\tancient=-5000.1.1\n"
        b'\tculture="italian"\n'
        b'\tfaith="catholic"\n'
        b"\tgold={ value=28.5 }\n"
        b"\ttraits={ 3 39 102 14 }\n"
        b"\tskill={ 8 12 6 14 9 11 }\n"
        b"\tcolor=rgb { 120 45 200 }\n"
        b"\talive=yes\n"
        b"\tdead=no\n"
        b"\tclaim=100\n"
        b"\tclaim=200\n"
        b'\tdescription="Duke of Lombardy and ruler of the northern marches"\n'
        b"}\n"
    )
    sample = b"10000" + template
    count = (10 * 1024 * 1024) // len(sample) + 1
    payload = b"".join(str(10000 + i).encode("ascii") + template for i in range(count))
    assert len(payload) >= 10 * 1024 * 1024

    t0 = time.perf_counter()
    block = parse(payload)
    elapsed = time.perf_counter() - t0

    assert len(block) == count
    first = block["10000"]
    assert first["first_name"] == "Ottone"
    assert first["birth"] == "1066.9.15"
    assert first["ancient"] == "-5000.1.1"
    assert first["gold"]["value"] == 28.5
    assert first["traits"] == [3, 39, 102, 14]
    assert first["color"] == Tagged("rgb", [120, 45, 200])
    assert first["alive"] is True
    assert first["dead"] is False
    assert first.get_all("claim") == [100, 200]
    assert elapsed < 10.0, f"parsing 10 MB took {elapsed:.2f}s (limit: 10s)"


def test_trailing_comment_and_whitespace_at_end_of_slice():
    block = parse(b"a=1 # trailing comment with words\n  \t")
    assert list(block.items()) == [("a", 1)]
    assert block.extra == []
    assert parse(b"a=1 # no newline after this comment").extra == []


@pytest.mark.skipif(sys.version_info < (3, 11, 5), reason="possessive groups are not used")
@pytest.mark.parametrize(
    "data",
    [
        b"a=1" + b" " * 1_000_000,
        b"a=" + b"\n" * 1_000_000 + b"1",
        b"#\n" * 500_000 + b"a=1",
        b'a="' + b"\\x" * 500_000 + b'"',
        b"a=" + b"!x" * 500_000,
    ],
    ids=["spaces", "lines", "comments", "escapes", "word"],
)
def test_long_runs_use_little_memory(data):
    tracemalloc.start()
    try:
        for read in (index_block, parse):
            tracemalloc.reset_peak()
            before = tracemalloc.get_traced_memory()[0]
            read(data)
            used = tracemalloc.get_traced_memory()[1] - before
            assert used < 5_000_000  # 50 to 200 MB with normal groups
    finally:
        tracemalloc.stop()
