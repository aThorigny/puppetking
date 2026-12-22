"""Offline unit tests for typed save views (Character, player_id, Save.check)."""

from __future__ import annotations

import dataclasses
import io
import os
import subprocess
import sys
import zipfile
from collections.abc import Mapping
from pathlib import Path

import pytest

import puppetking
from puppetking import (
    Character,
    Save,
    SaveError,
    SaveFormatError,
    SavePathError,
    SoftCheck,
    SoftCheckError,
)
from puppetking import save as save_mod
from puppetking import save_index
from puppetking.paradox_text import Block
from puppetking.save_views import find_character_block, trait_names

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
    name: str = "pk_chars.ck3",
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


def _characters_save(tmp_path: Path) -> Path:
    return _make_save(tmp_path, _load_fixture_lf("characters_1066_gamestate.txt"))


def test_living_character_all_fields(tmp_path: Path):
    save_path = _characters_save(tmp_path)
    with Save.open(save_path) as save:
        char = save.character(50001)
        char_by_str = save.character("50001")

    assert isinstance(char, Character)
    assert char == char_by_str
    assert char.id == 50001
    assert char.first_name == "Berengar"
    assert char.birth == "1032.3.14"
    assert char.alive is True
    assert char.death_date is None
    assert char.dynasty_house == 8001
    assert char.culture == 140
    assert char.faith == 210
    assert char.gold == 215.5
    assert char.prestige == 480.25
    assert char.piety == 125
    assert char.stress == 35
    assert char.health == 4.75
    assert char.traits == ("brave", "compassionate", "charming")
    assert isinstance(char.skills, Mapping)
    assert char.skills == {
        "diplomacy": 8,
        "martial": 11,
        "stewardship": 6,
        "intrigue": 9,
        "learning": 4,
        "prowess": 12,
    }
    assert isinstance(char.raw, Block)
    assert char.raw["first_name"] == "Berengar"
    assert char.raw["alive_data"]["prestige"]["accumulated"] == 600.0

    # Field order matches the documented specification.
    assert [f.name for f in dataclasses.fields(Character)] == [
        "id",
        "first_name",
        "birth",
        "alive",
        "death_date",
        "dynasty_house",
        "culture",
        "faith",
        "gold",
        "prestige",
        "piety",
        "stress",
        "health",
        "traits",
        "skills",
        "raw",
    ]

    # Frozen dataclass and read-only skills mapping.
    with pytest.raises(dataclasses.FrozenInstanceError):
        char.gold = 999  # type: ignore[misc]
    with pytest.raises(TypeError):
        char.skills["diplomacy"] = 99  # type: ignore[index]

    # raw is excluded from __eq__ and __repr__.
    clone_diff_raw = dataclasses.replace(char, raw=Block([("other", 1)]))
    assert char == clone_diff_raw
    assert "raw=" not in repr(char)
    assert "Block(" not in repr(char)


def test_living_character_missing_default_fields(tmp_path: Path):
    save_path = _characters_save(tmp_path)
    with Save.open(save_path) as save:
        edith = save.character(50002)
        odo = save.character(50003)

    assert edith.id == 50002
    assert edith.first_name == "Edith"
    assert edith.birth == "1044.7.8"
    assert edith.alive is True
    assert edith.death_date is None
    assert edith.dynasty_house is None
    assert edith.culture == 140
    assert edith.faith == 210
    assert edith.gold == 0
    assert edith.prestige == 0
    assert edith.piety == 0
    assert edith.stress == 0
    assert edith.health is None
    assert edith.traits == ()
    assert edith.skills == {
        "diplomacy": 5,
        "martial": 0,
        "stewardship": 7,
        "intrigue": 3,
        "learning": 0,
        "prowess": 2,
    }

    assert odo.id == 50003
    assert odo.alive is True
    assert odo.dynasty_house is None
    assert odo.culture is None
    assert odo.faith is None
    assert odo.gold == 0
    assert odo.prestige == 0
    assert odo.piety == 0
    assert odo.stress == 0
    assert odo.health is None
    assert odo.traits == ()
    assert odo.skills == {}

    # Explicit negative/zero values and stray dead_data on a living character.
    custom = _make_save(
        tmp_path,
        (
            "living={\n"
            "\t51001={\n"
            '\t\tfirst_name="Ivo"\n'
            "\t\tdead_data={ date=1060.1.1 }\n"
            "\t\talive_data={\n"
            "\t\t\tgold={ value=-12.5 }\n"
            "\t\t\tprestige={ currency=0 }\n"
            "\t\t\tpiety={ currency=-5 }\n"
            "\t\t\tstress=0\n"
            "\t\t\thealth=0.0\n"
            "\t\t}\n"
            "\t}\n"
            "}\n"
        ),
        name="custom_living.ck3",
    )
    with Save.open(custom) as save:
        ivo = save.character(51001)
    assert ivo.alive is True
    assert ivo.death_date is None
    assert ivo.gold == -12.5
    assert ivo.prestige == 0
    assert ivo.piety == -5
    assert ivo.stress == 0
    assert ivo.health == 0.0


def test_dead_character(tmp_path: Path):
    save_path = _characters_save(tmp_path)
    with Save.open(save_path) as save:
        dead = save.character(50090)

    assert dead.id == 50090
    assert dead.first_name == "Godefroy"
    assert dead.birth == "1001.5.20"
    assert dead.alive is False
    assert dead.death_date == "1061.11.4"
    assert dead.dynasty_house == 8001
    assert dead.culture == 140
    assert dead.faith == 210
    assert dead.gold is None
    assert dead.prestige is None
    assert dead.piety is None
    assert dead.stress is None
    assert dead.health is None
    assert dead.traits == ("temperate", "trusting")
    assert dead.skills == {
        "diplomacy": 10,
        "martial": 13,
        "stewardship": 8,
        "intrigue": 6,
        "learning": 7,
        "prowess": 11,
    }
    assert dead.raw["dead_data"]["reason"] == "death_natural_causes"

    # Even if a dead block contained alive_data, living-only fields stay None.
    weird_dead = _make_save(
        tmp_path,
        (
            "dead_unprunable={\n"
            "\t52001={\n"
            '\t\tfirst_name="Hugo"\n'
            "\t\talive_data={ gold={ value=99 } stress=10 health=3.0 }\n"
            "\t\tdead_data={ date=1059.4.2 }\n"
            "\t}\n"
            "}\n"
        ),
        name="weird_dead.ck3",
    )
    with Save.open(weird_dead) as save:
        hugo = save.character(52001)
    assert hugo.alive is False
    assert hugo.death_date == "1059.4.2"
    assert hugo.gold is None
    assert hugo.prestige is None
    assert hugo.piety is None
    assert hugo.stress is None
    assert hugo.health is None


def test_unknown_character_id_and_invalid_ids(tmp_path: Path):
    save_path = _characters_save(tmp_path)
    with Save.open(save_path) as save:
        with pytest.raises(SavePathError) as exc_info:
            save.character(99999)
        assert isinstance(exc_info.value, LookupError)
        assert isinstance(exc_info.value, SaveError)
        assert str(exc_info.value) == (
            "character 99999 does not exist or was pruned by the game"
        )

        with pytest.raises(SavePathError) as str_exc:
            save.character("99999")
        assert str(str_exc.value) == (
            "character 99999 does not exist or was pruned by the game"
        )

        for bad_type in (None, True, False, 1.5):
            with pytest.raises(TypeError):
                save.character(bad_type)  # type: ignore[arg-type]

        for bad_str in ("", "abc", " 50001", "50_001", "+50001"):
            with pytest.raises(ValueError):
                save.character(bad_str)


def test_traits_lookup_and_trait_names_helper(tmp_path: Path):
    lookup = ["brave", "temperate", "compassionate", "trusting"]
    assert trait_names([], lookup) == ()
    assert trait_names((3, 0, 2), lookup) == ("trusting", "brave", "compassionate")

    # Out-of-bounds positive and negative indexes raise SaveFormatError, not IndexError.
    for bad_idx in (4, 99, -1):
        with pytest.raises(SaveFormatError) as exc_info:
            trait_names([0, bad_idx], lookup)
        assert str(bad_idx) in str(exc_info.value)
        assert "traits_lookup" in str(exc_info.value)

    for non_int in ("0", True, 1.5):
        with pytest.raises(SaveFormatError):
            trait_names([non_int], lookup)  # type: ignore[list-item]

    with pytest.raises(SaveFormatError):
        trait_names([0], [123])  # type: ignore[list-item]

    # Out-of-bounds trait index inside a save raises SaveFormatError.
    oob_save = _make_save(
        tmp_path,
        (
            'traits_lookup={ "brave" "shy" }\n'
            "living={\n"
            "\t60001={ traits={ 0 5 } }\n"
            "}\n"
        ),
        name="oob_traits.ck3",
    )
    with Save.open(oob_save) as save:
        with pytest.raises(SaveFormatError) as oob_exc:
            save.character(60001)
        assert "5" in str(oob_exc.value)
        assert "traits_lookup" in str(oob_exc.value)

    # Empty traits_lookup={} with a trait index raises SaveFormatError.
    empty_lookup_save = _make_save(
        tmp_path,
        "traits_lookup={ }\nliving={ 60002={ traits={ 0 } } }\n",
        name="empty_lookup.ck3",
    )
    with Save.open(empty_lookup_save) as save:
        with pytest.raises(SaveFormatError):
            save.character(60002)

    # Missing traits_lookup: fails if traits are present, succeeds if none.
    no_lookup_save = _make_save(
        tmp_path,
        (
            "living={\n"
            "\t60003={ traits={ 0 } }\n"
            "\t60004={ first_name=\"Plain\" }\n"
            "}\n"
        ),
        name="no_lookup.ck3",
    )
    with Save.open(no_lookup_save) as save:
        assert save.character(60004).traits == ()
        with pytest.raises(SaveFormatError) as missing_exc:
            save.character(60003)
        assert "traits_lookup" in str(missing_exc.value)

    # Non-list traits_lookup raises SaveFormatError.
    bad_lookup_save = _make_save(
        tmp_path,
        "traits_lookup={ a=1 }\nliving={ 60005={ traits={ 0 } } }\n",
        name="bad_lookup.ck3",
    )
    with Save.open(bad_lookup_save) as save:
        with pytest.raises(SaveFormatError):
            save.character(60005)

    # No global cache of traits_lookup across saves.
    save_a = _make_save(
        tmp_path,
        'traits_lookup={ "alpha" }\nliving={ 60010={ traits={ 0 } } }\n',
        name="lookup_a.ck3",
    )
    save_b = _make_save(
        tmp_path,
        'traits_lookup={ "beta" }\nliving={ 60010={ traits={ 0 } } }\n',
        name="lookup_b.ck3",
    )
    with Save.open(save_a) as sa, Save.open(save_b) as sb:
        assert sa.character(60010).traits == ("alpha",)
        assert sb.character(60010).traits == ("beta",)


def test_skills_order_and_validation(tmp_path: Path):
    save_path = _characters_save(tmp_path)
    with Save.open(save_path) as save:
        char = save.character(50001)

    assert list(char.skills.keys()) == [
        "diplomacy",
        "martial",
        "stewardship",
        "intrigue",
        "learning",
        "prowess",
    ]
    assert list(char.skills.values()) == [8, 11, 6, 9, 4, 12]

    # Empty skill={} block becomes an empty mapping.
    empty_skill = _make_save(
        tmp_path,
        "living={ 61001={ skill={ } } }\n",
        name="empty_skill.ck3",
    )
    with Save.open(empty_skill) as save:
        assert save.character(61001).skills == {}

    # Wrong count, non-list, or non-int elements raise SaveFormatError.
    for idx, state in enumerate(
        (
            "living={ 61002={ skill={ 1 2 3 4 5 } } }\n",
            "living={ 61002={ skill={ 1 2 3 4 5 6 7 } } }\n",
            "living={ 61002={ skill=42 } }\n",
            'living={ 61002={ skill={ 1 2 3 "four" 5 6 } } }\n',
            "living={ 61002={ skill={ 1 2 3 yes 5 6 } } }\n",
        )
    ):
        bad_path = _make_save(tmp_path, state, name=f"bad_skill_{idx}.ck3")
        with Save.open(bad_path) as save:
            with pytest.raises(SaveFormatError):
                save.character(61002)


def test_malformed_character_fields_raise_format_error(tmp_path: Path):
    cases = (
        "living={ 62001=42 }\n",
        "living={ 62001={ first_name={ nested=1 } } }\n",
        'living={ 62001={ culture="bad" } }\n',
        "living={ 62001={ culture=yes } }\n",
        'living={ 62001={ alive_data={ gold={ value="lots" } } } }\n',
        "living={ 62001={ traits=99 } }\n",
    )
    for idx, state in enumerate(cases):
        bad_path = _make_save(tmp_path, state, name=f"bad_field_{idx}.ck3")
        with Save.open(bad_path) as save:
            with pytest.raises(SaveFormatError):
                save.character(62001)


def test_find_character_block_helper(tmp_path: Path):
    save_path = _characters_save(tmp_path)
    with Save.open(save_path) as save:
        section_live, block_live = find_character_block(save, 50001)
        assert section_live == "living"
        assert isinstance(block_live, Block)
        assert block_live["first_name"] == "Berengar"

        section_dead, block_dead = find_character_block(save, "50090")
        assert section_dead == "dead_unprunable"
        assert isinstance(block_dead, Block)
        assert block_dead["first_name"] == "Godefroy"

        with pytest.raises(SavePathError) as exc_info:
            find_character_block(save, 77777)
        assert str(exc_info.value) == (
            "character 77777 does not exist or was pruned by the game"
        )


def test_player_id(tmp_path: Path):
    save_path = _characters_save(tmp_path)
    with Save.open(save_path) as save:
        assert save.player_id == 50001
        me = save.character(save.player_id)
        assert me.first_name == "Berengar"
        assert me.alive is True

    observe_save = _make_save(
        tmp_path,
        'played_character={ name="UNKNOWN" character=4294967295 player=1 }\n',
        name="observe.ck3",
    )
    with Save.open(observe_save) as save:
        assert save.player_id is None
        assert save.get("played_character", "character") == 4294967295

    no_played = _make_save(
        tmp_path,
        "date=1066.9.15\nliving={ 50001={ first_name=\"Berengar\" } }\n",
        name="no_played.ck3",
    )
    with Save.open(no_played) as save:
        assert save.player_id is None

    empty_played = _make_save(
        tmp_path,
        "played_character={ ironman=no }\n",
        name="empty_played.ck3",
    )
    with Save.open(empty_played) as save:
        assert save.player_id is None

    bad_played = _make_save(
        tmp_path,
        'played_character={ character="not_an_int" }\n',
        name="bad_played.ck3",
    )
    with Save.open(bad_played) as save:
        with pytest.raises(SaveFormatError):
            _ = save.player_id


def test_save_check_collects_failures(tmp_path: Path):
    save_path = _characters_save(tmp_path)
    with Save.open(save_path) as save:
        c1 = save.check()
        c2 = save.check()
        assert isinstance(c1, SoftCheck)
        assert c1 is not c2

        me = save.character(save.player_id)
        with save.check() as check:
            check.true(me.alive, "alive")
            check.at_least(me.gold, 100, "gold")

        with pytest.raises(SoftCheckError) as exc_info:
            with save.check() as check:
                check.true(me.alive, "alive")
                check.at_least(me.gold, 500, "gold after event")
                check.contains(me.traits, "deceitful", "deceitful trait")

    assert isinstance(exc_info.value, AssertionError)
    msg = str(exc_info.value)
    assert "2 of 3 checks failed:" in msg
    assert "gold after event" in msg
    assert "deceitful trait" in msg


def test_character_lazy_indexing_and_parsing_spy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    save_path = _characters_save(tmp_path)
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

    # Living character: only top-level and living indexed; only character + traits_lookup parsed.
    with Save.open(save_path) as save:
        char = save.character(50001)
        assert char.first_name == "Berengar"
        assert char.traits == ("brave", "compassionate", "charming")

        data = save._gamestate()
        top_span = (0, len(data))
        (living_entry,) = [e for e in save._index_cache[top_span] if e.key == "living"]
        living_span = (living_entry.start + 1, living_entry.end - 1)
        (traits_entry,) = [e for e in save._index_cache[top_span] if e.key == "traits_lookup"]
        (c50001_entry,) = [e for e in save._index_cache[living_span] if e.key == "50001"]

        assert indexed_spans == [top_span, living_span]
        assert parsed_spans == [
            (c50001_entry.start, c50001_entry.end),
            (traits_entry.start, traits_entry.end),
        ]

        # Sibling top-level blocks and other characters were never indexed.
        for key in ("dead_unprunable", "landed_titles", "dynasties", "played_character"):
            (sibling,) = [e for e in save._index_cache[top_span] if e.key == key]
            assert (sibling.start + 1, sibling.end - 1) not in save._index_cache
        (c50004_entry,) = [e for e in save._index_cache[living_span] if e.key == "50004"]
        assert (c50004_entry.start + 1, c50004_entry.end - 1) not in save._index_cache

    # Dead character on a save with only dead_unprunable: only top-level + dead_unprunable.
    indexed_spans.clear()
    parsed_spans.clear()
    dead_only_save = _make_save(
        tmp_path,
        (
            'traits_lookup={ "brave" "temperate" }\n'
            "dead_unprunable={\n"
            '\t50090={ first_name="Godefroy" traits={ 1 } dead_data={ date=1061.11.4 } }\n'
            '\t50091={ first_name="Aveline" dead_data={ date=1055.6.30 } }\n'
            "}\n"
            "landed_titles={ 4001={ key=\"d_montvert\" } }\n"
        ),
        name="dead_only.ck3",
    )
    with Save.open(dead_only_save) as save:
        dead = save.character(50090)
        assert dead.alive is False
        assert dead.traits == ("temperate",)

        data = save._gamestate()
        top_span = (0, len(data))
        (dead_entry,) = [e for e in save._index_cache[top_span] if e.key == "dead_unprunable"]
        dead_span = (dead_entry.start + 1, dead_entry.end - 1)
        (traits_entry,) = [e for e in save._index_cache[top_span] if e.key == "traits_lookup"]
        (c50090_entry,) = [e for e in save._index_cache[dead_span] if e.key == "50090"]

        assert indexed_spans == [top_span, dead_span]
        assert parsed_spans == [
            (c50090_entry.start, c50090_entry.end),
            (traits_entry.start, traits_entry.end),
        ]

    # Dead character when living also exists: only top-level, living, dead_unprunable indexed.
    indexed_spans.clear()
    parsed_spans.clear()
    with Save.open(save_path) as save:
        dead = save.character(50090)
        assert dead.alive is False

        data = save._gamestate()
        top_span = (0, len(data))
        (living_entry,) = [e for e in save._index_cache[top_span] if e.key == "living"]
        living_span = (living_entry.start + 1, living_entry.end - 1)
        (dead_entry,) = [e for e in save._index_cache[top_span] if e.key == "dead_unprunable"]
        dead_span = (dead_entry.start + 1, dead_entry.end - 1)
        (traits_entry,) = [e for e in save._index_cache[top_span] if e.key == "traits_lookup"]
        (c50090_entry,) = [e for e in save._index_cache[dead_span] if e.key == "50090"]

        assert indexed_spans == [top_span, living_span, dead_span]
        assert parsed_spans == [
            (c50090_entry.start, c50090_entry.end),
            (traits_entry.start, traits_entry.end),
        ]


def test_character_on_zip_save(tmp_path: Path):
    meta_bytes = _load_fixture_lf("plain_1066_meta.txt")
    state_bytes = _load_fixture_lf("characters_1066_gamestate.txt")
    zip_path = tmp_path / "zip_chars.ck3"
    zip_path.write_bytes(
        _make_header(len(meta_bytes), kind="02")
        + meta_bytes
        + _build_zip({"gamestate": state_bytes})
    )

    with Save.open(zip_path) as save:
        assert save.compressed is True
        assert save.player_id == 50001
        me = save.character(save.player_id)
        assert me.first_name == "Berengar"
        assert me.gold == 215.5
        assert me.traits == ("brave", "compassionate", "charming")
        with save.check() as check:
            check.equal(me.faith, 210, "faith")

    assert save._state is None
    assert save._index_cache == {}


def test_character_export_and_import_without_winreg(tmp_path: Path):
    assert "Character" in puppetking.__all__
    assert puppetking.__all__ == sorted(puppetking.__all__)

    save_path = _characters_save(tmp_path)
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
        "from puppetking import Character, Save\n"
        "assert 'winreg' not in sys.modules\n"
        "assert 'puppetking.game' not in sys.modules\n"
        f"with Save.open({str(save_path)!r}) as save:\n"
        "    me = save.character(save.player_id)\n"
        "    assert isinstance(me, Character)\n"
        "    assert me.first_name == 'Berengar'\n"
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
