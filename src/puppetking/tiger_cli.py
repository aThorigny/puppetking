"""``python -m puppetking tiger``: check the files of a mod with the installed ck3-tiger."""

from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path
from typing import TextIO

from .mod_cli import _positive_seconds
from .mods import ModDescriptorError
from .tiger import (
    DEFAULT_TIMEOUT,
    NOT_FOUND,
    SHOWN,
    TigerError,
    check_mods,
    describe,
    find_program,
    read_checked_mod,
    read_record,
    write_record,
)
from .user_folder import folder_argument


def add_command(subparsers: argparse._SubParsersAction) -> None:
    """Add ``tiger`` to the main parser."""
    parser = subparsers.add_parser(
        "tiger",
        help="Check the files of a mod with ck3-tiger, if you installed it (no game launch)",
        description=(
            "Check the files of a mod with ck3-tiger, a separate program that you install "
            "yourself. The game is not launched. Exit code: 0 when the check ran, 1 when "
            "--baseline is given and a new remark is an error or a fatal, 2 when the check "
            "could not run."
        ),
    )
    parser.add_argument(
        "--mod",
        action="append",
        required=True,
        metavar="mod/NAME.mod",
        help="mod to check (repeat for several)",
    )
    record = parser.add_mutually_exclusive_group()
    record.add_argument(
        "--baseline",
        type=_file_argument,
        default=None,
        metavar="FILE",
        help="only show the remarks that are not in FILE",
    )
    record.add_argument(
        "--save-baseline",
        type=_file_argument,
        default=None,
        metavar="FILE",
        help="save the remarks of this check",
    )
    parser.add_argument(
        "--overwrite", action="store_true", help="let --save-baseline replace an existing file"
    )
    parser.add_argument("--all", action="store_true", help=f"show every remark, not only {SHOWN}")
    parser.add_argument(
        "--timeout",
        type=_positive_seconds,
        default=DEFAULT_TIMEOUT,
        metavar="SECONDS",
        help="stop ck3-tiger when one mod takes longer than that (default: %(default)g)",
    )
    parser.add_argument(
        "--user-dir",
        type=folder_argument,
        default=None,
        metavar="FOLDER",
        help="existing CK3 user folder to use instead of the one in Documents",
    )


def _file_argument(text: str) -> str:
    if not text.strip():
        raise argparse.ArgumentTypeError("the file name is empty")
    return text


def run_command(
    args: argparse.Namespace, out: TextIO | None = None, err: TextIO | None = None
) -> int:
    """Run ``tiger`` and return its exit code."""
    out = sys.stdout if out is None else out
    err = sys.stderr if err is None else err
    try:
        return _run(args, out, err)
    except (TigerError, ModDescriptorError, OSError) as exc:
        err.write(f"error: {exc}\n")
    except KeyboardInterrupt:
        err.write("Stopped.\n")
        return 130
    return 2


def _run(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    from .game import find_user_dir

    record = read_record(args.baseline) if args.baseline else None
    if args.save_baseline and Path(args.save_baseline).exists() and not args.overwrite:
        raise TigerError(f"{args.save_baseline} already exists (use --overwrite to replace it)")
    user_dir = Path(args.user_dir) if args.user_dir else find_user_dir()
    if not user_dir.is_dir():
        raise TigerError(f"CK3 user folder not found: {user_dir}")
    for name in args.mod:
        read_checked_mod(user_dir, name)
    program = find_program()
    if program is None:
        raise TigerError(NOT_FOUND)

    out.write("Checking the mod files with ck3-tiger...\n")
    out.flush()
    check = check_mods(program, user_dir, args.mod, record=record, timeout=args.timeout)
    for line in describe(check, None if args.all else SHOWN):
        out.write(line + "\n")
    if any(mod.problem is not None for mod in check.mods):
        saved = ", and no record was saved" if args.save_baseline else ""
        raise TigerError(f"at least one mod could not be checked{saved}")
    if args.save_baseline:
        created = datetime.now().astimezone().isoformat(timespec="seconds")
        write_record(args.save_baseline, check, created=created, overwrite=args.overwrite)
        out.write(f"\nRecord saved: {args.save_baseline}\n")
    return 1 if any(mod.new_serious for mod in check.mods) else 0
