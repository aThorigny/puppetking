"""Offline unit tests for loading mods in a separate user folder."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from puppetking import game, load_check, separate_load
from puppetking.guardian import Report
from puppetking.mods import ModDescriptorError
from puppetking.separate_load import (
    Playset,
    build_user_folder,
    load_separately,
    normalize_descriptor,
    read_mod,
    read_playset,
)


def _mod(player: Path, name: str, extra: str = "", path: str | None = None) -> None:
    folder = player / "mod" / name
    folder.mkdir(parents=True, exist_ok=True)
    text = f'version="1"\nname="{name.title()}"\n{extra}\npath="{path or f"mod/{name}"}"\n'
    (player / "mod" / f"{name}.mod").write_text(text, encoding="utf-8")


@pytest.fixture(autouse=True)
def _game_is_free(monkeypatch):
    monkeypatch.setattr(game, "is_game_running", lambda: False)


def _tree(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}


@pytest.fixture
def player(tmp_path: Path) -> Path:
    player = tmp_path / "player"
    _mod(player, "one", 'dependencies={ # "No"\n\t"Two"\n\t"Far Away" }')
    _mod(player, "two")
    (player / "pdx_settings.txt").write_text("settings", encoding="utf-8")
    playset = {"enabled_mods": ["mod/two.mod", "mod/one.mod"], "disabled_dlcs": ["dlc/a.dlc"]}
    (player / "dlc_load.json").write_text(json.dumps(playset), encoding="utf-8")
    return player


def _result(**changes) -> load_check.LoadCheckResult:
    values = {
        "exit_code": 0,
        "duration": 30.0,
        "history_done": True,
        "missing_mods": [],
        "errors": [],
        "report": Report(),
    }
    return load_check.LoadCheckResult(**(values | changes))


def test_read_playset(player, tmp_path):
    assert read_playset(player) == Playset(("mod/two.mod", "mod/one.mod"), ("dlc/a.dlc",))
    assert read_playset(tmp_path / "none") == Playset()


@pytest.mark.parametrize("content", ["{", "[]", '{"enabled_mods": "x"}', '{"enabled_mods": [1]}'])
def test_unreadable_playset_is_refused(tmp_path, content):
    (tmp_path / "dlc_load.json").write_text(content, encoding="utf-8")
    with pytest.raises(ValueError, match="cannot read"):
        read_playset(tmp_path)


def test_read_mod(player):
    mod = read_mod(player, "mod\\one.mod")
    assert mod.descriptor == "mod/one.mod"
    assert mod.name == "One"
    assert mod.dependencies == ("Two", "Far Away")
    assert mod.folder == player / "mod" / "one"
    assert read_mod(player, "mod/two.mod").dependencies == ()


@pytest.mark.parametrize(
    "descriptor", ["one.mod", "../one.mod", "mod/../x.mod", "mod/one.txt", "C:/mod/one.mod", ""]
)
def test_descriptor_outside_the_mod_folder_is_refused(descriptor):
    with pytest.raises(ModDescriptorError):
        normalize_descriptor(descriptor)


def test_build_user_folder(player, tmp_path):
    raw = b'\xef\xbb\xbfpath="mod/two"\nname="T\xe9"\nreplace_path="common/x"\n'
    (player / "mod" / "two.mod").write_bytes(raw)
    target = tmp_path / "new"
    build_user_folder(player, target, [read_mod(player, "mod/two.mod")], ["dlc/a.dlc"])

    folder = (player / "mod" / "two").absolute().as_posix().encode()
    assert (target / "mod" / "two.mod").read_bytes() == (
        b'\xef\xbb\xbfpath="' + folder + b'"\nname="T\xe9"\nreplace_path="common/x"\n'
    )
    assert json.loads((target / "dlc_load.json").read_text(encoding="utf-8")) == {
        "enabled_mods": ["mod/two.mod"],
        "disabled_dlcs": ["dlc/a.dlc"],
    }
    assert (target / "pdx_settings.txt").read_text(encoding="utf-8") == "settings"
    assert sorted(p.name for p in (target / "mod").iterdir()) == ["two.mod"]


def test_load_never_writes_to_the_player_folder(player, tmp_path, monkeypatch):
    before = _tree(player)
    seen = {}

    def _check_load(*, output, mods, timeout, user_dir, temporary_user_dir):
        assert temporary_user_dir
        seen.update(mods=mods, timeout=timeout, list=read_playset(user_dir))
        logs = user_dir / "logs"
        logs.mkdir()
        (logs / "error.log").write_text("raw", encoding="utf-8")
        (user_dir / "crashes" / "one").mkdir(parents=True)
        windows = str(user_dir).replace("/", "\\")
        return _result(
            errors=[f"bad {user_dir.as_posix()}/mod/one.mod", f'bad "{windows}\\x"', "other"]
        )

    monkeypatch.setattr(load_check, "check_load", _check_load)
    run = tmp_path / "out" / "001"
    mods = [read_mod(player, "mod/one.mod")]
    result = load_separately(run, player_dir=player, mods=mods, disabled_dlcs=["d"], timeout=9)

    assert seen == {
        "mods": ("mod/one.mod",),
        "timeout": 9,
        "list": Playset(("mod/one.mod",), ("d",)),
    }
    assert result.errors == [
        "bad <CK3 user folder>/mod/one.mod",
        'bad "<CK3 user folder>\\x"',
        "other",
    ]
    assert sorted(p.name for p in run.iterdir()) == ["crashes", "error.log"]
    assert _tree(player) == before


@pytest.mark.parametrize("error", [load_check.LoadTimeout("late"), KeyboardInterrupt()])
def test_interrupted_load_leaves_no_user_folder(player, tmp_path, monkeypatch, error):
    before = _tree(player)

    def _check_load(**kwargs):
        raise error

    monkeypatch.setattr(load_check, "check_load", _check_load)
    with pytest.raises(type(error)):
        load_separately(tmp_path / "run", player_dir=player, mods=[])
    assert not (tmp_path / "run").exists()
    assert _tree(player) == before


def test_folder_is_kept_when_the_game_may_still_run(player, tmp_path, monkeypatch):
    def _check_load(*, output, **kwargs):
        (output / "_guardian_backup").mkdir()
        raise load_check.PilotError("game did not exit")

    monkeypatch.setattr(load_check, "check_load", _check_load)
    with pytest.raises(load_check.PilotError):
        load_separately(tmp_path / "run", player_dir=player, mods=[])
    assert (tmp_path / "run" / "user" / "dlc_load.json").is_file()


def test_output_inside_the_player_folder_is_refused(player):
    before = _tree(player)
    with pytest.raises(ValueError, match="cannot be inside"):
        load_separately(player / "save games" / "x", player_dir=player, mods=[])
    assert _tree(player) == before


def test_changed_player_list_stops_everything(player, tmp_path, monkeypatch):
    def _check_load(**kwargs):
        (player / "dlc_load.json").write_text("{}", encoding="utf-8")
        return _result()

    monkeypatch.setattr(load_check, "check_load", _check_load)
    with pytest.raises(separate_load.PlayerFilesChanged):
        load_separately(tmp_path / "run", player_dir=player, mods=[])
    assert (player / "dlc_load.json").read_text(encoding="utf-8") == "{}"


def test_existing_run_folder_is_refused(player, tmp_path):
    with pytest.raises(FileExistsError):
        load_separately(tmp_path, player_dir=player, mods=[])


@pytest.mark.parametrize("existing", [True, False])
def test_game_writing_to_the_player_logs_stops_everything(player, tmp_path, monkeypatch, existing):
    logs = player / "logs"
    if existing:
        logs.mkdir()
        (logs / "debug.log").write_text("old", encoding="utf-8")

    def _check_load(**kwargs):
        logs.mkdir(exist_ok=True)
        (logs / "debug.log").write_text("ignored -userdir=", encoding="utf-8")
        return _result()

    monkeypatch.setattr(load_check, "check_load", _check_load)
    with pytest.raises(separate_load.PlayerFilesChanged, match="-userdir="):
        load_separately(tmp_path / "run", player_dir=player, mods=[])


def test_missing_settings_are_named(player):
    assert separate_load.missing_settings(player) == []
    (player / "pdx_settings.txt").unlink()
    assert "language" in separate_load.missing_settings(player)[0]
