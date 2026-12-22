"""Offline tests for read_values."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
from save_files import fixture_bytes, write_save

from puppetking.save import Save
from puppetking.save_errors import SavePathError
from puppetking.save_values import read_values


@pytest.fixture
def save_path(tmp_path: Path) -> Path:
    return write_save(tmp_path / "a.ck3", fixture_bytes("characters_1066_gamestate.txt"))


def test_reads_paths_character_fields_and_functions_in_order(save_path: Path):
    values = read_values(
        save_path,
        {
            "holder": ("landed_titles", "landed_titles", 4001, "holder"),
            "gold": ("character", "player", "gold"),
            "stewardship": ["character", 50004, "skills", "stewardship"],
            "traits": ("character", "50001", "traits"),
            "date": lambda save: save.meta.date,
        },
    )
    assert list(values.items()) == [
        ("holder", 50001),
        ("gold", 215.5),
        ("stewardship", 8),
        ("traits", ("brave", "compassionate", "charming")),
        ("date", "1066.9.15"),
    ]


def test_whole_character_gives_every_field_but_raw(save_path: Path):
    me = read_values(save_path, {"me": ("character", 50001)})["me"]
    assert me["id"] == 50001
    assert me["stress"] == 35
    assert "raw" not in me


def test_left_out_stress_is_zero_and_dead_character_has_none(save_path: Path):
    values = read_values(
        save_path,
        {"calm": ("character", 50002, "stress"), "dead": ("character", 50090, "stress")},
    )
    assert values == {"calm": 0, "dead": None}


def test_an_open_save_stays_usable_and_each_character_is_parsed_once(save_path: Path, monkeypatch):
    calls: list[int] = []
    original = Save.character

    def counted(self, char_id):
        calls.append(char_id)
        return original(self, char_id)

    monkeypatch.setattr(Save, "character", counted)
    with Save.open(save_path) as save:
        read_values(
            save,
            {
                "gold": ("character", "player", "gold"),
                "piety": ("character", 50001, "piety"),
                "stress": ("character", "50001", "stress"),
            },
        )
        assert calls == [50001]
        assert save._state is not None


def test_player_in_observe_mode_is_explained(tmp_path: Path):
    state = fixture_bytes("characters_1066_gamestate.txt").replace(
        b"character=50001\n\tironman", b"character=4294967295\n\tironman"
    )
    path = write_save(tmp_path / "observe.ck3", state)
    with pytest.raises(SavePathError, match="observe mode") as caught:
        read_values(path, {"gold": ("character", "player", "gold")})
    assert caught.value.__notes__ == ["while reading the value 'gold'"]


@pytest.mark.parametrize(
    "path",
    [
        ("living", 50001, "alive_data", "dread"),
        ("character", 99999, "gold"),
        ("character", 50001, "skills", "singing"),
        ("character", 50003, "skills", "martial"),
    ],
)
def test_missing_value_names_the_entry(save_path: Path, path):
    with pytest.raises(SavePathError) as caught:
        read_values(save_path, {"it": path})
    assert "while reading the value 'it'" in caught.value.__notes__


@pytest.mark.parametrize(
    ("values", "error", "message"),
    [
        ([("gold", ("a",))], TypeError, "mapping"),
        ({}, ValueError, "at least one"),
        ({1: ("a",)}, TypeError, "names must be str"),
        ({" gold": ("a",)}, ValueError, "invalid value name"),
        ({"a\nb": ("a",)}, ValueError, "invalid value name"),
        ({"gold": "living"}, TypeError, "path"),
        ({"gold": 3}, TypeError, "path"),
        ({"gold": ()}, ValueError, "empty path"),
        ({"gold": ("living", True)}, TypeError, "segments"),
        ({"gold": ("character",)}, ValueError, "needs an id"),
        ({"gold": ("character", "me", "gold")}, ValueError, "'player'"),
        ({"gold": ("character", 1, "goldd")}, ValueError, "known fields: id, first_name"),
        ({"gold": ("character", 1, "raw")}, ValueError, "full path"),
        ({"gold": ("character", 1, "gold", "value")}, ValueError, "nothing below"),
    ],
)
def test_invalid_entries_are_refused_before_opening_the_save(values, error, message):
    with pytest.raises(error, match=message):
        read_values("does-not-exist.ck3", values)


def test_import_loads_no_windows_module():
    code = (
        # Python itself may load winreg at startup on Windows
        "import sys; sys.modules.pop('winreg', None); import puppetking.save_values;"
        "sys.exit(any(m in sys.modules for m in ('winreg', 'puppetking.game')))"
    )
    done = subprocess.run([sys.executable, "-c", code], check=False)  # noqa: S603
    assert done.returncode == 0
