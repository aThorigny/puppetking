"""Let the tests that import Windows-only modules run on another system.

Puppet King only drives the game on Windows, and the CI runs there. But most tests replace
the calls to Windows anyway. With these stand-ins, they can be run on Linux or macOS too,
which shows a broken test before the CI does. Each function of a Windows library answers 0,
which means "failed" or "nothing" for most of them. On Windows, nothing is replaced.
"""

from __future__ import annotations

import ctypes
import os
import sys
import types
from typing import Any


class _Function:
    """A function of a Windows library: it does nothing and answers 0."""

    argtypes: Any = None
    restype: Any = None

    def __call__(self, *args: object) -> int:
        return 0


class _Library:
    """A Windows library, whose functions keep the types set on them."""

    def __init__(self, name: str = "", **options: object) -> None:
        self._name = name

    def __getattr__(self, name: str) -> Any:
        if name.startswith("__"):
            raise AttributeError(name)
        value = _Library(name) if self._name == "windll" else _Function()
        setattr(self, name, value)
        return value


def _registry() -> types.ModuleType:
    """Return a ``winreg`` with an empty registry."""

    def missing(*args: object) -> None:
        raise FileNotFoundError("no registry on this system")

    module = types.ModuleType("winreg")
    module.HKEY_CURRENT_USER = 0  # type: ignore[attr-defined]
    module.OpenKey = module.QueryValueEx = missing  # type: ignore[attr-defined]
    return module


def install() -> None:
    """Add the stand-ins, except on Windows."""
    if os.name == "nt":
        return
    sys.modules.setdefault("winreg", _registry())
    sound = types.ModuleType("winsound")
    sound.Beep = lambda frequency, duration: None  # type: ignore[attr-defined]
    sys.modules.setdefault("winsound", sound)
    for name, value in {
        "WinDLL": _Library,
        "windll": _Library("windll"),
        "WINFUNCTYPE": ctypes.CFUNCTYPE,
        "get_last_error": lambda: 0,
        "set_last_error": lambda code: 0,
    }.items():
        if not hasattr(ctypes, name):
            setattr(ctypes, name, value)
