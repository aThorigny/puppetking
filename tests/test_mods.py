"""Offline tests for mod descriptor resolution and mod error filtering."""

from __future__ import annotations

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
