"""Command-line entry point for Puppet King.

These commands launch the game: ``run``, once for each scenario file, ``watch``, once and
then when a change needs it, ``record``, once to record a new one, ``selfcheck``, once to
check that everything works, ``errors`` and ``find-mod``, to load mods, ``try-events``, to
fire the events of a mod, and ``mcp``, when the connected AI agent asks for it.
"""

from __future__ import annotations

import argparse
import ctypes
import os
import platform
import sys
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING, TextIO

from . import (
    __version__,
    cleanup_cli,
    compare_runs,
    game,
    init_cli,
    leftovers,
    mod_cli,
    mod_events,
    queue_cli,
    restore_cli,
    saves_cli,
    selfcheck,
    support_file,
    tiger_cli,
    try_events,
    watch_cli,
)
from .console_key import DEFAULT_CONSOLE_SCANCODE, SCANCODE_HELP, scancode_argument
from .extras import SCREEN_MODULES as _OPTIONAL_DEPS
from .extras import check_module as _check_optional_dep
from .game_queue import DEFAULT_WAIT, WAIT_HELP, wait_argument
from .guardian import same_folder
from .measured_versions import describe_version, version_notice
from .user_folder import folder_argument

if TYPE_CHECKING:
    from .timing import StepRecord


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


def _saves_line(user_dir: Path) -> tuple[str, str, str]:
    try:
        saves = saves_cli.list_saves(user_dir)
    except OSError as exc:
        return "NOTICE", "saves", f"cannot be listed ({exc.strerror or type(exc).__name__})"
    usable = saves_cli.usable_count(saves)
    detail = f"{usable} usable out of {len(saves)} (python -m puppetking saves lists them)"
    return "OK" if usable else "NOTICE", "saves", detail


def run_doctor(out: TextIO | None = None, user_dir: Path | None = None) -> int:
    """Print environment diagnostics without launching CK3.

    Returns ``0`` when ``ck3.exe`` and the user directory exist (even if
    optional screen/OCR dependencies are absent), or ``1`` otherwise. ``user_dir`` is
    looked at instead of the usual user directory.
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

    chosen = user_dir is not None
    user_dir = user_dir or game.find_user_dir()
    try:
        user_dir_ok = user_dir.is_dir()
    except OSError as exc:
        user_dir_ok = False
        missing_required = True
        emit("MISSING", "user directory", f"{user_dir} (access denied: {exc})")
    else:
        if user_dir_ok:
            emit("OK", "user directory", str(user_dir))
        else:
            missing_required = True
            emit("MISSING", "user directory", f"{user_dir} (start the game once to create it)")
    if os.environ.get("CK3_USER_DIR") and not chosen:
        usual = game.default_user_dir()
        if not same_folder(user_dir, usual):
            emit(
                "NOTICE",
                "CK3_USER_DIR",
                f"names {user_dir}, but the game uses {usual} by default: a launch needs "
                "--user-dir (user_dir in Python, --ck3-user-dir with pytest) as well",
            )

    if user_dir_ok:
        emit(*_saves_line(user_dir))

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

    version = game.installed_version(exe)
    emit("NOTICE" if version_notice(version) else "INFO", "CK3 version", describe_version(version))

    try:
        emit("INFO", "ck3.exe running", "yes" if game.is_game_running() else "no")
    except game.PilotError as exc:
        emit("NOTICE", "ck3.exe running", f"unknown: {exc}")
    stopped = leftovers.find().leftovers
    for item in stopped:
        status = "NOTICE" if item.process is None else "INFO"
        emit(status, "files to put back", item.problem)
    if not stopped:
        emit("INFO", "files to put back", "none")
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


def _add_launch_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--user-dir",
        type=folder_argument,
        default=None,
        metavar="FOLDER",
        help="existing CK3 user folder to use instead of the one in Documents",
    )
    parser.add_argument(
        "--console-scancode",
        type=scancode_argument,
        default=DEFAULT_CONSOLE_SCANCODE,
        metavar="CODE",
        help=SCANCODE_HELP,
    )
    parser.add_argument(
        "--wait", type=wait_argument, default=DEFAULT_WAIT, metavar="MINUTES", help=WAIT_HELP
    )


def _add_run_parser(subparsers: argparse._SubParsersAction) -> None:
    from .scenario_cli import DEFAULT_OUTPUT, DEFAULT_SERIES

    run = subparsers.add_parser(
        "run",
        help="Run no-code scenario files (*.ck3test.toml) in the game",
    )
    run.add_argument(
        "files", nargs="+", metavar="FILE", help="scenario file, or folder of scenario files"
    )
    run.add_argument(
        "--check",
        action="store_true",
        help="only check the files, without launching the game",
    )
    run.add_argument(
        "--save",
        default=None,
        metavar="NAME",
        help="starting save, without .ck3, instead of the one in the files",
    )
    run.add_argument(
        "--output",
        default=DEFAULT_OUTPUT,
        metavar="FOLDER",
        help=f"folder for the reports and saves (default: {DEFAULT_OUTPUT})",
    )
    run.add_argument(
        "--option",
        action="append",
        default=[],
        metavar="OPTION",
        help="extra game option, written with '=' (repeat for several)",
    )
    _add_launch_options(run)
    run.add_argument(
        "--series",
        default=DEFAULT_SERIES,
        metavar="NAME",
        help=f"series name in the timing journal (default: {DEFAULT_SERIES})",
    )
    run.add_argument(
        "--no-failure-save",
        action="store_true",
        help="do not save the game when a scenario fails",
    )
    run.add_argument(
        "--no-tiger",
        action="store_true",
        help="do not check the mod files with ck3-tiger before the launch",
    )
    run.add_argument(
        "--tiger-baseline",
        default=None,
        metavar="FILE",
        help="only show the ck3-tiger remarks that are not in FILE, saved by the tiger command",
    )
    run.add_argument(
        "--tiger-stop",
        action="store_true",
        help=(
            "do not launch the game when ck3-tiger has a new remark that is an error or a "
            "fatal, or could not check (needs --tiger-baseline)"
        ),
    )


def run_scenarios(args: argparse.Namespace) -> int:
    """Run scenario files; ``130`` after Ctrl+C, once the player files are restored."""
    from .scenario_cli import run_files

    try:
        return run_files(
            args.files,
            output=args.output,
            save=args.save,
            options=args.option,
            series_name=args.series,
            check_only=args.check,
            failure_save=not args.no_failure_save,
            user_dir=args.user_dir,
            console_scancode=args.console_scancode,
            wait=args.wait,
            tiger=not args.no_tiger,
            tiger_baseline=args.tiger_baseline,
            tiger_stop=args.tiger_stop,
        )
    except KeyboardInterrupt:
        sys.stderr.write("Interrupted.\n")
        return 130


def _add_record_parser(subparsers: argparse._SubParsersAction) -> None:
    from .recorder import DEFAULT_OUTPUT

    rec = subparsers.add_parser(
        "record",
        help="Launch the game and write a test from the commands you type in its console",
    )
    rec.add_argument(
        "file", metavar="FILE", help="file to write: <name>.ck3test.toml, or <name>.py"
    )
    rec.add_argument("--save", required=True, metavar="NAME", help="starting save, without .ck3")
    rec.add_argument(
        "--mod",
        action="append",
        default=[],
        metavar="mod/NAME.mod",
        help="mod to enable (repeat for several)",
    )
    rec.add_argument("--ai", action="store_true", help="let the AI characters act")
    rec.add_argument(
        "--output",
        default=DEFAULT_OUTPUT,
        metavar="FOLDER",
        help=f"folder for the saves made while recording (default: {DEFAULT_OUTPUT})",
    )
    rec.add_argument(
        "--option",
        action="append",
        default=[],
        metavar="OPTION",
        help="extra game option, written with '=' (repeat for several)",
    )
    _add_launch_options(rec)
    rec.add_argument("--overwrite", action="store_true", help="replace the file if it exists")


def run_record(args: argparse.Namespace) -> int:
    """Record a test; ``130`` after Ctrl+C while the game was still loading."""
    from .recorder import record

    try:
        return record(
            args.file,
            save=args.save,
            mods=args.mod,
            ai=args.ai,
            options=args.option,
            output=args.output,
            overwrite=args.overwrite,
            user_dir=args.user_dir,
            console_scancode=args.console_scancode,
            wait=args.wait,
        )
    except KeyboardInterrupt:
        sys.stderr.write("Interrupted.\n")
        return 130


def run_mcp(argv: list[str]) -> int:
    """Serve the MCP tools for an AI agent; needs the ``mcp`` extra."""
    try:
        from .agent.server import main as serve
    except ImportError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 1
    return serve(argv)


def main(argv: list[str] | None = None) -> int:
    args_in = sys.argv[1:] if argv is None else argv
    if args_in[:1] == ["mcp"]:  # its options are declared by the optional module
        return run_mcp(args_in[1:])
    parser = argparse.ArgumentParser(
        prog="python -m puppetking",
        description="Test mods and run experiments in the real Crusader Kings III.",
        epilog=(
            "Start with 'doctor'. 'python -m puppetking COMMAND --help' shows the options of a "
            "command. Guides: https://github.com/aThorigny/puppetking/blob/main/docs/README.md"
        ),
    )
    subparsers = parser.add_subparsers(dest="command", metavar="COMMAND", title="commands")
    subparsers.add_parser(
        "doctor",
        help=(
            "Check CK3 paths, keyboard layout, and optional dependencies without launching the game"
        ),
    )
    _add_launch_options(selfcheck.add_command(subparsers))
    est = subparsers.add_parser(
        "estimate",
        help="Estimate a series duration from past runs (never launches the game)",
    )
    est.add_argument("--series", required=True, metavar="NAME", help="series name")
    est.add_argument(
        "--scenario",
        action="append",
        default=None,
        metavar="NAME",
        help="scenario name (repeat for several); default: those of the last run",
    )
    est.add_argument("--journal", default=None, metavar="FILE", help="timing journal path")
    tim = subparsers.add_parser(
        "timings",
        help="Export the timing journal (never launches the game)",
    )
    tim.add_argument("--csv", action="store_true", required=True, help="export as CSV")
    tim.add_argument("--journal", default=None, metavar="FILE", help="timing journal path")
    tim.add_argument(
        "--output",
        default=None,
        metavar="FILE",
        help="CSV file to write (UTF-8 with BOM); default: stdout",
    )
    sta = subparsers.add_parser(
        "status",
        help="Show the progress of a running series from its output folder",
    )
    sta.add_argument("folder", metavar="FOLDER", help="series output folder (holds status.json)")
    saves_cli.add_command(subparsers)
    init_cli.add_command(subparsers)
    _add_run_parser(subparsers)
    _add_launch_options(watch_cli.add_command(subparsers))
    _add_record_parser(subparsers)
    compare_runs.add_command(subparsers)
    cleanup_cli.add_commands(subparsers)
    restore_cli.add_commands(subparsers)
    support_file.add_command(subparsers)
    subparsers.add_parser(
        "mcp",
        help="Let an AI agent drive a session through the Model Context Protocol (stdio)",
    )
    mod_cli.add_commands(subparsers)
    mod_events.add_command(subparsers)
    _add_launch_options(try_events.add_command(subparsers))
    tiger_cli.add_command(subparsers)
    queue_cli.add_command(subparsers)
    args = parser.parse_args(args_in)
    for stream in (sys.stdout, sys.stderr):
        with suppress(AttributeError, ValueError):
            stream.reconfigure(errors="replace")
    if args.command == "doctor":
        return run_doctor()
    if args.command == "saves":
        return saves_cli.run_command(args)
    if args.command == "init":
        return init_cli.run_command(args)
    if args.command == "selfcheck":
        return selfcheck.run_command(args)
    if args.command == "estimate":
        return run_estimate(args.series, args.scenario, args.journal)
    if args.command == "status":
        return run_status(args.folder)
    if args.command == "timings":
        return run_timings_csv(args.journal, args.output)
    if args.command == "run":
        return run_scenarios(args)
    if args.command == "watch":
        return watch_cli.run_command(args)
    if args.command == "record":
        return run_record(args)
    if args.command == "compare-runs":
        return compare_runs.run_command(args)
    if args.command in ("clean", "unpack"):
        return cleanup_cli.run_command(args)
    if args.command == "restore":
        return restore_cli.run_command(args)
    if args.command == "support-file":
        return support_file.run_command(args, run_doctor)
    if args.command in ("errors", "find-mod"):
        return mod_cli.run_command(args)
    if args.command == "events":
        return mod_events.run_command(args)
    if args.command == "try-events":
        return try_events.run_command(args)
    if args.command == "tiger":
        return tiger_cli.run_command(args)
    if args.command == "queue":
        return queue_cli.run_command(args)
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
