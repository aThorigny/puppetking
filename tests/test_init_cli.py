"""The ``init`` command, on temporary folders and without the game."""

from __future__ import annotations

import os
import shlex
from pathlib import Path

import pytest

from puppetking import game as game_mod
from puppetking import init_cli
from puppetking.__main__ import main
from puppetking.scenario import check_setup, load_scenario, parse_scenario

SAVE = b"SAV01001234567800000025\nmeta_data={\n\tmeta_date=1066.9.15\n}\n"
IRONMAN = b"SAV01031234567800000100\n\x00\x01\xff"


class Computer:
    """A CK3 user folder with mods and saves, and another folder where the user works."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.user = root / "ck3"
        self.work = root / "work"
        self.work.mkdir()
        (self.user / "save games").mkdir(parents=True)
        (self.user / "mod").mkdir()
        self.save("Test_1066")
        self.mod("my_mod", "My Mod")

    def save(self, name: str, data: bytes = SAVE) -> None:
        (self.user / "save games" / f"{name}.ck3").write_bytes(data)

    def mod(self, name: str, title: str, extra: str = "") -> Path:
        folder = self.root / "mods" / name
        folder.mkdir(parents=True)
        (self.user / "mod" / f"{name}.mod").write_text(
            f'name="{title}"\npath="{folder.as_posix()}"\n{extra}', encoding="utf-8"
        )
        return folder

    def files(self) -> set[str]:
        return {str(path) for path in self.root.rglob("*")}


@pytest.fixture
def computer(tmp_path, monkeypatch) -> Computer:
    made = Computer(tmp_path)
    monkeypatch.chdir(made.work)
    monkeypatch.delenv("CK3_USER_DIR", raising=False)
    monkeypatch.setattr(game_mod, "default_user_dir", lambda: made.user)
    return made


def _refused(computer: Computer, capsys, *options: str) -> str:
    before = computer.files()
    assert main(["init", *options]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Nothing was written." in captured.err
    assert computer.files() == before
    return captured.err


def test_writes_a_test_that_is_ready_to_run(computer, capsys):
    assert main(["init", "--mod", "mod/my_mod.mod", "--save", "Test_1066"]) == 0
    out = capsys.readouterr().out
    path = computer.work / "my_mod.ck3test.toml"
    assert str(path) in out
    assert out.rstrip().endswith("python -m puppetking run my_mod.ck3test.toml")

    scenario = load_scenario(path)
    check_setup(scenario, computer.user)
    assert scenario.name == "First test of My Mod"
    assert scenario.save == "Test_1066"
    assert scenario.mods == ("mod/my_mod.mod",)
    assert [(step.action, step.value) for step in scenario.steps] == [(None, None), ("advance", 30)]
    for step in scenario.steps:
        assert [item.kind for item in step.expect] == ["no_mod_errors"]
    assert "docs/scenarios.md" in scenario.source

    assert main(["run", "--check", str(path)]) == 0


def test_the_example_in_comments_is_a_valid_test(computer):
    assert main(["init", "--mod", "mod/my_mod.mod", "--save", "Test_1066"]) == 0
    source = (computer.work / "my_mod.ck3test.toml").read_text(encoding="utf-8")
    start = source.index("#[[step]]")
    tried = source[:start] + "\n".join(
        line.removeprefix("#") for line in source[start:].splitlines()
    )
    scenario = parse_scenario(tried)
    assert [step.action for step in scenario.steps] == [None, "advance", "save", "run", "save"]
    [check] = scenario.steps[-1].expect
    assert check.kind != "no_mod_errors"


def test_two_mods_in_load_order(computer, capsys):
    computer.mod("base", "Base Mod")
    options = ["--mod", "mod/base.mod", "--mod", "mod/my_mod.mod", "--save", "Test_1066"]
    assert main(["init", *options]) == 0
    scenario = load_scenario(computer.work / "my_mod.ck3test.toml")
    assert scenario.mods == ("mod/base.mod", "mod/my_mod.mod")
    assert "warning" not in capsys.readouterr().out


def test_says_when_a_needed_mod_was_not_given(computer, capsys):
    computer.mod("submod", "Submod", 'dependencies={ "Base Mod" }\n')
    assert main(["init", "--mod", "mod/submod.mod", "--save", "Test_1066"]) == 0
    assert "warning: Submod asks for 'Base Mod'" in capsys.readouterr().out


def test_never_replaces_a_file(computer, capsys):
    path = computer.work / "my_mod.ck3test.toml"
    path.write_text("mine", encoding="utf-8")
    err = _refused(computer, capsys, "--mod", "mod/my_mod.mod", "--save", "Test_1066")
    assert "already exists" in err
    assert path.read_text(encoding="utf-8") == "mine"


def test_file_that_appears_in_between_is_not_replaced(computer, capsys, monkeypatch):
    path = computer.work / "my_mod.ck3test.toml"

    def meanwhile(*_args, **_kwargs):
        path.write_text("mine", encoding="utf-8")

    monkeypatch.setattr(init_cli, "check_setup", meanwhile)
    assert main(["init", "--mod", "mod/my_mod.mod", "--save", "Test_1066"]) == 1
    assert "already exists" in capsys.readouterr().err
    assert path.read_text(encoding="utf-8") == "mine"


def test_without_a_mod_lists_them(computer, capsys):
    computer.mod("ugc_123", "A Workshop Mod")
    (computer.user / "mod" / "gone.mod").write_text(
        'name="Gone"\npath="mod/nowhere"\n', encoding="utf-8"
    )
    err = _refused(computer, capsys, "--save", "Test_1066")
    assert "mod/my_mod.mod   My Mod" in err
    assert "mod/ugc_123.mod  A Workshop Mod" in err
    assert "mod/gone.mod     (cannot be used" in err


def test_shows_the_command_to_type_next(computer, capsys):
    computer.mod("a's mod", "Another")
    (computer.user / "mod" / "0.mod").write_text('path="mod/nowhere"\n', encoding="utf-8")
    err = _refused(computer, capsys)
    assert """  python -m puppetking init --mod "mod/a's mod.mod" --save NAME\n""" in err
    err = _refused(computer, capsys, "--mod", "mod/my_mod.mod", "--output", "my tests")
    assert (
        '  python -m puppetking init --mod mod/my_mod.mod --save NAME --output "my tests"\n' in err
    )


def test_a_full_disk_leaves_nothing(computer, capsys, monkeypatch):
    real = open

    def full_disk(path, mode):
        f = real(path, mode, buffering=0)
        f.write(b"half")

        class Full:
            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                f.close()

            def write(self, _data):
                raise OSError(28, "No space left on device")

        return Full()

    monkeypatch.setattr(init_cli, "open", full_disk, raising=False)
    assert "No space left" in _refused(
        computer, capsys, "--mod", "mod/my_mod.mod", "--save", "Test_1066"
    )


def test_a_link_is_not_followed(computer, capsys):
    target = computer.root / "elsewhere.toml"
    link = computer.work / "my_mod.ck3test.toml"
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("links are not allowed here")
    if not link.is_symlink():
        pytest.skip("this system does not report links")
    err = _refused(computer, capsys, "--mod", "mod/my_mod.mod", "--save", "Test_1066")
    assert "already exists" in err
    assert not target.exists()


def test_without_any_mod_installed(computer, capsys):
    (computer.user / "mod" / "my_mod.mod").unlink()
    assert "no mod in" in _refused(computer, capsys)
    (computer.user / "mod").rmdir()
    assert "no mod in" in _refused(computer, capsys)


@pytest.mark.parametrize(
    "typed", ["mod/my_mood.mod", "my_mod", "my_mod.mod", "mod/my_mod", r"C:\mods\my_mod.mod"]
)
def test_unknown_mod_gets_close_names(computer, capsys, typed):
    err = _refused(computer, capsys, "--mod", typed, "--save", "Test_1066")
    assert "not found" in err
    assert "did you mean: mod/my_mod.mod" in err


def test_unknown_mod_without_close_name(computer, capsys):
    err = _refused(computer, capsys, "--mod", "mod/zzzzzzzzzzzzzzz.mod", "--save", "Test_1066")
    assert "without --mod" in err


def test_the_name_of_the_file_wins_over_the_case_typed(computer):
    assert main(["init", "--mod", r"mod\MY_MOD.mod", "--save", "Test_1066"]) == 0
    [path] = computer.work.iterdir()
    assert path.name == "my_mod.ck3test.toml"
    assert load_scenario(path).mods == ("mod/my_mod.mod",)


def test_mod_whose_folder_is_gone(computer, capsys):
    (computer.user / "mod" / "gone.mod").write_text('path="mod/nowhere"\n', encoding="utf-8")
    err = _refused(computer, capsys, "--mod", "mod/gone.mod", "--save", "Test_1066")
    assert "not a directory" in err


def test_without_a_save_points_to_the_command(computer, capsys):
    err = _refused(computer, capsys, "--mod", "mod/my_mod.mod")
    assert "python -m puppetking saves" in err


def test_wrong_save_names(computer, capsys):
    err = _refused(computer, capsys, "--mod", "mod/my_mod.mod", "--save", "Test_1067")
    assert "did you mean: Test_1066" in err
    err = _refused(computer, capsys, "--mod", "mod/my_mod.mod", "--save", "Test_1066.ck3")
    assert "give the name without .ck3" in err


def test_save_refused_by_a_launch(computer, capsys):
    computer.save("ironman", IRONMAN)
    err = _refused(computer, capsys, "--mod", "mod/my_mod.mod", "--save", "ironman")
    assert "Ironman save" in err


@pytest.mark.parametrize(
    ("mod", "title", "save"),
    [
        ("mon été à moi", "Mon été", "Partie d'Aliénor (1066)"),
        ("it's [me] #1", "Quotes ' and \\ and {braces}", "it's # a = [save]"),
        ("mod $HOME `x`", "Two\nlines\tand\u2028more", "100% $save"),
        ("-x", '', "-s"),
    ],
)
def test_odd_names_give_a_valid_file(computer, capsys, mod, title, save):
    computer.mod(mod, title)
    computer.save(save)
    assert main(["init", "--mod", f"mod/{mod}.mod", f"--save={save}"]) == 0
    path = computer.work / f"{mod}.ck3test.toml"
    scenario = load_scenario(path)
    check_setup(scenario, computer.user)
    assert (scenario.save, scenario.mods) == (save, (f"mod/{mod}.mod",))
    command = capsys.readouterr().out.rstrip().splitlines()[-1].strip()
    if "'" not in mod:  # shlex reads the quotes as a shell does, without the backslashes
        [*_, typed] = shlex.split(command.replace("\\", "/"))
        assert Path(typed).name == path.name
        assert not typed.startswith("-")


def test_a_name_that_cannot_be_written_is_refused(computer, capsys, monkeypatch):
    monkeypatch.setattr(init_cli, "write_text", lambda *_args: "save = \n")
    err = _refused(computer, capsys, "--mod", "mod/my_mod.mod", "--save", "Test_1066")
    assert "no valid test" in err


@pytest.mark.parametrize("inside", ["ck3", "ck3/mod", "mods/my_mod"])
def test_current_folder_of_the_game_or_of_the_mod(computer, capsys, monkeypatch, inside):
    folder = computer.root / inside
    monkeypatch.chdir(folder)
    options = ["--mod", "mod/my_mod.mod", "--save", "Test_1066"]
    assert "--output" in _refused(computer, capsys, *options)
    assert main(["init", *options, "--output", "."]) == 0
    assert (folder / "my_mod.ck3test.toml").is_file()


def test_output_folder_is_created(computer, capsys):
    options = ["--mod", "mod/my_mod.mod", "--save", "Test_1066"]
    assert main(["init", *options, "--output", "new tests/first"]) == 0
    assert (computer.work / "new tests" / "first" / "my_mod.ck3test.toml").is_file()
    shown = os.path.join("new tests", "first", "my_mod.ck3test.toml")
    assert f'run "{shown}"' in capsys.readouterr().out


def test_output_that_is_a_file(computer, capsys):
    (computer.work / "taken").write_text("mine", encoding="utf-8")
    options = ["--mod", "mod/my_mod.mod", "--save", "Test_1066", "--output", "taken"]
    assert "cannot create" in _refused(computer, capsys, *options)


def test_another_user_folder(computer, capsys, tmp_path):
    (tmp_path / "other place").mkdir()
    other = Computer(tmp_path / "other place")
    other.mod("their_mod", "Theirs")
    options = ["--mod", "mod/their_mod.mod", "--save", "Test_1066"]
    assert "not found" in _refused(computer, capsys, *options)
    assert main(["init", *options, "--user-dir", str(other.user)]) == 0
    out = capsys.readouterr().out.rstrip()
    assert out.endswith(f'run their_mod.ck3test.toml --user-dir "{other.user}"')

    err = _refused(computer, capsys, *options, "--user-dir", str(tmp_path / "typo"))
    assert "CK3 user folder not found" in err
