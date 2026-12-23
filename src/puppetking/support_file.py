"""The ``support-file`` command: one zip to attach to a bug report.

It gathers the few text files of a run that explain a problem, and hides in each of them the
Windows user name, the computer name, the folders and the webhook addresses. Nothing is sent,
and no save or image is ever included: only the files named here can enter the zip.
"""

from __future__ import annotations

import argparse
import io
import os
import re
import sys
import zipfile
from collections import deque
from collections.abc import Callable, Iterable
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import TextIO

from .guardian import read_snapshot, recorded_process
from .output_files import GUARDIAN_DIR
from .personal_data import Cleaner, read_lines
from .run_results import RESULTS_FILE
from .status import LIVE_STATES, STATUS_FILE, read_status
from .user_folder import folder_argument

ZIP_NAME = "puppetking-support"
LAST_LINES = 2000
# A mod can write the same error thousands of times: a zip too large cannot be attached.
ERROR_LINES = 20_000
CONTENTS_FILE = "contents.txt"
PILOT_LOG = "pilot_log.txt"
RUN_FILES = (PILOT_LOG, "report.md", RESULTS_FILE)
GAME_LOGS = ("error.log", "debug.log")

_ENABLED_MOD_RE = re.compile(r"\|mod/[^|]+\|Enabled$", re.IGNORECASE)
_LOG_PREFIX_RE = re.compile(r"^(?:\[[^\]]*\])+: ")
_CLOCK_RE = re.compile(r"^\[(\d\d):(\d\d):(\d\d)\]")
_LAUNCH_RE = re.compile(r"^\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\] CK3 version:", re.MULTILINE)
# The first line of debug.log comes at most this long after the launch (see Game.launch).
_LAUNCH_MARGIN = timedelta(seconds=120)


class SupportRefused(Exception):
    """No file was written; the message is shown to the user."""


# --- files -----------------------------------------------------------------------
@dataclass
class Contents:
    """What goes in the zip: the texts, a note for some of them, and what is missing."""

    texts: dict[str, str] = field(default_factory=dict)
    notes: dict[str, str] = field(default_factory=dict)
    missing: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def add(self, name: str, text: str, note: str = "") -> None:
        self.texts[name] = text
        self.notes[name] = note

    def lines(self) -> list[str]:
        width = max(map(len, [*self.texts, CONTENTS_FILE]))
        lines = ["In this file:"]
        lines += [f"  {name:<{width}}  {note}".rstrip() for name, note in self.notes.items()]
        lines.append(f"  {CONTENTS_FILE:<{width}}  this list")
        if self.missing:
            lines += ["Not found:", *(f"  {text}" for text in self.missing)]
        return lines + [f"Notice: {text}" for text in self.warnings]


def _reason(exc: OSError) -> str:
    return f"cannot be read ({exc.strerror or type(exc).__name__})"


def _read_log(path: Path) -> tuple[list[str], list[str], str]:
    """Return the last lines of ``debug.log``, its lines about enabled mods, and its first one."""
    last: deque[str] = deque(maxlen=LAST_LINES)
    mods: dict[str, None] = {}
    first = ""
    for line in read_lines(path):
        first = first or line
        last.append(line)
        if _ENABLED_MOD_RE.search(line.strip().replace("\\", "/")):
            mods[_LOG_PREFIX_RE.sub("", line.strip())] = None
    return list(last), list(mods), first


def _read_errors(path: Path) -> tuple[list[str], str]:
    """Return the lines of ``error.log``, without the middle of a huge one, and a note."""
    start: list[str] = []
    end: deque[str] = deque(maxlen=ERROR_LINES)
    total = 0
    for line in read_lines(path):
        total += 1
        (start if total <= ERROR_LINES else end).append(line)
    left_out = total - len(start) - len(end)
    if not left_out:
        return [*start, *end], ""
    cut = f"[... {left_out} lines left out here ...]"
    return [*start, cut, *end], f", without {left_out} lines in the middle"


def _log_start(path: Path, first_line: str) -> datetime | None:
    """When the game started ``debug.log``: its lines give the time, and the file the day."""
    match = _CLOCK_RE.match(first_line)
    if match is None:
        return None
    try:
        written = datetime.fromtimestamp(path.stat().st_mtime)
        hour, minute, second = map(int, match.groups())
        start = written.replace(hour=hour, minute=minute, second=second, microsecond=0)
    except (OSError, OverflowError, ValueError):
        return None
    return start - timedelta(days=1) if start > written + timedelta(seconds=2) else start


def _last_launch(output: Path) -> datetime | None:
    try:
        text = (output / PILOT_LOG).read_text(encoding="utf-8", errors="replace")
        return datetime.strptime(_LAUNCH_RE.findall(text)[-1], "%Y-%m-%d %H:%M:%S")
    except (OSError, IndexError, ValueError):
        return None


def _modified(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def _other_game(output: Path, logs: Path, first_line: str) -> str | None:
    """Say so when the logs of the CK3 user folder are not those of the last launch of the run."""
    launch, start = _last_launch(output), _log_start(logs / "debug.log", first_line)
    if launch is not None and start is not None:
        if start > launch + _LAUNCH_MARGIN:
            return "later"
        return "earlier" if start < launch - _LAUNCH_MARGIN else None
    end = max(_modified(output / name) for name in (*RUN_FILES, STATUS_FILE))
    written = max(_modified(logs / name) for name in GAME_LOGS)
    return "later" if written > end + _LAUNCH_MARGIN.total_seconds() else None


def _refuse_unfinished(output: Path) -> None:
    status = read_status(output)
    alive = status is not None and status.get("state") in LIVE_STATES and not status["stale"]
    with suppress(OSError, ValueError):
        session = recorded_process(read_snapshot(output / GUARDIAN_DIR), "session")
        alive = alive or (session is not None and session.is_alive())
    if alive:
        raise SupportRefused(
            f"the run of {output} is still going on: wait until it ends, then try again"
        )


def _check_folder(folder: str) -> Path:
    output = Path(os.path.abspath(folder))
    if not output.is_dir():
        raise SupportRefused(f"no such folder: {output}")
    names = (*RUN_FILES, *GAME_LOGS)
    if any((output / name).is_file() for name in names):
        return output
    # "run" and "errors" write one folder for each launch.
    inside = [
        str(item)
        for item in sorted(output.iterdir(), key=_modified, reverse=True)
        if item.name != "logs"  # that of a CK3 user folder
        and any((item / name).is_file() for name in names)
    ]
    advice = (
        "It holds several runs; name one of them, the newest first:\n  " + "\n  ".join(inside[:5])
        if inside
        else "Name the folder that holds pilot_log.txt or report.md"
    )
    raise SupportRefused(f"{output} is not the output folder of a run. {advice}")


def gather(output: Path, user_dir: Path, doctor: Callable[[TextIO, Path], object]) -> Contents:
    """Read the files of the run in ``output``, and clean them."""
    contents = Contents()
    clean = Cleaner(output, user_dir)
    printed = io.StringIO()
    try:
        doctor(printed, user_dir)
    except Exception as exc:  # noqa: BLE001 - the other files are still useful
        contents.missing.append(f"doctor.txt: the check stopped ({type(exc).__name__})")
    if printed.getvalue():
        contents.add("doctor.txt", clean(printed.getvalue()), "this computer, as of now")

    for name in RUN_FILES:
        try:
            text = "\n".join(read_lines(output / name)) + "\n"
        except FileNotFoundError:
            only = " (written by pytest only)" if name == RESULTS_FILE else ""
            contents.missing.append(f"{name}{only}")
        except OSError as exc:
            contents.missing.append(f"{name}: {_reason(exc)}")
        else:
            contents.add(name, clean.json(text) if name == RESULTS_FILE else clean(text))

    kept = any((output / name).is_file() for name in GAME_LOGS)
    logs = output if kept else user_dir / "logs"
    place = "from the folder of the run" if kept else "from the CK3 user folder"
    try:
        errors, note = _read_errors(logs / "error.log")
        contents.add("error.log", clean("\n".join([*errors, ""])), place + note)
    except FileNotFoundError:
        contents.missing.append("error.log")
    except OSError as exc:
        contents.missing.append(f"error.log: {_reason(exc)}")
    first = ""
    try:
        last, mods, first = _read_log(logs / "debug.log")
    except FileNotFoundError:
        contents.missing += ["debug.log", "mods.txt: it is read from debug.log"]
    except OSError as exc:
        contents.missing += [f"debug.log: {_reason(exc)}", "mods.txt: it is read from debug.log"]
    else:
        contents.add("debug.log", clean("\n".join(last) + "\n"), f"{place}, last {len(last)} lines")
        listed = "\n".join(mods) if mods else "debug.log lists no enabled mod"
        contents.add("mods.txt", clean(listed + "\n"), "mods that debug.log lists as enabled")

    if not kept and any(name in contents.texts for name in GAME_LOGS):
        other = _other_game(output, logs, first)
        if other is not None:
            found = "error.log, debug.log and mods.txt"
            contents.warnings.append(
                f"{found} come from a later game than this run: the game replaces its logs at "
                "each launch"
                if other == "later"
                else f"{found} come from an earlier game than this run. If the run used another "
                "CK3 user folder, give it with --user-dir"
            )
    return contents


def write_zip(folder: Path, contents: Contents) -> Path:
    """Write the zip in ``folder`` under a name that is still free, and return its path."""
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, text in contents.texts.items():
            archive.writestr(name, text)
        archive.writestr(CONTENTS_FILE, "\n".join(contents.lines()) + "\n")
    number = 1
    while True:
        suffix = "" if number == 1 else f"-{number}"
        path = folder / f"{ZIP_NAME}{suffix}.zip"
        try:
            f = open(path, "xb")
        except FileExistsError:
            number += 1
            continue
        try:
            with f:
                f.write(data.getvalue())
        except OSError:
            path.unlink(missing_ok=True)
            raise
        return path


# --- command ---------------------------------------------------------------------
def add_command(subparsers: argparse._SubParsersAction) -> None:
    """Add the ``support-file`` command to the main parser."""
    parser = subparsers.add_parser(
        "support-file",
        help="Prepare one file to attach to a bug report (sends nothing)",
        description=(
            "Write one zip with what explains a problem: the output of doctor, the reports of a "
            "run and the logs of the game. Your user name, computer name and folders are hidden. "
            "No save and no image is included, and nothing is sent. Exit code: 0 when the file "
            "was written, 1 otherwise."
        ),
    )
    parser.add_argument(
        "folder",
        metavar="FOLDER",
        help="output folder of the run (it holds pilot_log.txt or report.md)",
    )
    parser.add_argument(
        "--user-dir",
        type=folder_argument,
        default=None,
        metavar="FOLDER",
        help="CK3 user folder of the run, when it was not the one in Documents",
    )


def _print(lines: Iterable[str], out: TextIO) -> None:
    for line in lines:
        out.write(line + "\n")


def run_command(
    args: argparse.Namespace,
    doctor: Callable[[TextIO, Path], object],
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    """Run ``support-file``. Returns ``0`` when the zip was written, or ``1``."""
    out = sys.stdout if out is None else out
    err = sys.stderr if err is None else err
    try:
        if args.user_dir is None:
            from . import game

            user_dir = game.find_user_dir()
        else:
            user_dir = Path(os.path.abspath(args.user_dir))
            if not user_dir.is_dir():
                raise SupportRefused(f"CK3 user folder not found: {user_dir}")
        output = _check_folder(args.folder)
        _refuse_unfinished(output)
        contents = gather(output, user_dir, doctor)
        path = write_zip(Path.cwd(), contents)
    except SupportRefused as exc:
        err.write(f"{exc}\nNothing was written.\n")
        return 1
    except OSError as exc:
        err.write(f"error: {exc}\nNothing was written.\n")
        return 1
    _print([f"Written: {path}", "", *contents.lines(), ""], out)
    _print(
        [
            "Nothing was sent. BEFORE YOU SHARE IT, open it and read each file.",
            "Hidden: your user name (every word equal to it), computer name and folders, webhook",
            "and e-mail addresses, Steam ids. Puppet King cannot recognise other personal text,",
            "such as a real name in the name of a save, a mod or a character.",
            "No save and no image is in it.",
        ],
        out,
    )
    return 0


__all__ = ["Contents", "add_command", "gather", "run_command", "write_zip"]
