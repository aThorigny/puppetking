"""Offline unit tests for ``python -m puppetking errors`` (the game is replaced)."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from puppetking import __main__ as main_mod
from puppetking import game, load_check, mod_cli
from puppetking.error_groups import group_errors
from puppetking.guardian import Report


def _error(text: str, file: str | None = None, time: str = "10:00:00") -> str:
    where = f' in file: "{file}" near line: 3' if file else ""
    return f'[{time}][E][x.cpp:1]: Error: "{text}"{where}'


class Loader:
    """Stands for ``load_separately``: records the lists and gives a chosen result."""

    def __init__(self):
        self.lists: list[list[str]] = []
        self.errors: list[str] = []
        self.changes: dict = {}
        self.raises: BaseException | None = None

    def __call__(self, run_dir, *, player_dir, mods, disabled_dlcs, timeout, wait):
        self.lists.append([mod.descriptor for mod in mods])
        Path(run_dir).mkdir(parents=True)
        if self.raises is not None:
            raise self.raises
        values = {"exit_code": 0, "duration": 36.0, "history_done": True, "missing_mods": []}
        return load_check.LoadCheckResult(
            **(values | {"errors": self.errors, "report": Report()} | self.changes)
        )


@pytest.fixture
def player(tmp_path, monkeypatch) -> Path:
    player = tmp_path / "player"
    for name in ("one", "two"):
        folder = player / "mod" / name / "common"
        folder.mkdir(parents=True)
        (folder / "shared.txt").write_text("", encoding="utf-8")
        (folder / f"{name}.txt").write_text("", encoding="utf-8")
        (player / "mod" / f"{name}.mod").write_text(
            f'name="Mod {name}"\npath="mod/{name}"\n', encoding="utf-8"
        )
    playset = {"enabled_mods": ["mod/one.mod", "mod/lost.mod", "mod/two.mod"]}
    (player / "dlc_load.json").write_text(json.dumps(playset), encoding="utf-8")
    settings = tmp_path / "ck3" / "launcher" / "launcher-settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text('{"rawVersion": "v1.21.1.1"}', encoding="utf-8")
    monkeypatch.setattr(game, "find_user_dir", lambda: player)
    monkeypatch.setattr(game, "find_exe", lambda: tmp_path / "ck3" / "binaries" / "ck3.exe")
    monkeypatch.chdir(tmp_path)
    return player


@pytest.fixture
def loader(monkeypatch) -> Loader:
    loader = Loader()
    monkeypatch.setattr(mod_cli, "load_separately", loader)
    return loader


def _run(capsys, *argv: str) -> tuple[int, str, str]:
    code = main_mod.main(["errors", *argv])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_current_list_grouped_by_mod(player, loader, capsys):
    loader.errors = [
        _error("no file"),
        _error("base", "common/base.txt"),
        _error("both", "common/shared.txt"),
        _error("mine", "common/two.txt"),
        _error("mine", "common/two.txt", "10:00:05"),
    ]
    code, out, err = _run(capsys)

    assert code == 0
    assert loader.lists == [["mod/one.mod", "mod/two.mod"]]
    assert "mod left out" in err and "mod/lost.mod" in err
    assert "pdx_settings.txt was not found" in err
    assert "4 different errors in 36 s." in out
    both = "File present in several mods: Mod one (mod/one.mod) and Mod two (mod/two.mod)"
    titles = [both, "\nMod two (mod/two.mod)", "No file named", "File not found in any of these"]
    assert [out.index(title) for title in titles] == sorted(out.index(title) for title in titles)
    assert '    (x2) [E][x.cpp:1]: Error: "mine" in file' in out
    listed = Path("puppetking-results/errors/001/errors.txt").read_text(encoding="utf-8")
    assert "Mod two (mod/two.mod)" in listed


def test_chosen_mods_and_no_mods(player, loader, capsys):
    assert _run(capsys, "--mod", "mod\\two.mod", "--mod", "mod/one.mod")[0] == 0
    assert _run(capsys, "--no-mods")[0] == 0
    assert loader.lists == [["mod/two.mod", "mod/one.mod"], []]
    assert Path("puppetking-results/errors/002").is_dir()


def test_unknown_chosen_mod_is_an_error(player, loader, capsys):
    code, _, err = _run(capsys, "--mod", "mod/lost.mod")
    assert code == 2
    assert "mod/lost.mod" in err
    assert loader.lists == []


def test_baseline_shows_only_new_errors(player, loader, capsys):
    loader.errors = [_error("old"), _error("often")]
    code, out, _ = _run(capsys, "--no-mods", "--save-baseline", "base.json")
    assert code == 0
    assert "Baseline saved" in out
    assert json.loads(Path("base.json").read_text(encoding="utf-8"))["game_version"] == "1.21.1.1"

    code, out, _ = _run(capsys, "--mod", "mod/one.mod", "--baseline", "base.json")
    assert code == 0
    assert "0 new errors" in out

    loader.errors = [_error("often"), _error("often"), _error("fresh", "common/one.txt")]
    code, out, _ = _run(capsys, "--mod", "mod/one.mod", "--baseline", "base.json")
    assert code == 1
    assert "1 new error since" in out
    assert "(0 known, 1 more frequent, 1 gone)" in out
    assert "(x2, 1 in the baseline)" in out
    assert '"old"' not in out


def test_existing_baseline_is_refused_before_the_launch(player, loader, capsys):
    Path("base.json").write_text("mine", encoding="utf-8")
    code, _, err = _run(capsys, "--save-baseline", "base.json")
    assert (code, loader.lists) == (2, [])
    assert "--overwrite" in err
    assert _run(capsys, "--save-baseline", "base.json", "--overwrite")[0] == 0
    assert json.loads(Path("base.json").read_text(encoding="utf-8"))["mods"] == [
        "mod/one.mod",
        "mod/two.mod",
    ]


def test_baseline_of_another_game_version_warns(player, loader, capsys):
    base = {"format": 1, "created": "x", "game_version": "1.20.0", "errors": []}
    Path("base.json").write_text(json.dumps(base), encoding="utf-8")
    _, _, err = _run(capsys, "--baseline", "base.json")
    assert "made with CK3 1.20.0, this is 1.21.1.1" in err


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"exit_code": 3}, "exit code 3"),
        ({"history_done": False}, "before the end of loading"),
        ({"log_written": False}, "no debug.log"),
        ({"missing_mods": ["mod/one.mod"]}, "did not load mod/one.mod"),
    ],
)
def test_incomplete_load_saves_no_baseline(player, loader, capsys, changes, message):
    loader.errors, loader.changes = [_error("seen")], changes
    code, out, err = _run(capsys, "--save-baseline", "base.json")
    assert code == 2
    assert message in err
    assert '"seen"' in out
    assert not Path("base.json").exists()


@pytest.mark.parametrize(
    ("error", "code", "message"),
    [
        (load_check.LoadTimeout("too long"), 2, "too long (logs in "),
        (game.PilotError("CK3 is already running"), 2, "already running"),
        (KeyboardInterrupt(), 130, "Stopped"),
    ],
)
def test_failed_launch(player, loader, capsys, error, code, message):
    loader.raises = error
    result, _, err = _run(capsys)
    assert result == code
    assert message in err


def test_long_lists_and_long_entries_are_cut():
    lines = [_error(f"e{chr(65 + i)}", "common/a.txt") for i in range(5)]
    lines[0] += "".join(f"\n detail {i}" for i in range(9))
    groups = group_errors("\n".join(lines).split("\n"))
    text = "\n".join(mod_cli.format_groups(groups, {}, limit=3))
    assert "detail 4" in text and "detail 5" not in text
    assert text.endswith("... and 2 more.")
    assert "more." not in "\n".join(mod_cli.format_groups(groups, {}))


def test_run_folders_never_reuse_a_number(tmp_path):
    for name in ("001", "007", "notes"):
        (tmp_path / name).mkdir()
    assert mod_cli.next_run_folder(tmp_path).name == "008"
    assert mod_cli.next_run_folder(tmp_path / "none").name == "001"


def test_timeout_must_be_positive(player, capsys):
    with pytest.raises(SystemExit):
        main_mod.main(["errors", "--timeout", "0"])


def test_default_streams(player, loader):
    out = io.StringIO()
    args = main_mod.argparse.Namespace(
        command="errors",
        baseline=None, save_baseline=None, overwrite=False, no_mods=True, mod=None,
        output="o", timeout=5, wait=0,
    )
    assert mod_cli.run_command(args, out=out) == 0
    assert "0 different errors" in out.getvalue()
