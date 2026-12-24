"""Offline tests for mod descriptor resolution and mod error filtering."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from puppetking.mods import ModDescriptorError, mod_dir, mod_errors


def _make_mod(mod_root: Path) -> Path:
    script = mod_root / "common" / "scripted_effects" / "a.txt"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text("# test effect\n", encoding="utf-8")
    return mod_root


def test_mod_errors_filters_by_mod_files_and_preserves_order_and_duplicates(tmp_path: Path):
    mod_root = _make_mod(tmp_path / "my_mod")
    outside = tmp_path / "outside.txt"
    outside.write_text("secret\n", encoding="utf-8")

    mod_line_posix = 'Error: "x" in file: "common/scripted_effects/a.txt" near line: 2'
    mod_line_win = r'Error: "y" in file: "common\scripted_effects\a.txt" near line: 5'
    vanilla_line = 'Error: "z" in file: "common/other/b.txt" near line: 1'
    no_file_line = "Error: something happened without a file path"
    traversal_line = 'Error: "t" in file: "../outside.txt" near line: 1'
    nested_traversal = 'Error: "t2" in file: "common/../../outside.txt" near line: 1'
    abs_file = (mod_root / "common" / "scripted_effects" / "a.txt").as_posix()
    abs_path_line = f'Error: "a" in file: "{abs_file}" near line: 1'

    lines = [
        vanilla_line,
        mod_line_posix,
        no_file_line,
        traversal_line,
        nested_traversal,
        abs_path_line,
        mod_line_win,
        mod_line_posix,
    ]

    result = mod_errors(lines, (d for d in [mod_root]))
    assert result == [mod_line_posix, mod_line_win, mod_line_posix]


def test_mod_dir_absolute_path(tmp_path: Path):
    user_dir = tmp_path / "user"
    mod_root = tmp_path / "mods_elsewhere" / "my_mod"
    mod_root.mkdir(parents=True)
    descriptor = user_dir / "mod" / "my_mod.mod"
    descriptor.parent.mkdir(parents=True)
    descriptor.write_text(
        f'name="My Mod"\npath="{mod_root.as_posix()}"\n',
        encoding="utf-8",
    )

    assert mod_dir(user_dir, "mod/my_mod.mod") == mod_root


def test_mod_dir_relative_path(tmp_path: Path):
    user_dir = tmp_path / "user"
    mod_root = user_dir / "mod" / "my_mod"
    mod_root.mkdir(parents=True)
    descriptor = user_dir / "mod" / "my_mod.mod"
    descriptor.write_text(
        'name="My Mod"\npath="mod/my_mod"\n',
        encoding="utf-8",
    )

    assert mod_dir(user_dir, "mod/my_mod.mod") == mod_root


def test_mod_dir_accepts_utf8_bom_and_backslashes(tmp_path: Path):
    user_dir = tmp_path / "user"
    mod_root = user_dir / "mod" / "my_mod"
    mod_root.mkdir(parents=True)
    descriptor = user_dir / "mod" / "my_mod.mod"
    descriptor.write_text(
        'path="mod\\my_mod"\n',
        encoding="utf-8-sig",
    )

    assert mod_dir(user_dir, "mod/my_mod.mod") == mod_root


def test_mod_dir_missing_descriptor_raises(tmp_path: Path):
    with pytest.raises(ModDescriptorError, match="mod/missing.mod"):
        mod_dir(tmp_path, "mod/missing.mod")


def test_mod_dir_without_path_line_raises(tmp_path: Path):
    descriptor = tmp_path / "mod" / "no_path.mod"
    descriptor.parent.mkdir(parents=True)
    descriptor.write_text('name="No Path"\nversion="1.0"\n', encoding="utf-8")

    with pytest.raises(ModDescriptorError, match="mod/no_path.mod"):
        mod_dir(tmp_path, "mod/no_path.mod")


def test_mod_dir_missing_folder_raises(tmp_path: Path):
    descriptor = tmp_path / "mod" / "broken.mod"
    descriptor.parent.mkdir(parents=True)
    descriptor.write_text('path="mod/does_not_exist"\n', encoding="utf-8")

    with pytest.raises(ModDescriptorError, match="mod/broken.mod"):
        mod_dir(tmp_path, "mod/broken.mod")


def _script_error(*places: str) -> list[str]:
    first, *others = places
    return [
        "[03:56:42][E][jomini_script_system.cpp:307]: Script system error!",
        "  Error: has_variable trigger [ Scoped object is not valid ]",
        f"  Script location: file: {first}",
        *(f"    file: {place}" for place in others),
        "",
    ]


def test_mod_errors_sees_the_errors_made_while_a_script_runs(tmp_path: Path):
    mod = tmp_path / "mod"
    for name in ("events/my events.txt", "common/on_action/yearly.txt"):
        (mod / name).parent.mkdir(parents=True, exist_ok=True)
        (mod / name).write_text("", encoding="utf-8")
    direct = _script_error("events/my events.txt line: 12 (my.1:option)")
    through_game = _script_error(
        "common/game.txt line: 3 (game_effect[args#1])", r"events\my events.txt line: 14 (my.2)"
    )
    of_game = _script_error("common/game.txt line: 3 (effect)", "events/b.txt line: 1 (b)")
    inline = [
        "[03:56:43][W][a.cpp:1]: Effect x. Script location: file: events/my events.txt line: 9 (y)"
    ]
    logged = ["[03:56:44][E][jomini_effect_impl.cpp:444]: file: events/my events.txt line: 3: text"]
    outside = _script_error("../events/my events.txt line: 1 (x)")
    found = mod_errors([*direct, *of_game, *through_game, *inline, *logged, *outside], [mod])
    assert found == [
        " ".join(part.strip() for part in direct if part),
        " ".join(part.strip() for part in through_game if part),
        *inline,
        *logged,
    ]

    # The mod replaces a file of the game.
    game = tmp_path / "game"
    (game / "common" / "on_action").mkdir(parents=True)
    (game / "common" / "on_action" / "yearly.txt").write_text("", encoding="utf-8")
    only_through = _script_error("common/game.txt line: 3", "common/on_action/yearly.txt line: 5")
    in_it = _script_error("common/on_action/yearly.txt line: 5 (y)")
    assert len(mod_errors(only_through, [mod])) == 1
    assert mod_errors(only_through, [mod], game) == []
    assert len(mod_errors(in_it, [mod], game)) == 1
    assert len(mod_errors(through_game, [mod], game)) == 1


def test_mod_errors_reads_the_file_of_each_line_of_an_error(tmp_path: Path):
    (tmp_path / "events").mkdir()
    (tmp_path / "events" / "a.txt").write_text("", encoding="utf-8")
    lines = [
        '[12:00:00][E][a.cpp:1]: Error: "x" in file: "events/game.txt" near line: 1',
        'Error: "y" in file: "events/a.txt" near line: 2',
    ]
    assert mod_errors(lines, [tmp_path]) == [" ".join(lines)]


def test_a_very_long_error_line_is_read_quickly(tmp_path: Path):
    started = time.monotonic()
    mod_errors(["[12:00:00][E][a.cpp:1]: " + "file: a" * 20_000], [tmp_path])
    assert time.monotonic() - started < 20
