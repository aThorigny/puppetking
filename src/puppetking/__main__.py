"""Command-line entry point for Puppet King (``python -m puppetking doctor``)."""

from __future__ import annotations

import argparse
import ctypes
import importlib
import importlib.metadata
import platform
import sys
from typing import TextIO

from . import __version__, game

_OPTIONAL_DEPS: tuple[tuple[str, str], ...] = (
    ("pillow", "PIL"),
    ("numpy", "numpy"),
    ("windows-capture", "windows_capture"),
    ("winocr", "winocr"),
)


def _keyboard_layout_name() -> str:
    """Return the active Windows keyboard layout KLID via ``GetKeyboardLayoutNameW``."""
    try:
        buf = ctypes.create_unicode_buffer(16)
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        if user32.GetKeyboardLayoutNameW(buf):
            return buf.value
    except (OSError, AttributeError):
        return "unknown"
    return "unknown"


def _check_optional_dep(dist_name: str, module_name: str) -> tuple[bool, str]:
    try:
        importlib.import_module(module_name)
    except ImportError:
        # TODO(#36): switch to pip install "puppetking[screen]" once the package is on PyPI.
        return False, 'not installed (optional: pip install -e ".[screen]" from the cloned repository)'
    try:
        ver = importlib.metadata.version(dist_name)
    except importlib.metadata.PackageNotFoundError:
        ver = "installed"
    return True, ver


def run_doctor(out: TextIO | None = None) -> int:
    """Print environment diagnostics without launching CK3.

    Returns ``0`` when ``ck3.exe`` and the user directory exist (even if
    optional screen/OCR dependencies are absent), or ``1`` otherwise.
    """
    stream = sys.stdout if out is None else out
    missing_required = False

    def emit(status: str, label: str, detail: str) -> None:
        stream.write(f"[{status:<7}] {label}: {detail}\n")

    exe = game.find_exe()
    try:
        exe_ok = exe.is_file()
    except OSError as exc:
        missing_required = True
        emit("MISSING", "ck3.exe", f"{exe} (access denied: {exc})")
    else:
        if exe_ok:
            emit("OK", "ck3.exe", str(exe))
        else:
            missing_required = True
            emit("MISSING", "ck3.exe", f"{exe} (set CK3_EXE to override)")

    user_dir = game.find_user_dir()
    try:
        user_dir_ok = user_dir.is_dir()
    except OSError as exc:
        missing_required = True
        emit("MISSING", "user directory", f"{user_dir} (access denied: {exc})")
    else:
        if user_dir_ok:
            emit("OK", "user directory", str(user_dir))
        else:
            missing_required = True
            emit("MISSING", "user directory", f"{user_dir} (set CK3_USER_DIR to override)")

    shortcuts_path = exe.parent.parent / "game" / "gui" / "shortcuts.shortcuts"
    try:
        shortcuts_ok = shortcuts_path.is_file()
    except OSError as exc:
        emit("MISSING", "shortcuts.shortcuts", f"{shortcuts_path} (access denied: {exc})")
    else:
        if shortcuts_ok:
            emit("OK", "shortcuts.shortcuts", str(shortcuts_path))
        else:
            emit("MISSING", "shortcuts.shortcuts", str(shortcuts_path))

    running = game.is_game_running()
    emit("INFO", "ck3.exe running", "yes" if running else "no")
    emit("INFO", "keyboard layout", _keyboard_layout_name())

    for dist_name, module_name in _OPTIONAL_DEPS:
        ok, detail = _check_optional_dep(dist_name, module_name)
        emit("OK" if ok else "MISSING", dist_name, detail)

    emit("INFO", "puppetking", __version__)
    emit("INFO", "Python", platform.python_version())
    emit("INFO", "Windows", platform.platform())

    return 1 if missing_required else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m puppetking")
    subparsers = parser.add_subparsers(dest="command")
    subparsers.add_parser(
        "doctor",
        help="Check CK3 paths, keyboard layout, and optional dependencies without launching the game",
    )
    args = parser.parse_args(argv)
    if args.command == "doctor":
        return run_doctor()
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
