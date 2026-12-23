"""Files that come from elsewhere, damaged on purpose, give a clear error and no other.

The damage is drawn with a fixed seed: a failure can be replayed, and the CI always runs
the same cases.
"""

from __future__ import annotations

import random

import pytest
from scenario_fakes import fixture_save

from puppetking.save import Save
from puppetking.save_errors import SaveError
from puppetking.scenario import ScenarioFileError, parse_scenario

CASES = 300
LONG = b"9" * 5000  # more digits than Python accepts to convert
SAVE_PIECES = [
    *(b"{", b"}", b"=", b'"', b"\\", b"#", b"?=", b">=", b"\0", b"\xff\xfe", b"\xef\xbb\xbf"),
    *(b" rgb { 1 2 3 }", b"{" * 1500, b"}" * 50, b"-", b"nan", b"1e999", b" " + LONG + b" "),
]
SCENARIO = """
name = "Gold"
save = "start"
mods = ["mod/my_mod.mod"]
[[step]]
run = "effect add_gold = 100"
expect = [ { reply_contains = "x" }, { no_new_errors = true } ]
[[step]]
advance = 30
[[step]]
advance_to = "1067.1.1"
[[step]]
save = "end"
expect = [
  { character = "player", field = "gold", between = [1, 2] },
  { path = ["living", 1], equals = 3 },
]
"""
SCENARIO_PIECES = [
    *(b'"', b"'''", b"[", b"]", b"{", b"}", b"=", b"\n", b"[[step]]\n", b"[" * 2000, b"\\ud800"),
    *(b"-1", b"nan", b"inf", b"true", b"1979-01-01", b"1067.2.30", b"tick_day 0", b"\xff", LONG),
]


def _damaged(data: bytes, pieces: list[bytes], seed: int) -> bytes:
    draw = random.Random(seed)  # noqa: S311  not for security
    result = bytearray(data)
    for _ in range(draw.randint(1, 6)):
        at = draw.randrange(len(result) + 1)
        kind = draw.randrange(3)
        if kind == 0:
            del result[at : at + draw.randint(1, 40)]
        elif kind == 1:
            result[at:at] = draw.choice(pieces)
        else:
            start = draw.randrange(len(result) + 1)
            result[at:at] = result[start : start + draw.randint(1, 60)]
    return bytes(result)


def _read_everything(path) -> None:
    with Save.open(path) as save:
        for read in (
            lambda: save.meta,
            lambda: save.player_id,
            lambda: save.character(50001),
            lambda: save.raw("living"),
            lambda: Save.diff(save, save, scope=("living",)),
        ):
            try:
                read()
            except SaveError:
                pass


def test_a_damaged_save_raises_only_save_errors(tmp_path):
    path = tmp_path / "damaged.ck3"
    for seed in range(CASES):
        path.write_bytes(_damaged(fixture_save(), SAVE_PIECES, seed))
        try:
            _read_everything(path)
        except SaveError:
            pass
        except Exception as exc:  # noqa: BLE001
            pytest.fail(f"seed {seed}: {type(exc).__name__}: {exc}")


def test_a_damaged_scenario_raises_only_scenario_errors():
    for seed in range(CASES):
        text = _damaged(SCENARIO.encode(), SCENARIO_PIECES, seed).decode("utf-8", "replace")
        try:
            parse_scenario(text)
        except ScenarioFileError as exc:
            assert str(exc)
        except Exception as exc:  # noqa: BLE001
            pytest.fail(f"seed {seed}: {type(exc).__name__}: {exc}")


def test_a_very_long_number_in_a_save_is_kept_as_text(tmp_path):
    path = tmp_path / "long.ck3"
    path.write_bytes(fixture_save() + b"\nlong=" + LONG + b"\nafter=1\n")
    with Save.open(path) as save:
        assert save.raw("long") == LONG.decode()
        assert save.raw("after") == 1


@pytest.mark.parametrize("number", ["9" * 5000, "0x" + "f" * 5000])
def test_a_very_long_number_in_a_scenario_is_refused_with_its_line(number):
    source = f"""[[step]]
save = "end"
expect = [ {{ path = ["living", {number}], equals = 1 }} ]
"""
    with pytest.raises(ScenarioFileError, match="too many digits") as caught:
        parse_scenario(source)
    assert [problem.line for problem in caught.value.problems] == [3]


def test_a_long_line_of_underscores_or_digits_is_not_a_number():
    parse_scenario(f'# {"_" * 5000}\nname = "{"1" * 5000}"\n[[step]]\nadvance = 1\n')
