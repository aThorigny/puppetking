"""Command line that loads mods to look for problems: ``errors``.

It launches the game without a window, in a separate user folder: the player's mod list and
saves are never written to.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Iterable, Mapping
from datetime import datetime
from pathlib import Path
from typing import TextIO

from .error_baseline import Comparison, compare, read_baseline, write_baseline
from .error_groups import ErrorGroup, group_errors, without_time
from .mods import ModDescriptorError
from .separate_load import (
    ModInfo,
    PlayerFilesChanged,
    load_separately,
    missing_settings,
    normalize_descriptor,
    read_mod,
    read_playset,
)

_SHOWN = 30  # errors printed; the whole list goes to errors.txt
_EXAMPLE_LINES = 6


class CommandError(Exception):
    """A command cannot go on; the message is shown to the user."""


def _positive_seconds(value: str) -> float:
    seconds = float(value)
    if not 0 < seconds < float("inf"):
        raise argparse.ArgumentTypeError("must be a positive number of seconds")
    return seconds


def add_commands(subparsers: argparse._SubParsersAction) -> None:
    """Add the commands of this module to the main parser."""
    errors = subparsers.add_parser(
        "errors",
        help="Load mods without a window and show the errors, grouped by mod and file",
        description=(
            "Launch the game without a window, load mods, and show the errors written while "
            "loading, grouped by mod and file. Without --mod or --no-mods, load your current "
            "mod list. Your mod list and your saves are never written to. Exit code: 0, or 1 "
            "when --baseline is given and there are new errors, or 2 when the load failed."
        ),
    )
    which = errors.add_mutually_exclusive_group()
    which.add_argument(
        "--mod",
        action="append",
        default=None,
        metavar="mod/NAME.mod",
        help="mod to load instead of your current mod list (repeat for several, in load order)",
    )
    which.add_argument("--no-mods", action="store_true", help="load the game without any mod")
    errors.add_argument(
        "--baseline", default=None, metavar="FILE", help="only show errors that are not in FILE"
    )
    errors.add_argument(
        "--save-baseline", default=None, metavar="FILE", help="save the errors of this load"
    )
    errors.add_argument(
        "--overwrite", action="store_true", help="let --save-baseline replace an existing file"
    )
    errors.add_argument(
        "--output",
        default="puppetking-results/errors",
        help="folder for the logs of each load (default: %(default)s)",
    )
    errors.add_argument(
        "--timeout",
        type=_positive_seconds,
        default=600,
        metavar="SECONDS",
        help="close the game if it is still loading after that long (default: %(default)s)",
    )


def run_command(
    args: argparse.Namespace, out: TextIO | None = None, err: TextIO | None = None
) -> int:
    """Run a command of this module and return its exit code."""
    from .game import PilotError

    out = sys.stdout if out is None else out
    err = sys.stderr if err is None else err
    try:
        return _run_errors(args, out, err)
    except (CommandError, PilotError, PlayerFilesChanged, OSError, ValueError) as exc:
        err.write(f"error: {exc}\n")
    except KeyboardInterrupt:
        err.write("Stopped.\n")
        return 130
    return 2


def next_run_folder(output: Path) -> Path:
    """First free numbered folder of ``output``, after the highest one already there."""
    numbers = [0]
    if output.is_dir():
        numbers += [int(p.name) for p in output.iterdir() if re.fullmatch(r"[0-9]+", p.name)]
    return output / f"{max(numbers) + 1:03d}"


def chosen_mods(
    player_dir: Path, descriptors: Iterable[str] | None, err: TextIO
) -> tuple[list[ModInfo], tuple[str, ...]]:
    """Mods given by the user, or those of the player's current list, and disabled DLCs.

    A mod given by the user must be readable. A mod of the current list that is not is left
    out with a warning.
    """
    playset = read_playset(player_dir)
    if descriptors is not None:
        names = dict.fromkeys(normalize_descriptor(name) for name in descriptors)
        return [read_mod(player_dir, name) for name in names], playset.disabled_dlcs
    mods = []
    for name in playset.mods:
        try:
            mods.append(read_mod(player_dir, name))
        except ModDescriptorError as exc:
            err.write(f"warning: mod left out: {exc}\n")
    return mods, playset.disabled_dlcs


def _count(number: int, word: str) -> str:
    return f"{number} {word}{'' if number == 1 else 's'}"


def format_groups(
    groups: Iterable[ErrorGroup],
    names: Mapping[str, str],
    before: Mapping[str, int] | None = None,
    limit: int | None = None,
) -> list[str]:
    """Lines that show ``groups`` under the mods that hold the file, then under the file.

    ``names`` maps a descriptor to the name of the mod. ``before`` gives the earlier count of
    errors that became more frequent.
    """
    sections: dict[str, dict[str | None, list[ErrorGroup]]] = {}
    for group in groups:
        if group.mods:
            title = " and ".join(f"{names.get(mod, mod)} ({mod})" for mod in group.mods)
            if len(group.mods) > 1:
                title = f"File present in several mods: {title}"
        elif group.file:
            title = "File not found in any of these mods (base game, or written by the game)"
        else:
            title = "No file named"
        sections.setdefault(title, {}).setdefault(group.file, []).append(group)

    lines: list[str] = []
    shown = total = 0
    for title in sorted(sections, key=lambda t: not any(g[0].mods for g in sections[t].values())):
        total += sum(len(found) for found in sections[title].values())
        if limit is not None and shown >= limit:
            continue
        lines += ["", title]
        for file, found in sections[title].items():
            if limit is not None and shown >= limit:
                break
            if file:
                lines.append(f"  {file}")
            for group in found if limit is None else found[: limit - shown]:
                shown += 1
                times = f"x{group.count}"
                if before and group.signature in before:
                    times += f", {before[group.signature]} in the baseline"
                first, *rest = without_time(group.example).split("\n")
                lines.append(f"    ({times}) {first}")
                if limit is not None and len(rest) >= _EXAMPLE_LINES:
                    rest = [*rest[: _EXAMPLE_LINES - 1], "..."]
                lines += [f"        {line.strip()}" for line in rest]
    if shown < total:
        lines += ["", f"... and {total - shown} more."]
    return lines


def _run_errors(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    from . import game
    from .load_check import LoadTimeout

    baseline = read_baseline(args.baseline) if args.baseline else None
    if args.save_baseline and Path(args.save_baseline).exists() and not args.overwrite:
        raise CommandError(f"{args.save_baseline} already exists (use --overwrite to replace it)")
    player_dir, version = game.find_user_dir(), game.installed_version()
    mods, disabled_dlcs = chosen_mods(player_dir, [] if args.no_mods else args.mod, err)
    for note in missing_settings(player_dir):
        err.write(f"warning: {note}\n")
    if baseline and version and baseline.game_version and version != baseline.game_version:
        err.write(
            f"warning: the baseline was made with CK3 {baseline.game_version}, this is {version}: "
            "some differences can come from the game\n"
        )

    run_dir = next_run_folder(Path(args.output))
    out.write(f"Loading CK3 with {_count(len(mods), 'mod')}, without a window...\n")
    out.flush()
    try:
        result = load_separately(
            run_dir,
            player_dir=player_dir,
            mods=mods,
            disabled_dlcs=disabled_dlcs,
            timeout=args.timeout,
        )
    except LoadTimeout as exc:
        raise CommandError(f"{exc} (logs in {run_dir})") from exc

    names = {mod.descriptor: mod.name for mod in mods}
    groups = group_errors(result.errors, {mod.descriptor: mod.folder for mod in mods})
    (run_dir / "errors.txt").write_text(
        "\n".join(format_groups(groups, names)).strip() + "\n", encoding="utf-8"
    )
    problem = _load_problem(result)
    if baseline is None or problem:
        comparison = Comparison(new=groups)
        out.write(f"{_count(len(groups), 'different error')} in {result.duration:.0f} s.\n")
    else:
        comparison = compare(groups, baseline)
        out.write(
            f"{_count(len(comparison.new), 'new error')} since the baseline of {baseline.created} "
            f"({len(comparison.known)} known, {len(comparison.more)} more frequent, "
            f"{len(comparison.gone)} gone), in {result.duration:.0f} s.\n"
        )
    for line in format_groups(comparison.new, names, limit=_SHOWN):
        out.write(line + "\n")
    if comparison.more:
        out.write("\nKnown errors, more frequent than in the baseline:\n")
        before = {group.signature: count for group, count in comparison.more}
        more = [group for group, _ in comparison.more]
        for line in format_groups(more, names, before, limit=_SHOWN):
            out.write(line + "\n")
    out.write(f"\nEvery error of this load: {run_dir / 'errors.txt'}\n")
    if problem:
        raise CommandError(
            f"{problem}: the list above may be incomplete, no baseline was used or saved"
        )
    if args.save_baseline:
        write_baseline(
            args.save_baseline,
            groups,
            created=datetime.now().astimezone().isoformat(timespec="seconds"),
            game_version=version,
            mods=names,
            overwrite=args.overwrite,
        )
        out.write(f"Baseline saved: {args.save_baseline}\n")
    return 1 if baseline is not None and comparison.new else 0


def _load_problem(result) -> str | None:
    """Why the errors of this load cannot be trusted to be complete, or None."""
    if not result.log_written:
        return "the game wrote no debug.log in the separate user folder"
    if result.exit_code != 0 or not result.history_done:
        return f"the game stopped before the end of loading (exit code {result.exit_code})"
    if result.missing_mods:
        return f"the game did not load {', '.join(result.missing_mods)}"
    return None
