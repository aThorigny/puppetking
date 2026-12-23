"""Command lines of the cleanup: ``clean`` and ``unpack``. Neither launches the game."""

from __future__ import annotations

import argparse
import sys
from typing import TextIO

from .cleanup import (
    CleanupItem,
    CleanupPlan,
    CleanupPolicy,
    CleanupResult,
    format_size,
    plan_cleanup,
    run_cleanup,
)


def add_commands(subparsers: argparse._SubParsersAction) -> None:
    """Add the ``clean`` and ``unpack`` commands to the main parser."""
    clean = subparsers.add_parser(
        "clean",
        help="Show which files of old runs can be deleted from an output folder",
        description=(
            "Show which files of old runs can be deleted from an output folder. "
            "Nothing is changed without --apply. Only files recorded by Puppet King and "
            "unchanged since are concerned; the most recent run is always kept."
        ),
    )
    clean.add_argument("folder", metavar="FOLDER", help="output folder of the runs")
    clean.add_argument(
        "--max-runs", type=int, default=None, metavar="N", help="keep the last N runs"
    )
    clean.add_argument(
        "--max-age-days",
        type=float,
        default=None,
        metavar="DAYS",
        help="delete the files of runs older than DAYS days",
    )
    clean.add_argument(
        "--max-size",
        default=None,
        metavar="SIZE",
        help="delete the oldest files until the rest fits in SIZE, for example 5GB",
    )
    clean.add_argument(
        "--compress",
        action="store_true",
        help="replace the text saves of earlier runs with .ck3.gz archives",
    )
    clean.add_argument(
        "--keep",
        action="append",
        default=[],
        metavar="PATTERN",
        help="file names to leave alone, for example baseline_* (repeat for several)",
    )
    clean.add_argument(
        "--apply", action="store_true", help="do it (without this option, only show the plan)"
    )
    unpack = subparsers.add_parser(
        "unpack", help="Write back the save held in a .ck3.gz archive (the archive is kept)"
    )
    unpack.add_argument(
        "archive", metavar="ARCHIVE", help="archive made by 'clean --compress'"
    )
    unpack.add_argument(
        "--output",
        default=None,
        metavar="FILE",
        help="save to write (default: next to the archive)",
    )


def _items(title: str, items: list[CleanupItem]) -> list[str]:
    if not items:
        return []
    total = format_size(sum(item.size for item in items))
    lines = [f"{title}: {len(items)} file(s), {total}"]
    lines += [f"  {item.path} ({format_size(item.size)}): {item.reason}" for item in items]
    return lines


def format_plan(plan: CleanupPlan, policy: CleanupPolicy) -> list[str]:
    """Return the lines shown without ``--apply``."""
    lines = [
        f"folder: {plan.folder}",
        f"recorded by Puppet King: {format_size(plan.recorded_size)}",
    ]
    if plan.blocked is not None:
        lines.append(f"nothing can be cleaned: {plan.blocked}")
    lines += _items("would delete", plan.delete)
    lines += _items("would compress", plan.compress)
    title = "would then delete, oldest first"
    if plan.compress:
        title += ", unless compressing frees enough"
    lines += _items(title, plan.over_size)
    lines += _items("left alone", plan.kept)
    lines += _items("not recorded by Puppet King, never touched", plan.unknown)
    if plan.excess:
        lines.append(
            f"still {format_size(plan.excess)} over the size limit: "
            "the other recorded files are protected"
        )
    if plan.blocked is None and not (plan.delete or plan.compress or plan.over_size):
        lines.append(
            "nothing to clean"
            if policy.active
            else "no limit given: add --max-runs, --max-age-days, --max-size or --compress"
        )
    elif plan.blocked is None:
        lines.append("nothing was changed: add --apply to do it")
    return lines


def format_result(result: CleanupResult) -> list[str]:
    """Return the lines shown after a cleanup."""
    lines = [f"folder: {result.folder}"]
    lines += _items("deleted", result.deleted)
    lines += _items("compressed", result.compressed)
    lines += _items("left alone", result.kept)
    if result.blocked is not None:
        lines.append(f"stopped: {result.blocked}")
    lines.append(f"freed: {format_size(result.freed)}")
    return lines


def run_command(
    args: argparse.Namespace, out: TextIO | None = None, err: TextIO | None = None
) -> int:
    """Run ``clean`` or ``unpack``.

    Returns ``0`` on success, or ``1`` when nothing could be done or a file that should
    have been deleted or compressed was left alone.
    """
    stream = sys.stdout if out is None else out
    err_stream = sys.stderr if err is None else err
    try:
        if args.command == "unpack":
            from .save_archive import unpack_save

            stream.write(f"written: {unpack_save(args.archive, args.output)}\n")
            return 0
        policy = CleanupPolicy(
            max_runs=args.max_runs,
            max_age_days=args.max_age_days,
            max_size=args.max_size,
            compress=args.compress,
            keep=tuple(args.keep),
        )
        if args.apply:
            result = run_cleanup(args.folder, policy)
            lines, ok = format_result(result), result.blocked is None and not result.kept
        else:
            plan = plan_cleanup(args.folder, policy)
            lines, ok = format_plan(plan, policy), plan.blocked is None
    except (OSError, ValueError, RuntimeError) as exc:
        err_stream.write(f"error: {exc}\n")
        return 1
    for line in lines:
        stream.write(line + "\n")
    return 0 if ok else 1


__all__ = ["add_commands", "format_plan", "format_result", "run_command"]
