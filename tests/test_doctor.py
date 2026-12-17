"""Offline unit tests for ``python -m puppetking doctor``."""

from __future__ import annotations

import io
from pathlib import Path

from puppetking import __main__ as cli_mod
from puppetking import extras as extras_mod
from puppetking import game as game_mod


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_doctor_reports_missing_exe(tmp_path, monkeypatch):
    user_dir = tmp_path / "user_ck3"
    user_dir.mkdir()
    missing_exe = tmp_path / "nope" / "binaries" / "ck3.exe"
    monkeypatch.setattr(game_mod, "find_exe", lambda: missing_exe)
    monkeypatch.setattr(game_mod, "find_user_dir", lambda: user_dir)
    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)

    buf = io.StringIO()
    code = cli_mod.run_doctor(out=buf)
    output = buf.getvalue()
    assert code == 1
    assert "MISSING" in output
    assert "ck3.exe" in output


def test_doctor_ok_without_optional_deps(tmp_path, monkeypatch):
    game_root = tmp_path / "CK3"
    exe = game_root / "binaries" / "ck3.exe"
    _write(exe, "binary")
    _write(game_root / "game" / "gui" / "shortcuts.shortcuts", 'close_window = "ESCAPE"\n')
    user_dir = tmp_path / "user_ck3"
    user_dir.mkdir()

    monkeypatch.setattr(game_mod, "find_exe", lambda: exe)
    monkeypatch.setattr(game_mod, "find_user_dir", lambda: user_dir)
    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)

    real_import_module = extras_mod.importlib.import_module
    blocked = {"PIL", "numpy", "windows_capture", "winocr"}

    def _blocking_import(name: str, package: str | None = None):
        if name.split(".")[0] in blocked:
            raise ImportError(f"blocked in test: {name}")
        return real_import_module(name, package)

    monkeypatch.setattr(extras_mod.importlib, "import_module", _blocking_import)

    buf = io.StringIO()
    code = cli_mod.run_doctor(out=buf)
    output = buf.getvalue()
    assert code == 0
    assert "OK" in output
    assert "MISSING" in output
    assert "pillow" in output
    assert "winocr" in output
    assert 'pip install "puppetking[screen]"' in output
    assert "pip install -e" not in output


def test_doctor_reports_unreadable_user_dir(tmp_path, monkeypatch):
    game_root = tmp_path / "CK3"
    exe = game_root / "binaries" / "ck3.exe"
    _write(exe, "binary")
    _write(game_root / "game" / "gui" / "shortcuts.shortcuts", 'close_window = "ESCAPE"\n')
    user_dir = tmp_path / "user_ck3"
    user_dir.mkdir()

    monkeypatch.setattr(game_mod, "find_exe", lambda: exe)
    monkeypatch.setattr(game_mod, "find_user_dir", lambda: user_dir)
    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)

    real_is_dir = Path.is_dir

    def _raising_is_dir(self: Path) -> bool:
        if self == user_dir:
            raise PermissionError("folder is not readable")
        return real_is_dir(self)

    monkeypatch.setattr(Path, "is_dir", _raising_is_dir)

    buf = io.StringIO()
    code = cli_mod.run_doctor(out=buf)
    lines = buf.getvalue().splitlines()
    assert code == 1
    user_dir_lines = [line for line in lines if "user directory" in line]
    assert len(user_dir_lines) == 1
    assert "MISSING" in user_dir_lines[0]
    assert "access denied" in user_dir_lines[0]
    assert "folder is not readable" in user_dir_lines[0]
