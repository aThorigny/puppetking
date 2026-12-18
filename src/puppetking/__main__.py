"""Command-line entry point for Puppet King.

``python -m puppetking doctor``, ``estimate`` and ``timings`` never launch the game.
"""

from __future__ import annotations

import argparse
import ctypes
import importlib
import importlib.metadata
import platform
import sys
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING, TextIO

from . import __version__, game

if TYPE_CHECKING:
    from .timing import StepRecord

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
        return False, 'not installed (optional: pip install "puppetking[screen]")'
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


def _read_journal(path: str | None, err: TextIO) -> list[StepRecord] | None:
    from .timing import Journal

    try:
        return Journal(path).read()
    except (OSError, ValueError) as exc:
        err.write(f"error: cannot read the timing journal ({exc})\n")
        return None


def run_estimate(
    series: str,
    scenarios: list[str] | None = None,
    journal: str | None = None,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    """Print the estimated duration of ``series`` from the timing journal.

    Returns ``0`` on success, or ``1`` when the journal cannot be read.
    """
    from .estimate import estimate_series

    stream = sys.stdout if out is None else out
    err_stream = sys.stderr if err is None else err
    records = _read_journal(journal, err_stream)
    if records is None:
        return 1
    result = estimate_series(records, series, scenarios or None)
    if not result.scenarios and not result.known:
        stream.write(f"no estimate for {series} (no recorded run of this series)\n")
        return 0
    for line in result.lines():
        stream.write(line + "\n")
    return 0


def run_timings_csv(
    journal: str | None = None,
    output: str | None = None,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    """Export the timing journal as CSV to ``output`` (UTF-8 with BOM) or standard output."""
    from .estimate import write_csv

    err_stream = sys.stderr if err is None else err
    records = _read_journal(journal, err_stream)
    if records is None:
        return 1
    if output is None:
        write_csv(records, sys.stdout if out is None else out)
        return 0
    try:
        with Path(output).open("w", encoding="utf-8-sig", newline="") as f:
            write_csv(records, f)
    except OSError as exc:
        err_stream.write(f"error: cannot write the CSV file ({exc.strerror or exc})\n")
        return 1
    return 0


def run_status(folder: str, out: TextIO | None = None, err: TextIO | None = None) -> int:
    """Print the progress of a series from ``status.json`` in ``folder``.

    Returns ``0`` when the file was read, or ``1`` when there is no readable
    ``status.json``.
    """
    from .status import format_status, read_status

    stream = sys.stdout if out is None else out
    err_stream = sys.stderr if err is None else err
    data = read_status(folder)
    if data is None:
        err_stream.write("error: no readable status.json in this folder\n")
        return 1
    for line in format_status(data):
        stream.write(line + "\n")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m puppetking")
    subparsers = parser.add_subparsers(dest="command")
    subparsers.add_parser(
        "doctor",
        help="Check CK3 paths, keyboard layout, and optional dependencies without launching the game",
    )
    est = subparsers.add_parser(
        "estimate",
        help="Estimate a series duration from past runs (never launches the game)",
    )
    est.add_argument("--series", required=True, help="series name")
    est.add_argument(
        "--scenario",
        action="append",
        default=None,
        help="scenario name (repeat for several); default: those of the last run",
    )
    est.add_argument("--journal", default=None, help="timing journal path")
    tim = subparsers.add_parser(
        "timings",
        help="Export the timing journal (never launches the game)",
    )
    tim.add_argument("--csv", action="store_true", required=True, help="export as CSV")
    tim.add_argument("--journal", default=None, help="timing journal path")
    tim.add_argument(
        "--output", default=None, help="CSV file to write (UTF-8 with BOM); default: stdout"
    )
    sta = subparsers.add_parser(
        "status",
        help="Show the progress of a running series from its output folder",
    )
    sta.add_argument("folder", help="series output folder (holds status.json)")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        with suppress(AttributeError, ValueError):
            stream.reconfigure(errors="replace")
    if args.command == "doctor":
        return run_doctor()
    if args.command == "estimate":
        return run_estimate(args.series, args.scenario, args.journal)
    if args.command == "status":
        return run_status(args.folder)
    if args.command == "timings":
        return run_timings_csv(args.journal, args.output)
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
