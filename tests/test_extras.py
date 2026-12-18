"""Tests for the optional-extras checks shared by doctor, the pytest plugin and Game."""

from __future__ import annotations

import importlib.metadata
import importlib.util

from puppetking import extras


def _block(monkeypatch, blocked: set[str]) -> None:
    real = extras.importlib.import_module

    def _fake_import(name: str, package: str | None = None):
        if name in blocked:
            raise ImportError(f"blocked in test: {name}")
        if name in {module for _, module in extras.SCREEN_MODULES}:
            return None
        return real(name, package)

    monkeypatch.setattr(extras.importlib, "import_module", _fake_import)


def test_missing_screen_modules_lists_unimportable_distributions(monkeypatch):
    _block(monkeypatch, {"numpy", "winocr"})
    assert extras.missing_screen_modules() == ["numpy", "winocr"]


def test_missing_screen_modules_empty_when_all_import(monkeypatch):
    _block(monkeypatch, set())
    assert extras.missing_screen_modules() == []


def test_check_module_gives_a_hint_or_a_version(monkeypatch):
    _block(monkeypatch, {"PIL"})
    ok, hint = extras.check_module("pillow", "PIL")
    assert not ok
    assert extras.SCREEN_INSTALL in hint

    def _no_metadata(name: str) -> str:
        raise importlib.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(extras.importlib.metadata, "version", _no_metadata)
    assert extras.check_module("numpy", "numpy") == (True, "installed")


def test_importing_extras_imports_no_windows_module():
    source = importlib.util.find_spec("puppetking.extras").origin
    with open(source, encoding="utf-8") as handle:
        text = handle.read()
    for name in ("ctypes", "winreg", "winsound", "puppetking.game", "from . import"):
        assert name not in text
