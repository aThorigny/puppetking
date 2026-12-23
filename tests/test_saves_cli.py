"""The ``saves`` command, on temporary folders and without the game."""

from __future__ import annotations

import os
import types
from pathlib import Path

import pytest

from puppetking import game as game_mod
from puppetking import saves_cli, starting_save
from puppetking.__main__ import main
from puppetking.save import Save
from puppetking.save_errors import SaveFormatError
from puppetking.starting_save import SaveRefused, check_starting_save
from save_files import write_save

META = b"meta_data={\n\tmeta_date=1066.9.15\n}\n"
TEXT = f"SAV01001234567800000{len(META):03x}\n".encode() + META
ZIPPED = f"SAV01021234567800000{len(META):03x}\n".encode() + META + b"PK\x03\x04\xff"
BINARY = b"SAV01011234567800000100\n\x00\x01\xff"
IRONMAN = b"SAV01031234567800000100\n\x00\x01\xff"


@pytest.fixture
def saves(tmp_path, monkeypatch) -> Path:
    folder = tmp_path / "ck3" / "save games"
    folder.mkdir(parents=True)
    monkeypatch.delenv("CK3_USER_DIR", raising=False)
    monkeypatch.setattr(game_mod, "default_user_dir", lambda: folder.parent)

    def no_check():
        raise AssertionError("this command does not care whether the game is running")

    monkeypatch.setattr(game_mod, "is_game_running", no_check)
    return folder


def _add(folder: Path, name: str, data: bytes = TEXT, age: int = 0) -> Path:
    path = folder / f"{name}.ck3"
    path.write_bytes(data)
    os.utime(path, (1_780_000_000 - age * 60,) * 2)
    return path


def _files(root: Path) -> dict[str, tuple[bytes, int]]:
    return {
        str(path): (path.read_bytes(), path.stat().st_mtime_ns)
        for path in root.rglob("*")
        if path.is_file()
    }


def _line(output: str, name: str) -> str:
    [line] = [line for line in output.splitlines() if line.endswith(f"  {name}")]
    return line


def test_each_kind_newest_first(saves, capsys):
    _add(saves, "from the menu", ZIPPED, age=1)
    _add(saves, "écrit_à_la_console", TEXT, age=0)
    _add(saves, "autosave", BINARY, age=2)
    _add(saves, "ironman", IRONMAN, age=3)
    _add(saves, "newer kind", b"SAV01051234567800000100\nPK\x03\x04", age=4)
    _add(saves, "damaged", b"\x00\x01\x02", age=5)
    _add(saves, "empty", b"", age=6)
    _add(saves, "no header", b"meta_date=1066.9.15\n", age=7)
    (saves / "notes.txt").write_text("not a save", encoding="utf-8")
    (saves / "folder.ck3").mkdir()
    before = _files(saves.parent)

    assert main(["saves"]) == 0

    out = capsys.readouterr().out
    names = ["écrit_à_la_console", "from the menu", "autosave", "ironman", "newer kind"]
    names += ["damaged", "empty", "no header"]
    assert [line for line in out.splitlines() if line[2:4] == "20"] == [
        _line(out, name) for name in names
    ]
    assert "  usable  " in _line(out, "écrit_à_la_console")
    assert "  usable  " in _line(out, "from the menu")
    for name in ("autosave", "no header"):
        assert "  usable, not readable by Save.open  " in _line(out, name)
    for name in ("ironman", "newer kind", "damaged", "empty"):
        assert "  refused  " in _line(out, name)
    assert "Ironman save (kind 03" in out
    assert "unsupported save kind 05" in out
    assert out.count("not a CK3 save") == 2
    assert "notes" not in out
    assert "folder.ck3" not in out
    assert "4 usable out of 8." in out
    assert "--save" in out
    assert _files(saves.parent) == before


@pytest.mark.parametrize(
    "data", [TEXT, ZIPPED, BINARY, IRONMAN, b"", b"\x00", b"SAV0105" + b"0" * 16 + b"\n"]
)
def test_same_answer_as_a_launch(saves, tmp_path, monkeypatch, data):
    path = _add(saves, "tried", data)
    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)
    monkeypatch.setenv("CK3_EXE", str(tmp_path / "ck3.exe"))

    class Reached(Exception):
        pass

    def reached(*_args):
        raise Reached

    monkeypatch.setattr(game_mod.shutil, "disk_usage", reached)
    [listed] = saves_cli.list_saves(saves.parent)
    expected = Reached if listed.checked is not None else game_mod.PilotError
    with pytest.raises(expected) as caught:
        game_mod.Game.launch("tried", output=tmp_path / "out")
    if listed.checked is None:
        assert str(caught.value) in (listed.problem, f"{listed.problem}: {path}")


def test_readable_means_that_save_open_accepts_the_header(tmp_path):
    good = write_save(tmp_path / "good.ck3", "date=1066.9.15\n")
    assert check_starting_save(good).readable
    Save.open(good)
    cut = tmp_path / "cut.ck3"
    data = good.read_bytes()
    cut.write_bytes(data[: data.index(b"meta_date=1066.9.15") + 25])
    assert not check_starting_save(cut).readable
    with pytest.raises(SaveFormatError):
        Save.open(cut)


def test_reads_at_most_4_kb(saves, monkeypatch):
    _add(saves, "big", TEXT + b"x" * 100_000)
    asked = []
    real_open = open

    def counting_open(path, mode="r", *args, **kwargs):
        file = real_open(path, mode, *args, **kwargs)
        assert kwargs.get("buffering") == 0, "a buffer would read more than asked"
        real_read = file.read

        class Counted:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                file.close()

            def read(self, size):
                data = real_read(size)
                asked.append(len(data))
                return data

        return Counted()

    monkeypatch.setattr(starting_save, "open", counting_open, raising=False)
    saves_cli.list_saves(saves.parent)
    assert sum(asked) == 4096


def test_a_file_that_cannot_be_read_does_not_stop_the_list(saves, monkeypatch, capsys):
    _add(saves, "good")
    _add(saves, "locked", age=1)
    real = starting_save.read_header

    def read_header(path):
        if Path(path).stem == "locked":
            raise PermissionError(13, "Permission denied")
        return real(path)

    monkeypatch.setattr(starting_save, "read_header", read_header)
    assert main(["saves"]) == 0
    out = capsys.readouterr().out
    assert "  cannot be read  " in _line(out, "locked")
    assert "Permission denied" in out
    assert "1 usable out of 2." in out


def test_a_save_kept_in_onedrive_is_not_downloaded(saves, monkeypatch, capsys):
    path = _add(saves, "in the cloud")
    _add(saves, "here", age=1)
    real = Path.stat

    def stat(self, **kwargs):
        found = real(self, **kwargs)
        if self != path:
            return found
        return types.SimpleNamespace(
            st_mode=found.st_mode, st_mtime=found.st_mtime, st_file_attributes=0x400000 | 0x20
        )

    monkeypatch.setattr(Path, "stat", stat)
    monkeypatch.setattr(Path, "is_file", lambda self: self.suffix == ".ck3")
    real_check = saves_cli.check_starting_save

    def check(wanted):
        assert wanted != path, "opening the file would download it"
        return real_check(wanted)

    monkeypatch.setattr(saves_cli, "check_starting_save", check)
    assert main(["saves"]) == 0
    out = capsys.readouterr().out
    assert "not downloaded" in _line(out, "in the cloud")
    assert "Always keep on this device" in out
    assert "1 usable out of 2." in out


def test_twenty_newest_unless_all(saves, capsys):
    for age in range(23):
        _add(saves, f"save_{age:02}", age=age)
    assert main(["saves"]) == 0
    out = capsys.readouterr().out
    assert "save_19" in out
    assert "save_20" not in out
    assert "3 older not shown: add --all" in out
    assert "23 usable out of 23." in out

    assert main(["saves", "--all"]) == 0
    out = capsys.readouterr().out
    assert "save_22" in out
    assert "not shown" not in out


def test_only_refused_saves_says_how_to_make_one(saves, capsys):
    _add(saves, "ironman", IRONMAN)
    assert main(["saves"]) == 0
    out = capsys.readouterr().out
    assert "0 usable out of 1." in out
    assert "To make a save:" in out


@pytest.mark.parametrize("missing", [False, True])
def test_no_save(saves, capsys, missing):
    if missing:
        saves.rmdir()
    assert main(["saves"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "No save in" in captured.err
    assert "To make a save:" in captured.err
    assert "Steam Cloud" in captured.err


def test_another_user_folder(saves, tmp_path, capsys):
    other = tmp_path / "other" / "save games"
    other.mkdir(parents=True)
    _add(other, "elsewhere")
    _add(saves, "usual")
    assert main(["saves", "--user-dir", str(other.parent)]) == 0
    out = capsys.readouterr().out
    assert "elsewhere" in out
    assert "usual" not in out

    assert main(["saves", "--user-dir", str(tmp_path / "typo")]) == 1
    assert "CK3 user folder not found" in capsys.readouterr().err


def test_no_user_folder_at_all(saves, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(game_mod, "default_user_dir", lambda: tmp_path / "never")
    assert main(["saves"]) == 1
    assert "Start Crusader Kings III once" in capsys.readouterr().err


def test_a_folder_the_game_would_not_use_is_refused(saves, monkeypatch, tmp_path, capsys):
    (tmp_path / "variable").mkdir()
    monkeypatch.setenv("CK3_USER_DIR", str(tmp_path / "variable"))
    assert main(["saves"]) == 1
    assert "--user-dir" in capsys.readouterr().err


def test_a_strange_date_does_not_stop_the_list(saves):
    _add(saves, "good")
    [save] = saves_cli.list_saves(saves.parent)
    odd = saves_cli.ListedSave(save.name, float("inf"), save.checked)
    assert "unknown date" in saves_cli.format_saves([odd])[0]


def test_refusal_keeps_the_reason_apart_from_the_path(tmp_path):
    path = _add(tmp_path, "bad", b"nothing")
    with pytest.raises(SaveRefused) as caught:
        check_starting_save(path)
    assert str(path) in str(caught.value)
    assert str(path) not in caught.value.reason
