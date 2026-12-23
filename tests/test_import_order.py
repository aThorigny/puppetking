"""Each module must load when it is the first one imported, in a new Python."""

from __future__ import annotations

import pkgutil
import subprocess
import sys

import pytest

import puppetking

# Scripts that run in their own process, and need the optional libraries to load.
_SCRIPTS = {"puppetking.__main__", "puppetking.ocr_service", "puppetking.capture_service"}
_MODULES = sorted(
    module.name
    for module in pkgutil.walk_packages(puppetking.__path__, "puppetking.")
    if module.name not in _SCRIPTS
)
_CODE = """
import importlib, sys
try:
    importlib.import_module(sys.argv[1])
except ModuleNotFoundError as exc:
    if exc.name.startswith("puppetking"):
        raise
    print("missing", exc.name)
"""


@pytest.mark.parametrize("module", _MODULES)
def test_module_can_be_imported_first(module):
    done = subprocess.run(  # noqa: S603
        [sys.executable, "-c", _CODE, module], capture_output=True, text=True, check=False
    )
    if sys.platform != "win32" and "has no attribute 'WinDLL'" in done.stderr:
        pytest.skip("this module needs Windows")
    assert done.returncode == 0, done.stderr
    if done.stdout.startswith("missing"):  # optional dependency
        pytest.skip(done.stdout.strip())
