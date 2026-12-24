"""The ``init`` command: write a first test for a mod, as a scenario file.

It never launches the game. The file is checked like ``run`` would before it is written, and
an existing file is never replaced.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from collections.abc import Sequence
from contextlib import suppress
from pathlib import Path
from typing import TextIO

from .mod_trials import dependencies
from .mods import ModDescriptorError
from .saves_cli import SAVES_DIR, FolderRefused, find_folder
from .scenario import SUFFIX, ScenarioFileError, _toml, check_setup, parse_scenario
from .separate_load import ModInfo, normalize_descriptor, read_mod
from .starting_save import SaveRefused, check_starting_save, close_names, missing_save
from .user_folder import folder_argument

_GUIDE_URL = "https://github.com/aThorigny/puppetking/blob/main/docs/scenarios.md"
_PLAIN_WORD_RE = re.compile(r"[\w.:\\/~+-]+")

# What comes after "#" without a space is the example: removing the "#" must give a valid test.
_TEMPLATE = """\
# First test of a mod. Guide: {guide}
#
# The game starts from the save below with these mods, then 30 days pass. The test fails when
# the game reports an error about a file of these mods, while loading or while a script runs.
#
# If it passes, the mod can still have mistakes: only the errors that the game writes with the
# name of a file of the mod are seen here, and an event or a decision that did not happen in
# these 30 days was not tried. The characters led by the AI do nothing during the test: write
# ai = true under "mods" to let them act.

name = {name}
save = {save}
mods = {mods}

[[step]]
name = "The mod loads without errors"
expect = [{{ no_mod_errors = true }}]

# "no_mod_errors" looks at everything since the game started: an error made while loading is
# shown by both steps.
[[step]]
name = "30 days pass without errors"
advance = 30
expect = [{{ no_mod_errors = true }}]

# To go further: run an effect, then check a value. Here, the character you play gets 100 gold.
# Remove the "#" at the start of the lines below to try it, then put your own effect. Every
# check you can write is in the guide.
#
#[[step]]
#save = "before"
#
#[[step]]
#name = "The effect gives 100 gold"
#run = "effect add_gold = 100"
#
#[[step]]
#save = "after"
#expect = [
#  {{ character = "player", field = "gold", change_from = "before", about = 100, tolerance = 1 }},
#]
"""


class InitRefused(Exception):
    """Nothing was written; the message is shown to the user."""


def add_command(subparsers: argparse._SubParsersAction) -> None:
    """Add the ``init`` command to the main parser."""
    parser = subparsers.add_parser(
        "init",
        help="Write a first test for your mod (never launches the game)",
        description=(
            "Write a first test for your mod: a small text file that 'run' plays in the game. "
            "Without --mod, list your mods. Nothing is launched, and an existing file is never "
            "replaced. Exit code: 0 when the test was written, 1 otherwise."
        ),
    )
    parser.add_argument(
        "--mod",
        action="append",
        default=[],
        metavar="mod/NAME.mod",
        help=(
            "mod to test; if it needs other mods, repeat the option in load order, with the mod "
            "to test last"
        ),
    )
    parser.add_argument(
        "--save",
        default=None,
        metavar="NAME",
        help="starting save, without .ck3 ('python -m puppetking saves' lists them)",
    )
    parser.add_argument(
        "--output",
        default=None,
        metavar="FOLDER",
        help="folder for the file, created if needed (default: the current folder)",
    )
    parser.add_argument(
        "--user-dir",
        type=folder_argument,
        default=None,
        metavar="FOLDER",
        help="existing CK3 user folder to use instead of the one in Documents",
    )


def _descriptors(user_dir: Path) -> list[str]:
    folder = user_dir / "mod"
    try:
        names = [item.name for item in folder.iterdir() if item.suffix.casefold() == ".mod"]
    except FileNotFoundError:
        return []
    except OSError as exc:
        raise InitRefused(f"cannot read {folder}: {exc.strerror or exc}") from exc
    return [f"mod/{name}" for name in sorted(names, key=str.casefold)]


def _one_line(text: str) -> str:
    """``text`` on one line, without the characters that a text file cannot show."""
    return " ".join("".join(c if c.isprintable() else " " for c in text).split())


def _next_command(mods: Sequence[str], save: str | None, args: argparse.Namespace) -> str:
    """The command to type next, with what the user already gave."""
    words = ["python -m puppetking init"]
    for mod in mods:
        words += ["--mod", _quoted(mod)]
    words += ["--save", _quoted(save) if save is not None else "NAME"]
    if args.output is not None:
        words += ["--output", _quoted(args.output)]
    if args.user_dir is not None:
        words += ["--user-dir", _quoted(args.user_dir)]
    return " ".join(words)


def _mod_list(user_dir: Path, args: argparse.Namespace) -> str:
    known = _descriptors(user_dir)
    if not known:
        return (
            f"no mod in {user_dir / 'mod'}. A mod is found by its .mod file there: the CK3 "
            "launcher writes one for each mod you create or install"
        )
    width = max(map(len, known))
    lines = ["say which mod to test with --mod. Your mods:"]
    usable = []
    for descriptor in known:
        try:
            title = _one_line(read_mod(user_dir, descriptor).name)
            usable.append(descriptor)
        except (ModDescriptorError, OSError):
            title = "(cannot be used: its folder was not found)"
        lines.append(f"  {descriptor:<{width}}  {title}")
    if usable:
        lines += ["", "For example:", "", f"  {_next_command(usable[:1], args.save, args)}", ""]
    return "\n".join(lines)


def _find_mods(user_dir: Path, wanted: Sequence[str]) -> list[ModInfo]:
    known = {name.casefold(): name for name in _descriptors(user_dir)}
    mods: dict[str, ModInfo] = {}
    for text in wanted:
        try:
            descriptor = known.get(normalize_descriptor(text).casefold())
        except ModDescriptorError:
            descriptor = None
        if descriptor is None:
            name = re.split(r"[\\/]", text.strip())[-1]
            if not name.casefold().endswith(".mod"):
                name += ".mod"
            close = close_names(f"mod/{name}", known.values())
            advice = (
                f"did you mean: {', '.join(close)}"
                if close
                else "without --mod, this command lists your mods"
            )
            raise InitRefused(f"mod {text!r} not found in {user_dir / 'mod'}; {advice}")
        try:
            mods[descriptor] = read_mod(user_dir, descriptor)
        except (ModDescriptorError, OSError) as exc:
            raise InitRefused(str(exc)) from exc
    return list(mods.values())


def _check_save(user_dir: Path, name: str) -> None:
    folder = user_dir / SAVES_DIR
    path = folder / f"{name}.ck3"
    if not path.is_file():
        raise InitRefused(f"{missing_save(folder, name)}. 'python -m puppetking saves' lists them")
    try:
        check_starting_save(path)
    except SaveRefused as exc:
        raise InitRefused(
            f"the save {name!r} cannot be used: {exc}. "
            "'python -m puppetking saves' lists those that can"
        ) from exc
    except OSError as exc:
        raise InitRefused(f"cannot read {path}: {exc.strerror or exc}") from exc


def write_text(mods: Sequence[ModInfo], save: str) -> str:
    """Return the text of the first test of the last mod of ``mods``."""

    def toml(value: object) -> str:
        return _toml(value).replace("\x7f", "\\u007F")

    return _TEMPLATE.format(
        guide=_GUIDE_URL,
        name=toml(f"First test of {_one_line(mods[-1].name)}"),
        save=toml(save),
        mods=toml([mod.descriptor for mod in mods]),
    )


def _refuse_current_folder(folder: Path, user_dir: Path, mods: Sequence[ModInfo]) -> None:
    """The user did not name this folder: do not leave a file among those of the game."""
    here = folder.resolve()
    for place, what in ((user_dir, "the CK3 user folder"), *((m.folder, "a mod") for m in mods)):
        if here.is_relative_to(place.resolve()):
            raise InitRefused(
                f"the current folder is inside {what} ({place}): go to another folder, or name "
                "the folder for the test with --output"
            )


def _quoted(text: str) -> str:
    """``text`` as one word of a PowerShell or cmd command line."""
    if _PLAIN_WORD_RE.fullmatch(text):
        return text
    # Between double quotes, PowerShell would replace what follows "$" or "`".
    return "'" + text.replace("'", "''") + "'" if re.search(r"[$`]", text) else f'"{text}"'


def _run_command_line(path: Path, user_dir: str | None) -> str:
    shown = path
    with suppress(ValueError):
        shown = path.relative_to(Path.cwd())
    text = str(shown)
    if text.startswith("-"):  # it would be taken for an option
        text = os.path.join(".", text)
    words = ["python -m puppetking run", _quoted(text)]
    if user_dir is not None:
        words += ["--user-dir", _quoted(os.path.abspath(user_dir))]
    return " ".join(words)


def _init(args: argparse.Namespace, out: TextIO) -> None:
    user_dir = find_folder(args.user_dir)
    if not args.mod:
        raise InitRefused(_mod_list(user_dir, args))
    mods = _find_mods(user_dir, args.mod)
    if args.save is None:
        raise InitRefused(
            "say which save the test starts from with --save. "
            "'python -m puppetking saves' lists those that can be used. Then type, with the name "
            "of the save:\n\n"
            f"  {_next_command([mod.descriptor for mod in mods], None, args)}\n"
        )
    _check_save(user_dir, args.save)

    folder = Path(os.path.abspath(args.output or "."))
    if args.output is None:
        _refuse_current_folder(folder, user_dir, mods)
    path = folder / (Path(mods[-1].descriptor).stem + SUFFIX)
    exists = InitRefused(
        f"{path} already exists, and it was left as it is. Rename it, or choose another folder "
        "with --output"
    )
    if os.path.lexists(path):
        raise exists
    text = write_text(mods, args.save)
    try:
        check_setup(parse_scenario(text, path), user_dir)
        data = text.encode("utf-8")
    except (ScenarioFileError, UnicodeEncodeError) as exc:
        raise InitRefused(f"no valid test can be written with these names: {exc}") from exc
    try:
        if not folder.is_dir():
            folder.mkdir(parents=True)
    except OSError as exc:
        raise InitRefused(f"cannot create {folder}: {exc.strerror or exc}") from exc
    try:
        f = open(path, "xb")
    except FileExistsError:
        raise exists from None
    except OSError as exc:
        raise InitRefused(f"cannot write {path}: {exc.strerror or exc}") from exc
    try:
        with f:
            f.write(data)
    except OSError as exc:  # a full disk: do not leave half a test
        with suppress(OSError):
            path.unlink()
        raise InitRefused(f"cannot write {path}: {exc.strerror or exc}") from exc

    out.write(f"Written: {path}\n")
    for warning in dependencies(mods)[1]:
        out.write(f"warning: {warning}. If the game needs it, add it with --mod before the mod\n")
    out.write(
        "It checks that the mod loads and that 30 days pass without an error in its files.\n\n"
        "To run it, close Crusader Kings III, then:\n\n"
        f"  {_run_command_line(path, args.user_dir)}\n"
    )


def run_command(
    args: argparse.Namespace, out: TextIO | None = None, err: TextIO | None = None
) -> int:
    """Run ``init``. Returns ``0`` when the test was written, or ``1``."""
    out = sys.stdout if out is None else out
    err = sys.stderr if err is None else err
    try:
        _init(args, out)
    except (InitRefused, FolderRefused) as exc:
        err.write(f"{exc}\nNothing was written.\n")
        return 1
    return 0


__all__ = ["add_command", "run_command", "write_text"]
