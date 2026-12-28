"""Load a list of mods in a separate CK3 user folder, made for one launch.

The game is started with ``-userdir=`` ``[T]`` on a new folder that holds a copy of
``pdx_settings.txt``, a ``dlc_load.json`` with the mods to load, and their descriptors. The
player's own user folder is only read, so the player's mod list stays as it is even if the
computer stops in the middle of a launch.

The game accepts ``-userdir=`` together with ``-nographics`` ``[T]`` (CK3 1.21.1.1).
If it ever ignored the folder, no ``debug.log`` would appear there and
``LoadCheckResult.log_written`` would be False; if it wrote its logs to the player's folder
instead, :class:`PlayerFilesChanged` is raised so that no further launch is made.
"""

from __future__ import annotations

import json
import re
import shutil
from collections.abc import Iterable
from contextlib import suppress
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from .game_queue import DEFAULT_WAIT
from .mods import _PATH_LINE_RE, ModDescriptorError, mod_dir

if TYPE_CHECKING:
    from .load_check import LoadCheckResult

USER_FOLDER_LABEL = "<CK3 user folder>"
_NAME_RE = re.compile(r'^\s*name\s*=\s*"([^"]*)"', re.MULTILINE)
_DEPENDENCIES_RE = re.compile(r"^\s*dependencies\s*=\s*\{([^}]*)\}", re.MULTILINE)
_QUOTED_RE = re.compile(r'"([^"]*)"')
_COMMENT_RE = re.compile(r'^((?:[^"#\n]|"[^"\n]*")*)#.*$', re.MULTILINE)


class PlayerFilesChanged(RuntimeError):
    """A file of the player's user folder changed during a launch that never writes to it."""


@dataclass(frozen=True)
class ModInfo:
    """What a mod descriptor of the user folder says about the mod."""

    descriptor: str
    name: str
    folder: Path
    dependencies: tuple[str, ...] = ()


@dataclass(frozen=True)
class Playset:
    """Content of ``dlc_load.json``."""

    mods: tuple[str, ...] = ()
    disabled_dlcs: tuple[str, ...] = ()


def read_playset(user_dir: Path) -> Playset:
    """Mods and disabled DLCs of the player. Raise ``ValueError`` if the file is not valid.

    A missing file gives an empty playset.
    """
    path = Path(user_dir) / "dlc_load.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return Playset()
    except (OSError, ValueError) as exc:
        raise ValueError(f"cannot read {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"cannot read {path}: unexpected content")
    lists = []
    for key in ("enabled_mods", "disabled_dlcs"):
        value = data.get(key, [])
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            raise ValueError(f"cannot read {path}: {key} is not a list of names")
        lists.append(tuple(dict.fromkeys(value)))
    return Playset(*lists)


def normalize_descriptor(descriptor: str) -> str:
    """Return ``mod/<name>.mod`` with forward slashes, or raise ``ModDescriptorError``."""
    path = PurePosixPath(descriptor.strip().replace("\\", "/"))
    if (
        len(path.parts) != 2
        or path.parts[0].lower() != "mod"
        or path.suffix.lower() != ".mod"
        or ":" in path.name
    ):
        raise ModDescriptorError(f"mod descriptor {descriptor!r} is not of the form mod/<name>.mod")
    return str(path)


def read_mod(user_dir: Path, descriptor: str) -> ModInfo:
    """Read a mod descriptor. Raise ``ModDescriptorError`` if the mod cannot be loaded."""
    descriptor = normalize_descriptor(descriptor)
    folder = mod_dir(user_dir, descriptor)
    content = (Path(user_dir) / descriptor).read_text(encoding="utf-8-sig", errors="replace")
    content = _COMMENT_RE.sub(r"\1", content)
    name = _NAME_RE.search(content)
    block = _DEPENDENCIES_RE.search(content)
    return ModInfo(
        descriptor=descriptor,
        name=(name.group(1).strip() if name else "") or descriptor,
        folder=folder.absolute(),
        dependencies=tuple(_QUOTED_RE.findall(block.group(1))) if block else (),
    )


def build_user_folder(
    player_dir: Path, target: Path, mods: Iterable[ModInfo], disabled_dlcs: Iterable[str] = ()
) -> None:
    """Fill the new folder ``target`` so that the game loads exactly ``mods``, in order.

    Mod files are not copied: each descriptor points to the folder of the installed mod.
    """
    player_dir, target = Path(player_dir), Path(target)
    mods = tuple(mods)
    (target / "mod").mkdir(parents=True)
    settings = player_dir / "pdx_settings.txt"
    if settings.is_file():
        shutil.copyfile(settings, target / settings.name)
    for mod in mods:
        # Bytes that are not UTF-8 go through unchanged.
        text = (player_dir / mod.descriptor).read_bytes().decode("utf-8", "surrogateescape")
        bom, text = text[: text.startswith("\ufeff")], text.removeprefix("\ufeff")
        line = f'path="{mod.folder.as_posix()}"'
        text = _PATH_LINE_RE.sub(lambda _match, line=line: line, text, count=1)
        (target / mod.descriptor).write_bytes((bom + text).encode("utf-8", "surrogateescape"))
    playset = {
        "enabled_mods": [mod.descriptor for mod in mods],
        "disabled_dlcs": list(disabled_dlcs),
    }
    (target / "dlc_load.json").write_text(json.dumps(playset, indent=2), encoding="utf-8")


def _playset_bytes(user_dir: Path) -> bytes | None:
    try:
        return (user_dir / "dlc_load.json").read_bytes()
    except FileNotFoundError:
        return None


def _log_stamp(user_dir: Path) -> tuple[int, int] | None:
    """Size and time of the player's ``debug.log``: they change if the game writes there."""
    try:
        st = (user_dir / "logs" / "debug.log").stat()
    except OSError:
        return None
    return st.st_size, st.st_mtime_ns


def missing_settings(player_dir: Path) -> list[str]:
    """What the separate user folder cannot take from the player's one.

    Each line says how a launch there may differ from a launch by the player.
    """
    if (Path(player_dir) / "pdx_settings.txt").is_file():
        return []
    return [
        "pdx_settings.txt was not found in your CK3 user folder: the game starts with its "
        "default settings, such as the language"
    ]


def _hide_folder(lines: Iterable[str], folder: Path) -> list[str]:
    """Replace the path of ``folder``, which changes at each launch, with a fixed label."""
    parts = [re.escape(part) for part in re.split(r"[\\/]+", str(folder)) if part]
    lead = r"[\\/]*" if str(folder).startswith(("/", "\\")) else ""
    pattern = re.compile(lead + r"[\\/]+".join(parts) + r"(?![^\\/\"'\s])", re.IGNORECASE)
    return [pattern.sub(lambda _match: USER_FOLDER_LABEL, line) for line in lines]


def _keep_logs(user: Path, run_dir: Path) -> None:
    """Keep the logs of the launch and delete the rest of its user folder."""
    for name in ("error.log", "debug.log"):
        log = user / "logs" / name
        if log.is_file():
            shutil.copyfile(log, run_dir / name)
    # Name of the folder where the game leaves crash details: not measured [?].
    if (user / "crashes").is_dir():
        shutil.move(str(user / "crashes"), str(run_dir / "crashes"))
    shutil.rmtree(user, ignore_errors=True)


def load_separately(
    run_dir: Path,
    *,
    player_dir: Path,
    mods: Iterable[ModInfo],
    disabled_dlcs: Iterable[str] = (),
    timeout: float = 300,
    wait: float = DEFAULT_WAIT,
) -> LoadCheckResult:
    """Load exactly ``mods`` with :func:`check_load`, away from the player's files.

    ``run_dir`` must not exist: it receives ``error.log`` and ``debug.log``. The path of the
    temporary user folder is replaced with a label in the returned errors.
    """
    from .game import game_turn

    run_dir, player_dir, mods = Path(run_dir).resolve(), Path(player_dir), tuple(mods)
    if run_dir.is_relative_to(player_dir.resolve()):
        raise ValueError(f"the output folder cannot be inside the CK3 user folder: {run_dir}")
    # Until the player's files are compared: another program could change them.
    with game_turn(wait=wait):
        return _load(run_dir, player_dir, mods, disabled_dlcs, timeout)


def _load(
    run_dir: Path,
    player_dir: Path,
    mods: tuple[ModInfo, ...],
    disabled_dlcs: Iterable[str],
    timeout: float,
) -> LoadCheckResult:
    from .load_check import check_load

    before, log_before = _playset_bytes(player_dir), _log_stamp(player_dir)
    run_dir.mkdir(parents=True)
    user = run_dir / "user"
    build_user_folder(player_dir, user, mods, disabled_dlcs)
    try:
        result = check_load(
            output=run_dir,
            mods=tuple(mod.descriptor for mod in mods),
            timeout=timeout,
            user_dir=user,
            temporary_user_dir=True,
        )
    except BaseException:
        # A guardian backup left there means that the game may still be running.
        if not (run_dir / "_guardian_backup").exists():
            _keep_logs(user, run_dir)
            with suppress(OSError):
                run_dir.rmdir()  # only when empty: nothing was launched
        raise
    _keep_logs(user, run_dir)
    if _log_stamp(player_dir) != log_before:
        raise PlayerFilesChanged(
            "the game wrote its logs to your own CK3 user folder, not to the separate one: it "
            f"did not take -userdir= into account. Logs of this launch: {run_dir}. No other "
            "launch is made; please report it"
        )
    if _playset_bytes(player_dir) != before:
        raise PlayerFilesChanged(
            "your dlc_load.json changed during a launch. Puppet King never writes to it in this "
            "mode: check that neither the CK3 launcher nor another tool is changing your mods, "
            "then start again"
        )
    return replace(result, errors=_hide_folder(result.errors, user))
