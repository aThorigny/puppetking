"""Command lines that load mods to look for problems: ``errors`` and ``find-mod``.

They launch the game without a window, in a separate user folder: the player's mod list and
saves are never written to.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import sys
from collections.abc import Iterable, Mapping
from datetime import datetime
from pathlib import Path
from typing import TextIO

from .error_baseline import Comparison, compare, read_baseline, write_baseline
from .error_groups import ErrorGroup, group_errors, signature, without_time
from .game_queue import DEFAULT_WAIT, EXIT_BUSY, WAIT_HELP, wait_argument
from .mod_search import Trial, find_smallest_group
from .mod_trials import (
    Journal,
    TrialResult,
    Trials,
    dependencies,
    describe_result,
    fewest_launches_left,
    mod_fingerprint,
)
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
        metavar="FOLDER",
        help="folder for the logs of each load (default: %(default)s)",
    )
    errors.add_argument(
        "--timeout",
        type=_positive_seconds,
        default=600,
        metavar="SECONDS",
        help="close the game if it is still loading after that long (default: %(default)s)",
    )
    _add_wait(errors)

    find = subparsers.add_parser(
        "find-mod",
        help="Find which mods make the game crash, or write an error, while loading",
        description=(
            "Launch the game again and again without a window, with fewer and fewer mods, to "
            "find the smallest group with which it crashes while loading (or writes the error "
            "given with --error). Your mod list and your saves are never written to. Press "
            "Ctrl+C to stop; the same command goes on later. Exit code: 0 when a group is "
            "found, 1 when there is no sure answer, 2 on an error."
        ),
    )
    find.add_argument(
        "--error",
        default=None,
        metavar="TEXT",
        help="look for this text in error.log instead of a crash (line numbers do not matter)",
    )
    find.add_argument(
        "--mod",
        action="append",
        default=None,
        metavar="mod/NAME.mod",
        help="mod to test instead of your current mod list (repeat for all, in load order)",
    )
    find.add_argument(
        "--always-load",
        action="append",
        default=[],
        metavar="mod/NAME.mod",
        help="mod that stays loaded in every launch (repeat for several)",
    )
    find.add_argument(
        "--without",
        action="append",
        default=[],
        metavar="mod/NAME.mod",
        help="mod to leave out, for example one already found (repeat for several)",
    )
    find.add_argument(
        "--output",
        default="puppetking-results/find-mod",
        metavar="FOLDER",
        help="folder for the journal and the logs (default: %(default)s)",
    )
    find.add_argument(
        "--timeout",
        type=_positive_seconds,
        default=600,
        metavar="SECONDS",
        help="close the game if it is still loading after that long (default: %(default)s)",
    )
    _add_wait(find)


def _add_wait(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--wait", type=wait_argument, default=DEFAULT_WAIT, metavar="MINUTES", help=WAIT_HELP
    )


def run_command(
    args: argparse.Namespace, out: TextIO | None = None, err: TextIO | None = None
) -> int:
    """Run a command of this module and return its exit code."""
    from .game import GameBusy, PilotError

    out = sys.stdout if out is None else out
    err = sys.stderr if err is None else err
    try:
        run = _run_find_mod if args.command == "find-mod" else _run_errors
        return run(args, out, err)
    except GameBusy as exc:
        err.write(f"error: {exc}\n")
        return EXIT_BUSY
    except (CommandError, PilotError, PlayerFilesChanged, OSError, ValueError) as exc:
        err.write(f"error: {exc}\n")
    except KeyboardInterrupt:
        again = " Run the same command to go on." if args.command == "find-mod" else ""
        err.write(f"Stopped.{again}\n")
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
            wait=args.wait,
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


def _descriptor(name: str) -> str:
    try:
        return normalize_descriptor(name)
    except ModDescriptorError:
        return name


def _file_digest(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()[:16]
    except FileNotFoundError:
        return None


def _run_find_mod(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    from . import game

    if args.error is not None and not signature(args.error):
        raise CommandError("--error needs a text")
    player_dir, exe, output = game.find_user_dir(), game.find_exe(), Path(args.output)
    if output.resolve().is_relative_to(player_dir.resolve()):
        raise CommandError(f"the output folder cannot be inside the CK3 user folder: {output}")
    mods, disabled_dlcs = chosen_mods(player_dir, args.mod, err)
    left_out = {normalize_descriptor(name) for name in args.without}
    for name in sorted(left_out - {mod.descriptor for mod in mods}):
        raise CommandError(f"--without {name}: this mod is not in the list to test")
    mods = [mod for mod in mods if mod.descriptor not in left_out]
    if not mods:
        raise CommandError("no mod to test: your current mod list is empty (or use --mod)")
    names = {mod.descriptor: mod.name for mod in mods}
    keep = [normalize_descriptor(name) for name in args.always_load]
    for name in keep:
        if name not in names:
            raise CommandError(f"--always-load {name}: this mod is not in the list to test")
    needs, warnings = dependencies(mods)
    for warning in warnings:
        err.write(f"warning: {warning}\n")
    conditions = missing_settings(player_dir)
    if args.mod is None:
        tested = {mod.descriptor for mod in mods} | left_out
        unread = [name for name in read_playset(player_dir).mods if _descriptor(name) not in tested]
        if unread:
            conditions.append(
                f"{_count(len(unread), 'mod')} of your list could not be read and "
                f"{'was' if len(unread) == 1 else 'were'} never loaded: {', '.join(unread)}"
            )
    for note in missing_settings(player_dir):
        err.write(f"warning: {note}\n")

    installed = exe.stat()
    settings = player_dir / "pdx_settings.txt"
    journal = Journal(
        output,
        {
            "mods": [[mod.descriptor, mod_fingerprint(player_dir, mod, output)] for mod in mods],
            "settings": _file_digest(settings),
            "disabled_dlcs": list(disabled_dlcs),
            "keep": sorted(set(keep)),
            "needs": needs,
            "error": args.error,
            "game": [installed.st_size, installed.st_mtime_ns],
        },
    )
    journal.open()
    if journal.moved_to:
        out.write(f"New search. The earlier one is kept in {journal.moved_to}\n")
    elif journal.trials:
        out.write(f"Going on with the search in {output}.\n")
    problem = "this error" if args.error else "a crash while loading"
    out.write(
        f"Looking for {problem} with {_count(len(mods), 'mod')}. The game is launched many times, "
        "without a window. To play meanwhile: python -m puppetking queue reserve. Ctrl+C stops, "
        "and the same command goes on later.\n"
    )

    def on_start(trial: Trial, number: int, seconds: float | None) -> None:
        left = fewest_launches_left(trial)
        time = f", {max(1, round(left * seconds / 60))} min or more" if seconds else ""
        what = {
            "all": "the full list",
            "none": "only the mods to keep" if keep else "no mod",
            "confirm": "the group found, once more",
            "others": "the full list without this group",
        }.get(trial.purpose, f"{trial.suspects} still in question")
        out.write(
            f"Launch {number}: {_count(len(trial.mods), 'mod')}, {what} "
            f"(at best {left} {'launch' if left == 1 else 'launches'} left{time})\n"
        )
        out.flush()

    def on_end(trial: Trial, result: TrialResult) -> None:
        verdict = {"bad": "problem", "good": "no problem", "unknown": "no answer"}[result.outcome]
        detail = "" if result.outcome == "good" else f" ({result.reason})"
        known = f"Already done: {_count(len(trial.mods), 'mod')}, " if result.resumed else "  "
        out.write(f"{known}{verdict}{detail}\n")
        out.flush()

    trials = Trials(
        output,
        journal,
        player_dir=player_dir,
        mods=mods,
        disabled_dlcs=disabled_dlcs,
        next_folder=next_run_folder,
        timeout=args.timeout,
        wait=args.wait,
        error=args.error,
        on_start=on_start,
        on_end=on_end,
    )
    result = find_smallest_group(names, trials, requires=needs, keep=keep)
    journal.finish(result)
    lines = describe_result(
        result, names=names, problem=problem, keep=keep, results=trials.results
    )
    if conditions:
        lines += ["", "Launches made in a separate user folder, with these differences:"]
        lines += [f"  - {note}" for note in conditions]
    text = "\n".join(lines)
    (output / "find-mod-result.txt").write_text(text + "\n", encoding="utf-8")
    out.write(f"\n{text}\n\nJournal and logs of each launch: {output}\n")
    return 0 if result.status == "found" else 1
