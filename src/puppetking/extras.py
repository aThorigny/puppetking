"""Checks for the optional extras, shared by ``doctor``, the pytest plugin and ``Game``.

Pure Python: importing this module imports no Windows-only module.
"""

from __future__ import annotations

import importlib
import importlib.metadata

SCREEN_INSTALL = 'pip install "puppetking[screen]"'

#: Distributions of the ``[screen]`` extra and the module each one provides.
SCREEN_MODULES: tuple[tuple[str, str], ...] = (
    ("pillow", "PIL"),
    ("numpy", "numpy"),
    ("windows-capture", "windows_capture"),
    ("winocr", "winocr"),
)


def check_module(dist_name: str, module_name: str) -> tuple[bool, str]:
    """Import ``module_name``; return whether it worked and its version or a hint."""
    try:
        importlib.import_module(module_name)
    except ImportError:
        return False, f"not installed (optional: {SCREEN_INSTALL})"
    try:
        version = importlib.metadata.version(dist_name)
    except importlib.metadata.PackageNotFoundError:
        version = "installed"
    return True, version


def missing_screen_modules() -> list[str]:
    """Return the distributions of the ``[screen]`` extra that cannot be imported."""
    return [dist for dist, module in SCREEN_MODULES if not check_module(dist, module)[0]]
