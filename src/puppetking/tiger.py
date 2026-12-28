"""Check the files of a mod with ck3-tiger, a separate program that the user installed.

ck3-tiger (https://github.com/amtep/tiger) is under the GPL: Puppet King only starts it and
reads its answer. It never ships, copies, downloads or updates it. Pure Python: Windows is
only needed to find the installed game.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import time
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from .error_baseline import write_json
from .mods import ModDescriptorError
from .separate_load import _COMMENT_RE, ModInfo, normalize_descriptor, read_mod

PROGRAM_ENV = "PUPPETKING_TIGER"
PROGRAM = "ck3-tiger"
RELEASES = "https://github.com/amtep/tiger/releases"
NOT_FOUND = (
    f"{PROGRAM} not found: get it from {RELEASES}, unpack it, and set the environment "
    f"variable {PROGRAM_ENV} to the full path of the program"
)
# The duration on a real mod is not measured yet [?]: long enough to never cut a slow PC.
DEFAULT_TIMEOUT = 300.0
SHOWN = 20
SERIOUS = ("fatal", "error")

_SEVERITIES = ("fatal", "error", "warning", "untidy", "tips")
_VERSION_TIMEOUT = 15.0
_POLL = 0.2
_REASON_MAX = 300
# Texts in quotes are matched first, so that a "path = x" inside a name is not taken for one.
_PATH_VALUE_RE = re.compile(r'"[^"]*"|(?<![^\s{}])path\s*=\s*("[^"]*"|[^\s{}]+)')
# Never from the middle of a number: a very long one would take seconds.
_VERSION_RE = re.compile(r"(?<!\d)\d+(?:\.\d+)+")
_FORMAT = 1
_KIND = "ck3-tiger remarks"


class TigerError(Exception):
    """ck3-tiger could not check the mods, or a record cannot be used."""


@dataclass(frozen=True)
class Place:
    """Where a remark points to. ``text`` is the line of the file, ``tag`` a note on it."""

    path: str
    line: int | None = None
    text: str | None = None
    tag: str | None = None


@dataclass(frozen=True)
class Remark:
    """One remark of ck3-tiger."""

    severity: str
    confidence: str
    key: str
    message: str
    places: tuple[Place, ...] = ()


@dataclass(frozen=True)
class ModCheck:
    """Result for one mod.

    ``in_record`` is ``None`` without a record, ``True`` when ``remarks`` holds only those
    that are not in the record, and ``False`` when the record does not know the mod.
    ``problem`` says why the mod was not checked.
    """

    descriptor: str
    name: str
    remarks: tuple[Remark, ...] = ()
    in_record: bool | None = None
    problem: str | None = None

    @property
    def new_serious(self) -> int:
        """Number of new remarks that are an ``error`` or a ``fatal``."""
        if not self.in_record:
            return 0
        return sum(remark.severity in SERIOUS for remark in self.remarks)


@dataclass(frozen=True)
class TigerCheck:
    """What ck3-tiger said of some mods. ``problem`` is set when none could be checked.

    ``installed`` is ``False`` when ck3-tiger was not found on this computer.
    """

    mods: tuple[ModCheck, ...] = ()
    tiger_version: str | None = None
    game_version: str | None = None
    notes: tuple[str, ...] = ()
    problem: str | None = None
    installed: bool = True

    def only(self, descriptors: Iterable[str]) -> TigerCheck:
        """The same check, with only the mods of ``descriptors``."""
        wanted = {_mod_key(name) for name in descriptors}
        return replace(self, mods=tuple(m for m in self.mods if _mod_key(m.descriptor) in wanted))


@dataclass(frozen=True)
class Record:
    """Remarks saved earlier, by mod, in the form that ``--suppress`` reads."""

    mods: Mapping[str, list[dict[str, object]]]
    created: str = "unknown date"
    tiger_version: str | None = None
    game_version: str | None = None

    def remarks_of(self, descriptor: str) -> list[dict[str, object]] | None:
        """Remarks of a mod, or ``None`` when the record does not know it."""
        key = _mod_key(descriptor)
        return next((found for name, found in self.mods.items() if _mod_key(name) == key), None)


def _mod_key(descriptor: str) -> str:
    try:
        descriptor = normalize_descriptor(descriptor)
    except ModDescriptorError:
        pass
    return descriptor.casefold()


# --- The program -------------------------------------------------------------------------


def find_program() -> Path | None:
    """Return the installed ck3-tiger, or ``None``.

    Looks in the variable ``PUPPETKING_TIGER``, then in the folders of ``PATH``. Not with
    ``shutil.which``: on Windows it also looks in the current folder, where a downloaded mod
    could hold a program of that name. Raises :class:`TigerError` for a wrong variable.
    """
    chosen = os.environ.get(PROGRAM_ENV, "").strip().strip('"')
    if chosen:
        return _chosen_program(Path(chosen))
    name = f"{PROGRAM}.exe" if os.name == "nt" else PROGRAM
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        folder = Path(entry.strip().strip('"'))
        if not folder.is_absolute():  # empty or relative: the current folder
            continue
        try:
            if (folder / name).is_file() and os.access(folder / name, os.X_OK):
                return folder / name
        except OSError:
            continue
    return None


def _chosen_program(program: Path) -> Path:
    if not program.is_absolute():
        raise TigerError(f"{PROGRAM_ENV} must be a full path, got {program}")
    try:
        is_folder, is_file = program.is_dir(), program.is_file()
    except OSError as exc:
        raise TigerError(f"{PROGRAM_ENV}: cannot read {program}: {exc.strerror or exc}") from exc
    if is_folder:
        raise TigerError(f"{PROGRAM_ENV} names a folder, not the program inside it: {program}")
    if not is_file:
        raise TigerError(f"{PROGRAM_ENV} names a file that does not exist: {program}")
    if program.suffix.lower() in (".bat", ".cmd"):  # Windows runs them through a shell
        raise TigerError(f"{PROGRAM_ENV} names a batch file, not the program: {program}")
    if program.stem.lower() == f"{PROGRAM}-auto":
        raise TigerError(f"{PROGRAM_ENV} names {program.name}: give {PROGRAM} instead")
    return program


def _command(program: Path) -> list[str]:
    """Start of the command line; the tests put Python before their fake program."""
    return [str(program)]


def _call(command: list[str], timeout: float) -> tuple[int, bytes, bytes]:
    """Run ``command`` to its end and return its exit code, stdout and stderr.

    The process is stopped after ``timeout`` seconds, and on Ctrl+C. The wait is cut in short
    ones: Windows does not interrupt a long one on Ctrl+C.
    """
    # Before the start: nothing may come between it and the "try" that stops the process.
    deadline = time.monotonic() + timeout
    try:
        process = subprocess.Popen(  # noqa: S603  argument list built by Puppet King, no shell
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, ValueError) as exc:
        reason = getattr(exc, "strerror", None) or exc
        raise TigerError(f"{PROGRAM} could not be started: {reason}") from exc
    try:
        while True:
            try:
                left = max(deadline - time.monotonic(), 0.001)
                out, err = process.communicate(timeout=min(_POLL, left))
                return process.returncode, out, err
            except subprocess.TimeoutExpired:
                if time.monotonic() >= deadline:
                    raise TigerError(f"{PROGRAM} gave no answer after {timeout:g} s") from None
    finally:
        if process.poll() is None:
            process.kill()
            try:
                process.communicate(timeout=5)
            except (subprocess.TimeoutExpired, OSError, ValueError):
                pass


def program_version(program: Path) -> str | None:
    """Return the version that ck3-tiger gives, such as ``1.19.0``, or ``None``."""
    try:
        code, out, _ = _call([*_command(program), "--version"], _VERSION_TIMEOUT)
    except TigerError:
        return None
    match = _VERSION_RE.search(out.decode("utf-8", errors="replace"))
    return match.group(0) if match and code == 0 else None


def _installed_game() -> tuple[Path, str | None]:
    """Folder of the installed game (the one that contains ``game``) and its version."""
    from .game import find_exe, installed_version

    exe = find_exe()
    folder = exe.absolute().parent.parent
    if not (folder / "game").is_dir():
        raise TigerError(f"CK3 not found in {folder} (set CK3_EXE to the path of ck3.exe)")
    return folder, installed_version(exe)


def _one_line(text: str) -> str:
    """``text`` without line breaks or control characters, which a mod could have written."""
    return "".join(ch if ch.isprintable() else "?" for ch in " ".join(text.split()))


def _reason(stderr: bytes) -> str:
    lines = [line for line in stderr.decode("utf-8", errors="replace").splitlines() if line.strip()]
    return f": {_one_line(lines[-1])[:_REASON_MAX]}" if lines else ""


def _text_or_none(value: object) -> str | None:
    if value is not None and not isinstance(value, str):
        raise TypeError("a text was expected")
    return value


def _text(value: object) -> str:
    if not isinstance(value, str):
        raise TypeError("a text was expected")
    return value


def _read_place(item: Mapping[str, object]) -> Place:
    line = item.get("linenr")
    return Place(
        path=_text(item["path"]),
        line=line if isinstance(line, int) and not isinstance(line, bool) else None,
        text=_text_or_none(item.get("line")),
        tag=_text_or_none(item.get("tag")),
    )


def _read_answer(stdout: bytes) -> tuple[Remark, ...]:
    """Remarks in the JSON of ck3-tiger. Unknown fields and severities are accepted."""
    try:
        data = json.loads(stdout.decode("utf-8"))
        if not isinstance(data, list):
            raise TypeError("a list was expected")
        return tuple(
            Remark(
                severity=_text(item["severity"]).lower(),
                confidence=_text(item["confidence"]).lower(),
                key=_text(item["key"]),
                message=_text(item["message"]),
                places=tuple(_read_place(place) for place in item["locations"]),
            )
            for item in data
        )
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError) as exc:
        raise TigerError(
            f"{PROGRAM} did not answer with the expected JSON ({type(exc).__name__}: "
            f"{_one_line(str(exc))[:_REASON_MAX]})"
        ) from exc


def read_checked_mod(user_dir: Path, descriptor: str) -> ModInfo:
    """Read a mod that ck3-tiger will look for in the same folder as Puppet King.

    ck3-tiger does not stop when it finds no mod folder: it checks the folder above, which can
    be the whole CK3 user folder. Raises :class:`ModDescriptorError` in the cases that lead there.
    """
    mod = read_mod(user_dir, descriptor)
    file = _descriptor_file(user_dir, mod.descriptor)
    if file.name.lower() == "descriptor.mod":  # ck3-tiger then ignores its path
        raise ModDescriptorError(
            f"{PROGRAM} cannot check {mod.descriptor!r}: this name is kept for the file inside "
            "the folder of a mod. Rename the one in the mod folder of the CK3 user folder"
        )
    text = _COMMENT_RE.sub(r"\1", file.read_text(encoding="utf-8-sig", errors="replace"))
    if len({value for value in _PATH_VALUE_RE.findall(text) if value}) > 1:
        raise ModDescriptorError(f"mod descriptor {mod.descriptor!r} has several path= values")
    return mod


def _descriptor_file(user_dir: Path, descriptor: str) -> Path:
    # "mod" in lower case, also when the user wrote "Mod": otherwise ck3-tiger does not
    # recognize the folder.
    return user_dir / "mod" / descriptor.replace("\\", "/").rpartition("/")[2]


def _ask(
    program: Path,
    game_dir: Path,
    user_dir: Path,
    descriptor: str,
    known: list[dict[str, object]] | None,
    timeout: float,
) -> tuple[Remark, ...]:
    command = [*_command(program), "--json", "--game", str(game_dir), "--paradox", str(user_dir)]
    # The remarks to hide go through a file, removed whatever happens.
    with tempfile.TemporaryDirectory(prefix="puppetking-", ignore_cleanup_errors=True) as folder:
        if known:
            suppress = Path(folder) / "known.json"
            suppress.write_text(json.dumps(known, ensure_ascii=False), encoding="utf-8")
            command += ["--suppress", str(suppress)]
        code, out, err = _call([*command, str(_descriptor_file(user_dir, descriptor))], timeout)
    # The exit code is 0 with or without remarks: it only tells that the check could not run.
    if code != 0:
        raise TigerError(f"{PROGRAM} ended with exit code {code}{_reason(err)}")
    return _read_answer(out)


def _check_mod(
    program: Path,
    game_dir: Path,
    user_dir: Path,
    descriptor: str,
    record: Record | None,
    timeout: float,
) -> ModCheck:
    name = descriptor
    try:
        mod = read_checked_mod(user_dir, descriptor)
        descriptor, name = mod.descriptor, mod.name
        known = record.remarks_of(descriptor) if record is not None else None
        remarks = _ask(program, game_dir, user_dir, descriptor, known, timeout)
    except (TigerError, ModDescriptorError, OSError, ValueError) as exc:
        return ModCheck(descriptor, name, problem=str(exc))
    return ModCheck(
        descriptor, name, remarks, in_record=None if record is None else known is not None
    )


def check_mods(
    program: Path,
    user_dir: Path,
    descriptors: Iterable[str],
    *,
    record: Record | None = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> TigerCheck:
    """Check each mod with ck3-tiger, one at a time, and hide the remarks of ``record``.

    A mod that cannot be checked has a ``problem``, and the others are still checked. Raises
    :class:`TigerError` when the installed game is not found.
    """
    game_dir, game_version = _installed_game()
    user_dir = Path(os.path.abspath(user_dir))
    version = program_version(program)
    names: dict[str, str] = {}
    for name in descriptors:
        names.setdefault(_mod_key(name), name)
    return TigerCheck(
        mods=tuple(
            _check_mod(program, game_dir, user_dir, name, record, timeout)
            for name in names.values()
        ),
        tiger_version=version,
        game_version=game_version,
        notes=tuple(_notes(version, game_version, record)),
    )


def _notes(tiger: str | None, game: str | None, record: Record | None) -> list[str]:
    notes = []
    if tiger is None or game is None:
        unread = [name for name, value in ((PROGRAM, tiger), ("CK3", game)) if value is None]
        notes.append(
            f"The version of {' and of '.join(unread)} could not be read: "
            "some remarks may be wrong."
        )
    elif tiger.split(".")[:2] != game.split(".")[:2]:
        notes.append(
            f"{PROGRAM} is version {tiger} and CK3 is {game}: some remarks may be wrong."
        )
    if record is not None:
        for label, before, now in (
            (PROGRAM, record.tiger_version, tiger),
            ("CK3", record.game_version, game),
        ):
            if before and now and before != now:
                notes.append(
                    f"The record was made with {label} {before}, this is {now}: some new remarks "
                    "can come from that. Save a new record if it no longer works."
                )
    return notes


# --- The record --------------------------------------------------------------------------


def read_record(path: str | Path) -> Record:
    """Read a record of remarks. Raises :class:`TigerError` if it is missing or not one."""
    source = Path(path)
    try:
        data = json.loads(source.read_text(encoding="utf-8-sig"))
    except OSError as exc:
        raise TigerError(f"cannot read the record {source}: {exc.strerror or exc}") from exc
    except (ValueError, RecursionError) as exc:
        raise TigerError(f"{source} is not a record of {PROGRAM} remarks: {exc}") from exc
    if (
        not isinstance(data, dict)
        or data.get("kind") != _KIND
        or not isinstance(data.get("mods"), dict)
    ):
        raise TigerError(
            f"{source} is not a record of {PROGRAM} remarks "
            "(save one with: python -m puppetking tiger --save-baseline FILE)"
        )
    if data.get("format") != _FORMAT:
        raise TigerError(f"{source} has a format that this version cannot read")
    try:
        mods = {
            name: [
                _saved(
                    _text(item["key"]),
                    _text(item["message"]),
                    [_read_place(place) for place in item["locations"]],
                )
                for item in items
            ]
            for name, items in data["mods"].items()
        }
    except (KeyError, TypeError, AttributeError) as exc:
        raise TigerError(f"{source} has an invalid remark") from exc
    versions = [data.get("tiger_version"), data.get("game_version")]
    tiger, game = (value if isinstance(value, str) else None for value in versions)
    return Record(mods, str(data.get("created", "unknown date")), tiger, game)


def _saved(key: str, message: str, places: Iterable[Place]) -> dict[str, object]:
    """The part of a remark that ``--suppress`` compares: no line number, no full path."""
    return {
        "key": key,
        "message": message,
        "locations": [
            {"path": place.path, "line": place.text, "tag": place.tag} for place in places
        ],
    }


def write_record(
    path: str | Path, check: TigerCheck, *, created: str, overwrite: bool = False
) -> None:
    """Save the remarks of ``check``. An existing file is only replaced with ``overwrite``."""
    target = Path(path)
    if target.exists() and not overwrite:
        raise TigerError(f"{target} already exists (use --overwrite to replace it)")
    data = {
        "format": _FORMAT,
        "kind": _KIND,
        "created": created,
        "tiger_version": check.tiger_version,
        "game_version": check.game_version,
        "mods": {
            mod.descriptor: [_saved(r.key, r.message, r.places) for r in mod.remarks]
            for mod in check.mods
        },
    }
    try:
        write_json(target, data)
    except (OSError, ValueError) as exc:
        reason = getattr(exc, "strerror", None) or exc
        raise TigerError(f"cannot write the record {target}: {reason}") from exc


# --- Showing the remarks -----------------------------------------------------------------


def _rank(remark: Remark) -> int:
    # A severity that Puppet King does not know comes first, so that it is never cut.
    return _SEVERITIES.index(remark.severity) if remark.severity in _SEVERITIES else -1


def _mod_title(mod: ModCheck) -> str:
    title = _one_line(mod.name if mod.name == mod.descriptor else f"{mod.name} ({mod.descriptor})")
    if mod.problem is not None:
        return f"{title}: not checked, {_one_line(mod.problem)}"
    new = "new " if mod.in_record else ""
    if not mod.remarks:
        return f"{title}: no {new}remark"
    total = len(mod.remarks)
    counts = Counter(remark.severity for remark in sorted(mod.remarks, key=_rank))
    detail = ", ".join(f"{_one_line(name)}: {count}" for name, count in counts.items())
    return f"{title}: {total} {new}remark{'' if total == 1 else 's'} ({detail})"


def _remark_lines(remark: Remark) -> list[str]:
    head = f"[{remark.severity}, {remark.confidence}] {remark.key}: {remark.message}"
    lines = [f"  {_one_line(head)}"]
    if remark.places:
        place = remark.places[0]
        at = f" line {place.line}" if place.line is not None else ""
        lines.append(f"      {_one_line(place.path)}{at}")
    return lines


def describe(check: TigerCheck, limit: int | None = SHOWN) -> list[str]:
    """Lines that show ``check``: the most severe remarks first, ``limit`` in all."""
    if check.problem is not None:
        return [f"Not checked by {PROGRAM}: {_one_line(check.problem)}"]
    lines = [
        f"Mod files checked by {PROGRAM} {check.tiger_version or '(unknown version)'}, "
        f"with CK3 {check.game_version or '(unknown version)'}.",
        f"These remarks come from {PROGRAM}, not from the game, and can be wrong.",
        *(_one_line(note) for note in check.notes),
    ]
    ranked = sorted(
        ((number, remark) for number, mod in enumerate(check.mods) for remark in mod.remarks),
        key=lambda item: _rank(item[1]),
    )
    shown = ranked if limit is None else ranked[:limit]
    for number, mod in enumerate(check.mods):
        lines += ["", _mod_title(mod)]
        if mod.in_record is False:
            lines.append("  This mod is not in the record: its remarks are not called new.")
        for owner, remark in shown:
            if owner == number:
                lines += _remark_lines(remark)
    left = len(ranked) - len(shown)
    if left:
        lines += ["", f"... and {left} more."]
    return lines


# --- Before a launch of the game ---------------------------------------------------------


def launch_record(
    *, skip: bool, baseline: str | Path | None, stop: bool, prefix: str = "--"
) -> Record | None:
    """Read the record of a launch. Raises :class:`TigerError` for options that cannot work.

    ``prefix`` starts the names of the options in the messages: ``--`` or ``--ck3-``.
    """
    if stop and skip:
        raise TigerError(f"{prefix}tiger-stop and {prefix}no-tiger cannot be used together")
    if stop and not baseline:
        raise TigerError(
            f"{prefix}tiger-stop needs {prefix}tiger-baseline FILE, a record saved with: "
            "python -m puppetking tiger --save-baseline FILE"
        )
    return read_record(baseline) if baseline and not skip else None


def check_before_launch(
    user_dir: Callable[[], Path],
    descriptors: Iterable[str],
    *,
    record: Record | None,
    say: Callable[[str], None],
) -> TigerCheck | None:
    """Check the mods of a launch, or return ``None`` without any mod.

    Never prevents the launch: whatever goes wrong is in ``problem``, of the check or of a
    mod. Only Ctrl+C goes through. ``say`` receives a line before a check that takes time.
    """
    mods = list(descriptors)
    if not mods:
        return None
    try:
        program = find_program()
        if program is None:
            return TigerCheck(problem=NOT_FOUND, installed=False)
        say("Checking the mod files with ck3-tiger...")
        return check_mods(program, user_dir(), mods, record=record)
    except TigerError as exc:
        return TigerCheck(problem=str(exc))
    except Exception as exc:  # noqa: BLE001 - an optional check never breaks a launch
        return TigerCheck(problem=f"{type(exc).__name__}: {exc}")


def _quoted(text: str) -> str:
    return f'"{text}"' if re.search(r"[^\w./\\:-]", text) else text


def launch_lines(
    check: TigerCheck, *, user_dir: str | Path | None, prefix: str = "--"
) -> list[str]:
    """Lines for the terminal: the check, and how to see only the new remarks next time."""
    if not check.installed:
        return [f"Mod files not checked: {check.problem} ({prefix}no-tiger hides this line)"]
    lines = describe(check)
    if check.problem is not None:
        return [f"WARNING: {lines[0]}"]
    unknown = [mod.descriptor for mod in check.mods if mod.problem is None and not mod.in_record]
    if unknown and all(mod.in_record is None for mod in check.mods):
        named = "".join(f" --mod {_quoted(name)}" for name in unknown)
        folder = f" --user-dir {_quoted(str(user_dir))}" if user_dir is not None else ""
        lines += [
            "",
            "To see only the new remarks next time, save these once, then add "
            f"{prefix}tiger-baseline tiger-record.json:",
            f"  python -m puppetking tiger{named}{folder} --save-baseline tiger-record.json",
        ]
    return [*lines, ""]


def stop_reasons(check: TigerCheck) -> list[str]:
    """Why the game must not be launched, for a user who asked to stop on new mistakes."""
    if check.problem is not None:
        return [check.problem]
    reasons = []
    for mod in check.mods:
        if mod.problem is not None:
            reasons.append(f"{mod.descriptor} was not checked: {_one_line(mod.problem)}")
        elif not mod.in_record:
            reasons.append(f"{mod.descriptor} is not in the record")
        elif mod.new_serious:
            noun = "remark" if mod.new_serious == 1 else "remarks"
            reasons.append(f"{mod.descriptor} has {mod.new_serious} new {noun} (error or fatal)")
    return reasons
