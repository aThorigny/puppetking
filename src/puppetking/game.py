"""Core API for launching and scripting Crusader Kings III.

Example::

    from puppetking import Game

    with Game.launch("MySave_1066_09_15", output="results") as game:
        game.run("observe")
        game.advance(30)
        t0 = game.save("checkpoint_t0")
        game.run("run puppetking_sample.txt")
        game.advance(60)
        t1 = game.save("checkpoint_t1")
    # on exit: game closed, player files restored
"""

from __future__ import annotations

import ctypes
import difflib
import json
import os
import re
import shutil
import subprocess
import time
import winreg
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager, suppress
from ctypes import wintypes
from pathlib import Path
from typing import TYPE_CHECKING, Any, NoReturn, Self

from . import (
    console_rules,
    dates,
    game_queue,
    keys,
    leftovers,
    main_menu,
    mod_refresh,
    output_files,
    restore_watch,
    timing,
)
from .console_key import check_console_scancode
from .debug_log import DebugLog, LogSilent, LogTimeout
from .guardian import AlreadyRestored, Guardian, Report, RestoreBusy, played_since, same_folder
from .leftovers import LeftoverFiles, refuse
from .measured_versions import describe_version
from .mods import ModDescriptorError
from .console_rules import can_be_typed
from .starting_save import (
    SaveRefused,
    StartingSave,
    check_starting_save,
    header_date,
    missing_save,
    read_header,
)
from .status import _append_log, process_end
from .system_tool import system_tool
from .user_folder import UserFolderError, choose_user_folder, refuse_two_folders

if TYPE_CHECKING:
    from .cleanup import CleanupPolicy
    from .series import Series

DEFAULT_STEAM_EXE = Path(
    r"C:\Program Files (x86)\Steam\steamapps\common\Crusader Kings III\binaries\ck3.exe"
)
# Prefix of a successful console reply in debug.log [T] (CK3 1.21.1.1).
_CONSOLE_SUCCESS = "console_success: "
_RESPONSE_PROBE_AFTER = 2.0
# Least wait for the line of a confirmed probe before calling debug.log silent: the first time,
# then once a silence is known. A paused game wrote it within 2 s, with every line held back
# until then [T]; a slow computer may need more [?].
_FIRST_PROBE_LINE_WAIT = 20.0
_PROBE_LINE_WAIT = 5.0
# Alternated: never a repeated command.
_DATE_PROBES = ("effect debug_log_date = yes", "effect debug_log_date=yes")

# Backspaces typed before a command. After a confirmed one, one was enough to remove the
# character of the console key (measured), and 4 were used in the 158 commands of that
# measurement. Otherwise nobody knows what is on the line, and at least 80 are typed.
_BACKSPACES_AFTER_CONFIRMED = 4
_BACKSPACES_MIN = 80
_LINE_UNKNOWN = _BACKSPACES_MIN - 1
_DATE_LINE = r"DATE: yes - (\d+\.\d+\.\d+)"
_WAIT_LINES_LIMIT = 500  # characters of the last screen lines kept in WaitTimeout
_WAIT_REPR_LIMIT = 200  # characters of the last condition value kept in WaitTimeout
# Measured [T]: 10 days end before the next console command is confirmed, when it takes 6-7 s.
# Commands are faster now, so the next one leaves the days time to pass. A single day can be
# slow too (first of the month, automatic save): never less than one second.
_SHORT_ADVANCE_DAYS = 10
_SECONDS_PER_SHORT_DAY = 0.5
_SHORT_ADVANCE_LEAST = 1.0
_TICK_DAY = re.compile(r"\s*tick_day\s+(\d{1,9})\s*$", re.IGNORECASE)
# Fail fast on stalled advances (19 Dec 2026 in-game session [T]: pending event windows
# silenced debug.log for 15 min, and tick_day with the console open left the date stuck).
_STALL_AFTER = 90.0
_MIN_PROBE_WAIT = 1.0
# Version of the installed game, relative to the install folder. The path and the key are
# those read by ck3-tiger. It is the version of the game that runs [T] (CK3 1.21.2).
_LAUNCHER_SETTINGS = Path("launcher") / "launcher-settings.json"
_VERSION_RE = re.compile(r"(?<!\d)\d+(?:\.\d+)+")
_CK3_REL_EXE = Path("steamapps") / "common" / "Crusader Kings III" / "binaries" / "ck3.exe"
_RELOAD_LOAD_GAME = "Load Game"  # pause menu entry, English UI [T] CK3 1.21.1.1
_RELOAD_SETTLE = 4.0  # seconds left for the map to render after 'In Game' [?]
_RELOAD_POLL = 0.4  # seconds between two readings of the load menu
_RELOAD_MENU_RETRY = 3.0  # [T] the first Escape after advance() was ignored once
# Each Escape may only close a window left open by the caller [?], and one can be ignored [T].
_RELOAD_MENU_PRESSES = 4
_RELOAD_LIST_ANCHOR = "Show Invalid Savegames"  # English UI [T]
_RELOAD_MAX_SCROLLS = 15
# [T] list centre ~300 px above the checkbox (1920x1080 fullscreen and 1280x720 window)
_RELOAD_LIST_OFFSET = 300
_RELOAD_SCROLL_NOTCHES = 3  # [T] 3 notches move the list down by 2 entries (1920x1080, 15 Dec 2026)
_RELOAD_CLOSE_PRESSES = 3  # [T] 2 presses were needed (load screen, then pause menu), 16 Dec 2026
_RELOAD_CLOSE_WAIT = 0.7  # seconds after each cleanup Escape [T] menus closed within 0.25 s
_NORMAL_LOG_LINE = "][D]["  # what CK3 stops writing when debug.log goes silent [T]
_ERROR_LINE = re.compile(r"\]\[E\]\[[^\]]*\]: (?!console_)")  # still written then [T]
_LOG_REPLY = re.compile(r"\]: (.*)$")
# Least seconds left to a reload before asking the game anything, when debug.log is silent. With a
# working debug.log, 'In Game' came 7.5 s after the click [T]; not measured on a slower PC [?].
_SILENT_RELOAD_WAIT = 30.0
_SILENT_RELOAD_RETRY = 3.0
_MARK_TRIES = 2  # then reload() stops marking the game while debug.log works: it costs time

# Verified against a real CK3 pdx_settings.txt [V]:
# inside "System"={ ... }:
#     "language"={
#         version=0
#         value="l_french"
#     }
OCR_LANGUAGE_MAP: dict[str, str] = {
    "l_english": "en",
    "l_french": "fr",
    "l_german": "de",
    "l_spanish": "es",
    "l_russian": "ru",
    "l_korean": "ko",
    "l_simp_chinese": "zh-Hans",
}
_PDX_LANGUAGE_RE = re.compile(r'"language"\s*=\s*\{[^{}]*?\bvalue\s*=\s*"([^"]+)"')


class PilotError(RuntimeError):
    """Raised when an automation step fails or a safety check refuses an operation."""


class GameBusy(PilotError):
    """Raised when the game was not free in time: nothing was launched or changed.

    ``queue`` tells who has the game and who waits, as ``python -m puppetking queue --json``.
    """

    def __init__(self, message: str, queue: dict[str, Any] | None = None):
        super().__init__(message)
        self.queue: dict[str, Any] = {} if queue is None else queue


class WaitTimeout(PilotError, AssertionError):
    """Raised when a wait in game days ends without its condition becoming true.

    It is both a ``PilotError`` and an ``AssertionError``, so pytest reports it as a
    failed check.
    """


class _NameNotShown(PilotError):
    """No ``Filename:`` line was read on the load menu: ``Game.reload`` may try once more."""


class HistoryEntry(tuple):
    """A confirmed console command with its timestamp, optional test step, and probe flag.

    Behaves as a 2-tuple ``(time, command)`` for backward compatibility, while
    also exposing ``.time``, ``.command``, ``.step``, ``.step_path`` (the full
    active step path, outermost first), and ``.probe`` (``True`` for probes and
    separators sent automatically by Puppet King).
    """

    step: str | None
    step_path: tuple[str, ...]
    probe: bool

    def __new__(
        cls,
        time: float,
        command: str,
        step: str | None = None,
        step_path: Iterable[str] | None = None,
        probe: bool = False,
    ) -> Self:
        entry = super().__new__(cls, (time, command))
        entry.step = step
        if step_path is None:
            entry.step_path = (step,) if step else ()
        else:
            entry.step_path = tuple(step_path)
        entry.probe = bool(probe)
        return entry

    def __reduce__(
        self,
    ) -> tuple[type[HistoryEntry], tuple[float, str, str | None, tuple[str, ...], bool]]:
        # tuple's default reduce passes one argument to __new__: keep copy and pickle working.
        return (HistoryEntry, (self[0], self[1], self.step, self.step_path, self.probe))

    @property
    def time(self) -> float:
        return self[0]

    @property
    def command(self) -> str:
        return self[1]

    def __repr__(self) -> str:
        return (
            f"HistoryEntry(time={self[0]!r}, command={self[1]!r}, "
            f"step={self.step!r}, step_path={self.step_path!r}, probe={self.probe!r})"
        )


from . import (  # noqa: E402  live_query, mouse and screen import PilotError
    extras,
    live_explain,
    live_number,
    live_query,
    live_script,
    mouse,
    screen,
    shortcuts,
)

from . import error_log_probe, load_menu  # noqa: E402  they import PilotError too


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


# FOLDERID_Documents: {FDD39AD0-238F-46AF-ADB4-6C85480369C7}
_FOLDERID_DOCUMENTS = _GUID(
    0xFDD39AD0,
    0x238F,
    0x46AF,
    (ctypes.c_ubyte * 8)(0xAD, 0xB4, 0x6C, 0x85, 0x48, 0x03, 0x69, 0xC7),
)


def _steam_path() -> Path | None:
    """Read Steam's install directory from the Windows registry, if present."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
            value, _ = winreg.QueryValueEx(key, "SteamPath")
            if value:
                return Path(str(value))
    except OSError:
        return None
    return None


def _parse_library_folders(vdf_path: Path) -> list[Path]:
    """Extract library folder paths from Steam's ``libraryfolders.vdf``."""
    try:
        text = vdf_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    paths: list[Path] = []
    for match in re.finditer(r'"path"\s+"([^"]+)"', text):
        raw = match.group(1).replace("\\\\", "\\")
        candidate = Path(raw)
        if candidate not in paths:
            paths.append(candidate)
    return paths


def find_exe() -> Path:
    """Locate ``ck3.exe`` via ``CK3_EXE``, Steam libraries, or the default Steam path."""
    env_exe = os.environ.get("CK3_EXE")
    if env_exe:
        return Path(env_exe)

    steam_dir = _steam_path()
    if steam_dir is not None:
        libraries = _parse_library_folders(steam_dir / "steamapps" / "libraryfolders.vdf")
        if steam_dir not in libraries:
            libraries.append(steam_dir)
        for lib in libraries:
            candidate = lib / _CK3_REL_EXE
            if candidate.is_file():
                return candidate

    return DEFAULT_STEAM_EXE


def installed_version(exe: Path | None = None) -> str | None:
    """Return the version of the installed game (e.g. ``"1.21.1.1"``), or ``None``.

    Reads ``rawVersion`` in ``launcher/launcher-settings.json`` of the install folder of
    ``exe`` (default: ``find_exe()``). Never raises: an unreadable file or an unexpected
    content gives ``None``.
    """
    try:
        target = Path(exe) if exe is not None else find_exe()
        settings = target.parent.parent / _LAUNCHER_SETTINGS
        data = json.loads(settings.read_text(encoding="utf-8-sig"))
        match = _VERSION_RE.search(str(data["rawVersion"]))
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return match.group(0) if match else None


def _known_documents_dir() -> Path:
    """Query Windows for the real Documents folder via ``SHGetKnownFolderPath``."""
    try:
        shell32 = ctypes.windll.shell32
        ole32 = ctypes.windll.ole32
        p_path = ctypes.c_wchar_p()
        hr = shell32.SHGetKnownFolderPath(
            ctypes.byref(_FOLDERID_DOCUMENTS), 0, None, ctypes.byref(p_path)
        )
        if hr == 0 and p_path.value:
            try:
                return Path(p_path.value)
            finally:
                ole32.CoTaskMemFree(p_path)
    except (OSError, AttributeError):
        return Path.home() / "Documents"
    return Path.home() / "Documents"


def default_user_dir() -> Path:
    """Return the CK3 user directory in Documents: the one of a game without ``-userdir=``."""
    return _known_documents_dir() / "Paradox Interactive" / "Crusader Kings III"


def find_user_dir() -> Path:
    """Locate the CK3 user directory via ``CK3_USER_DIR`` or Windows Known Folder."""
    env_dir = os.environ.get("CK3_USER_DIR")
    if env_dir:
        return Path(env_dir)
    return default_user_dir()


def launch_user_dir(
    user_dir: str | Path | None = None, options: Iterable[str] = ()
) -> tuple[Path, tuple[str, ...]]:
    """Return the user directory of a launch, and the options that make the game use it.

    Raises ``ValueError`` when ``user_dir`` and ``options`` contradict each other, or
    ``PilotError`` when the game would use another directory or when it does not exist.
    """
    try:
        return choose_user_folder(
            user_dir, options, find=find_user_dir, default=default_user_dir
        )
    except UserFolderError as exc:
        raise PilotError(str(exc)) from None


def detect_ocr_language(user_dir: Path) -> str:
    """Detect the Windows OCR language tag from ``pdx_settings.txt``, defaulting to ``'en'``."""
    settings_path = Path(user_dir) / "pdx_settings.txt"
    try:
        text = settings_path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return "en"
    match = _PDX_LANGUAGE_RE.search(text)
    if not match:
        return "en"
    return OCR_LANGUAGE_MAP.get(match.group(1), "en")


def _listed_games(program: str = "ck3.exe", name: str = "Crusader Kings III") -> str:
    """Return the lines of ``tasklist`` about ``program``, in lower case.

    Raises :class:`PilotError` when Windows cannot tell: a game that may be running is never
    taken for a closed one.
    """
    result = subprocess.run(  # noqa: S603  fixed argument list, no shell
        [system_tool("tasklist"), "/FI", f"IMAGENAME eq {program}", "/NH"],
        check=False,
        capture_output=True,
        stdin=subprocess.DEVNULL,
        text=True,
        errors="replace",
        # Asked again and again while a program waits: no window may flash over the game.
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode != 0:
        reason = " ".join((result.stderr or "").split()) or "no message"
        raise PilotError(
            f"cannot tell whether {name} is running: "
            f"tasklist failed with code {result.returncode} ({reason})"
        )
    return result.stdout.lower()


def is_game_running() -> bool:
    """Return True if a ``ck3.exe`` process is currently running.

    Raises :class:`PilotError` when Windows cannot tell.
    """
    return "ck3.exe" in _listed_games()


def _is_steam_running() -> bool | None:
    """Whether Steam is open, or ``None`` when Windows cannot tell."""
    try:
        return "steam.exe" in _listed_games("steam.exe", "Steam")
    except (OSError, PilotError):
        return None


def is_another_game_running(pid: int) -> bool:
    """Return True if a ``ck3.exe`` other than process ``pid`` is running.

    Windows can still list a game for several seconds after its end: its number tells it from
    a game that the player has just started. Raises :class:`PilotError` when Windows cannot tell.
    """
    listed = _listed_games()
    numbers = re.findall(r"^\s*ck3\.exe\s+(\d+)", listed, re.MULTILINE)
    return any(int(number) != pid for number in numbers) or listed.count("ck3.exe") > len(numbers)


def _unless_sure(ask: Callable[[], bool]) -> bool:
    """Return the answer of ``ask``, or ``True`` when Windows gives none.

    For the processes that restore the player files with nobody in front of the screen.
    """
    for _ in range(3):
        with suppress(OSError, PilotError):
            return ask()
        time.sleep(1)
    return True


def game_may_be_running() -> bool:
    """Like :func:`is_game_running`, but also ``True`` when Windows gives no answer."""
    return _unless_sure(is_game_running)


def another_game_may_be_running(pid: int) -> bool:
    """Like :func:`is_another_game_running`, but also ``True`` when Windows gives no answer."""
    return _unless_sure(lambda: is_another_game_running(pid))


def save_date(path: Path) -> str | None:
    """Extract ``meta_date`` from the plaintext header of a non-Ironman save."""
    return header_date(read_header(path))


def _missing_mods(lines: list[str], mods: tuple[str, ...]) -> list[str]:
    """Return the requested ``mods`` that debug.log does not list as enabled."""
    normalized = [line.strip().replace("\\", "/").casefold() for line in lines]
    missing: list[str] = []
    for mod in mods:
        needle = ("|" + mod.replace("\\", "/") + "|Enabled").casefold()
        if not any(line.endswith(needle) for line in normalized):
            missing.append(mod)
    return missing


def _write_mod_list(dlc_load: Path, mods: tuple[str, ...]) -> None:
    """Write ``dlc_load.json`` with ``mods``, keeping the DLCs that the player disabled."""
    disabled_dlcs: list = []
    if dlc_load.is_file():
        try:
            existing = json.loads(dlc_load.read_text(encoding="utf-8-sig"))
            if isinstance(existing, dict) and isinstance(existing.get("disabled_dlcs"), list):
                disabled_dlcs = list(existing["disabled_dlcs"])
        except (OSError, ValueError):  # also a file that is not UTF-8
            pass
    dlc_content = json.dumps(
        {"enabled_mods": list(mods), "disabled_dlcs": disabled_dlcs}, indent=2
    )
    dlc_load.write_text(dlc_content, encoding="utf-8")


def refuse_leftovers(user_dir: Path) -> None:
    """Raise ``PilotError`` if an earlier run of ``user_dir`` still has files to put back."""
    try:
        refuse(user_dir)
    except LeftoverFiles as exc:
        raise PilotError(str(exc)) from None


def being_put_back(user_dir: Path | None = None) -> str | None:
    """Return what to say while a process still puts back the files of an earlier run.

    A process that restores after a sudden stop counts for every user folder: it gives up if a
    game starts meanwhile.
    """
    me = os.getpid()
    for item in leftovers.find().leftovers:
        if item.process is None or item.record is None or item.process.pid == me:
            continue
        restores = item.process != item.record.session
        if restores or (user_dir is not None and same_folder(item.record.user_dir, user_dir)):
            return (
                "closed, but the player files of an earlier run are not back yet: process "
                f"{item.process.pid} looks after them. If this lasts, "
                "'python -m puppetking doctor' says what to do"
            )
    return None


def game_turn(
    what: str | None = None,
    *,
    wait: float = game_queue.DEFAULT_WAIT,
    user_dir: str | Path | None = None,
    options: Iterable[str] = (),
    series: Series | None = None,
    say: Callable[[str], None] | None = None,
    on_news: Callable[[game_queue.Waiting], None] = lambda news: None,
    stop: Callable[[], bool] = lambda: False,
    before_waiting: Callable[[], None] = lambda: None,
) -> game_queue.Turn:
    """Wait until no other program and no player uses the game, then keep it for this process.

    ``Game.launch`` and ``check_load`` do it themselves. Call it to keep the game between
    several launches, or to prepare something once the game is yours::

        with game_turn("my long test"):
            ...  # launches in here follow each other

    ``wait`` is in seconds, one hour by default. Raises :class:`GameBusy` after that time, or
    at once with ``0``. ``what`` is the name that the others see. See ``docs/queue.md``.
    """
    try:
        folder = launch_user_dir(user_dir, options)[0]
    except (PilotError, ValueError):
        folder = None  # the launch will say it
    seconds, at_least = (None, False) if series is None else series._turn_estimate()
    try:
        return game_queue.take(
            what or game_queue.program_name(),
            is_game_running=lambda: is_game_running(),
            is_another_running=lambda pid: is_another_game_running(pid),
            wait=wait,
            not_ready=lambda: being_put_back(folder),
            before_waiting=before_waiting,
            say=series._print if say is None and series is not None else say,
            on_news=on_news,
            stop=stop,
            expected=seconds,
            at_least=at_least,
        )
    except game_queue.GameInUse as exc:
        after = f" after {game_queue.format_duration(wait)}" if wait else ""
        raise GameBusy(
            f"{exc} It was not free{after}, so nothing was launched or changed. Try again later, "
            "or wait longer. To see the queue: python -m puppetking queue",
            exc.queue,
        ) from None


def _protect(guardian: Guardian, loaded_save: Path | None = None) -> None:
    """Back up the player files; ``PilotError`` when an earlier run is in the way."""
    try:
        guardian.protect(loaded_save)
    except (LeftoverFiles, RestoreBusy) as exc:
        raise PilotError(str(exc)) from exc


def _check_start(
    save: str, output: str | Path, user_dir: Path
) -> tuple[Guardian, Path, StartingSave]:
    """Check the save and the output folder of a launch; raise ``PilotError``."""
    output_path = Path(output).resolve()
    guardian = Guardian(user_dir, output_path / "_guardian_backup")
    save_file = guardian.find_save(save)
    if save_file is None:
        raise PilotError(
            f"the save {save!r} is not inside {guardian.saves_dir}: its backup could not be "
            "restored after a sudden stop. Copy it there first"
        )
    if not save_file.is_file():
        raise PilotError(missing_save(user_dir / "save games", save))
    try:
        starting = check_starting_save(save_file)
    except SaveRefused as exc:
        raise PilotError(str(exc)) from None
    save_games_dir = guardian.saves_dir.resolve()
    if output_path == save_games_dir or save_games_dir in output_path.parents:
        raise PilotError(f"output directory cannot be inside 'save games': {output_path}")
    return guardian, save_file, starting


def _undo_launch(guardian: Guardian, exc: BaseException) -> bool:
    """Put the mod list back after a launch stopped by ``exc``; return ``False`` if it is not.

    ``exc`` then gets a note, and the backup is kept.
    """
    started = False
    if not isinstance(exc, Exception):
        # Ctrl+C can come once Windows has started the game, just before Popen returns.
        try:
            started = is_game_running()
        except (PilotError, OSError):
            started = True
    problem = (
        "the game may have started: close it, then run "
        f'python -m puppetking restore "{guardian.backup_dir.parent}"'
        if started
        else guardian.undo_mod_list()
    )
    if problem is not None:
        exc.add_note(problem)
    return problem is None


def _clean_output(output: Path, policy: CleanupPolicy) -> None:
    """Clean ``output`` before a launch; a problem is logged and never raised."""
    from .cleanup import run_cleanup
    from .status import _append_log

    if not output.is_dir():
        return
    try:
        blocked = run_cleanup(output, policy).blocked
    except Exception as exc:  # noqa: BLE001
        blocked = f"{type(exc).__name__}: {exc}"
    if blocked is not None:
        _append_log(output, f"cleanup skipped: {blocked}")


def _shorten(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _reload_menu_visible(lines: list[str]) -> bool:
    """Return True if OCR ``lines`` show the pause menu or the load menu."""
    load_game = screen._normalize(_RELOAD_LOAD_GAME)
    for line in lines:
        if screen._normalize(line) == load_game or screen.text_matches(line, _RELOAD_LIST_ANCHOR):
            return True
    return False


class Game:
    """Running Crusader Kings III session controlled through the debug console."""

    def __init__(
        self,
        process: subprocess.Popen,
        debug_log: DebugLog,
        guardian: Guardian,
        output: Path,
        date: str | None,
        *,
        console_scancode: int = keys.SC_CONSOLE,
        error_log: DebugLog | None = None,
    ):
        self.process = process
        self.debug_log = debug_log
        self.error_log = error_log
        self.guardian = guardian
        self.output = Path(output)
        self.date = date  # in-game date tracked by the pilot
        self.save_name: str | None = None
        self.save_date: str | None = None
        self.game_version: str | None = None
        self._console_scancode = check_console_scancode(console_scancode)
        self.hwnd: int | None = None
        self._keys: keys.WindowMessages | None = None
        self.screen: screen.Screen | None = None
        self.mouse: mouse.Mouse | None = None
        # Where reload() leaves the pointer (client coordinates), instead of above the game
        self._pointer_rest: tuple[int, int] | None = None
        self._shortcuts: dict[str, str] | None = None
        self._background: bool = True
        self._previous_window: int = 0
        self._foreground_failure_logged: bool = False
        self._dlc_load_created: Path | None = None
        # Index in debug_log.lines from which debug.log is known to be silent
        self._silent_from: int | None = None
        # Where debug.log was last known to follow the console again, after lines were lost:
        # index in history, index in debug_log.lines
        self._log_restart = (0, 0)
        # Probe that debug.log did not show when it was called silent, index in debug_log.lines
        self._missed_probe: tuple[str, int] | None = None
        self._error_probe = error_log_probe.ErrorLogProbe(self)
        self._marks_failed = 0  # reloads in a row that could not mark the game
        self.report: Report | None = None
        # Restores the player files if this process is killed (see restore_watch)
        self._watcher: restore_watch.Watcher | None = None
        self._turn: game_queue.Turn | None = None  # in the queue of the programs
        self.history: list[HistoryEntry] = []
        self.current_step: str | None = None
        self.current_step_path: tuple[str, ...] = ()
        self._next_probe: int = 0
        self._live = live_query.LiveQueries(self)
        self._timings: list[timing.StepRecord] = []
        self._next_timing_id: int = 1
        self._timing_depth: int = 0
        self._step_ids: list[int] = []
        self._listeners: list[object] = []
        self._mods_hash: str | None = None
        self._mod_files: mod_refresh.ModFiles | None = None  # as they were before the launch
        self._series: Series | None = None
        self._saves_written: list[Path] = []
        self._shortcuts_sent: int = 0
        self._line_left: int = _LINE_UNKNOWN  # most characters left on the console line
        self._unconfirmed: list[str] = []  # commands typed since the last confirmed one
        self._line_checks: int = 0  # harmless commands sent to prove that the line is empty
        self._days_end: float | None = None  # when the days of the last tick_day have passed
        self._untimed_seconds: float = 0.0  # spent on report captures between actions

    # --- timings -------------------------------------------------------------
    @property
    def timings(self) -> tuple[timing.StepRecord, ...]:
        """Timing records for this session, in completion order.

        ``id`` follows start order, so a ``step`` record has a smaller ``id``
        than the actions inside it while appearing after them.
        """
        return tuple(self._timings)

    def _notify(self, method: str, *args: object) -> None:
        for listener in list(self._listeners):
            callback = getattr(listener, method, None)
            if callback is None:
                continue
            try:
                callback(*args)
            except Exception as exc:  # noqa: BLE001
                self._log(f"timing listener error in {method}: {type(exc).__name__}")

    def _begin(self, kind: str, label: str) -> tuple[int, int | None, str, float]:
        record_id = self._next_timing_id
        self._next_timing_id += 1
        parent = self._step_ids[-1] if self._step_ids else None
        clean = timing.clean_label(label, self.output)
        self._notify("on_step_start", kind, clean)
        return (record_id, parent, clean, timing._clock())

    def _end(
        self,
        token: tuple[int, int | None, str, float],
        kind: str,
        ok: bool,
        **extra: Any,
    ) -> timing.StepRecord | None:
        try:
            record_id, parent, clean, t0 = token
            seconds = timing._clock() - t0
            at = timing._now().isoformat(timespec="seconds")
            days = extra.get("days")
            seconds_per_day = extra.get("seconds_per_day")
            if (
                seconds_per_day is None
                and isinstance(days, int)
                and not isinstance(days, bool)
                and days > 0
            ):
                seconds_per_day = seconds / days
            series = self._series
            record = timing.StepRecord(
                id=record_id,
                parent=parent,
                at=at,
                kind=kind,
                label=clean,
                seconds=seconds,
                ok=ok,
                pk=timing.pk_version(),
                mods=self._mods_hash,
                series=series.name if series is not None else None,
                run=series.run if series is not None else None,
                scenario=series.current_scenario if series is not None else None,
                game=self.game_version,
                days=days,
                seconds_per_day=seconds_per_day,
                save=extra.get("save"),
                size_bytes=extra.get("size_bytes"),
                slow=True if series is not None and series._step_is_slow() else None,
            )
        except Exception as exc:  # noqa: BLE001
            with suppress(Exception):
                self._log(f"timing record error in {kind}: {type(exc).__name__}")
            return None
        self._timings.append(record)
        if series is not None:
            try:
                series._write(record, self._log)
            except Exception as exc:  # noqa: BLE001
                with suppress(Exception):
                    self._log(f"timing journal write error: {type(exc).__name__}")
        self._notify("on_step_end", record)
        return record

    @contextmanager
    def _timed(self, kind: str, label: str, **extra: Any) -> Iterator[dict[str, Any]]:
        if self._timing_depth > 0:
            yield extra
            return
        self._timing_depth = 1
        try:
            self._notify("on_action_start", kind, label)  # before the clock starts
            token = self._begin(kind, label)
        except BaseException:
            self._timing_depth = 0
            raise
        error: BaseException | None = None
        try:
            yield extra
        except BaseException as exc:
            error = exc
            raise
        finally:
            self._timing_depth = 0
            record = self._end(token, kind, error is None, **extra)
            self._notify("on_action_end", record, error, extra)

    # --- launch --------------------------------------------------------------
    @classmethod
    def launch(
        cls,
        save: str,
        *,
        output: str | Path,
        ai: bool = False,
        mods: tuple[str, ...] = (),
        options: tuple[str, ...] = (),
        load_timeout: float = 600,
        mouse_policy: str = "shared",
        background: bool = True,
        console_scancode: int = keys.SC_CONSOLE,
        ocr_language: str = "auto",
        series: Series | None = None,
        cleanup: CleanupPolicy | None = None,
        user_dir: str | Path | None = None,
        wait: float = game_queue.DEFAULT_WAIT,
    ) -> Game:
        """Launch CK3, load ``save`` (name inside ``save games`` without ``.ck3``), and wait.

        ``save`` can be in a subfolder of ``save games``, or be a full path inside it. A save
        elsewhere is refused with ``PilotError``.

        Accepts kinds ``00`` (text), ``02`` (zipped text), and ``01`` (binary
        autosave; starting date read with a date probe after loading); refuses
        kind ``03`` (Ironman) and other unsupported kinds.

        When ``series`` is given, every completed timing record for this session
        is tagged with the series metadata and appended to ``series.journal``.

        When ``cleanup`` is given, files of old runs are deleted from ``output``
        before the launch. A cleanup that fails is logged and never stops the run.

        With ``user_dir``, an existing folder, the game runs with ``-userdir=<user_dir>/``
        and Puppet King reads, backs up and restores that folder. The launch is refused when
        the game and Puppet King would use two different ones.

        It is refused too, with ``PilotError``, as long as an earlier run of the same user
        folder still has files to put back, even if its output folder was another one.

        When another program or the player uses the game, the launch waits for its turn, up to
        ``wait`` seconds, then raises :class:`GameBusy`: at once with ``0``. The turn ends when
        :meth:`close` has restored the player files.
        """
        if mouse_policy not in mouse.POLICIES:
            raise ValueError(
                f"unknown mouse policy: {mouse_policy!r} (expected: {', '.join(mouse.POLICIES)})"
            )
        check_console_scancode(console_scancode)
        options = tuple(options)
        refuse_two_folders(user_dir, options)

        def check_now() -> None:
            """Refuse before the wait what would be refused after it."""
            find_exe()
            folder, _ = launch_user_dir(user_dir, options)
            if any(item.process is None for item in leftovers.find(folder).leftovers):
                refuse_leftovers(folder)
            if not Path(save).name.lower().startswith("autosave"):  # it can be changing now
                _check_start(save, output, folder)

        turn = game_turn(
            f"{game_queue.program_name()} (save {Path(save).name})",
            wait=wait,
            user_dir=user_dir,
            options=options,
            series=series,
            before_waiting=check_now,
        )
        try:
            game = cls._launch_now(
                save,
                output=output,
                ai=ai,
                mods=mods,
                options=options,
                load_timeout=load_timeout,
                mouse_policy=mouse_policy,
                background=background,
                console_scancode=console_scancode,
                ocr_language=ocr_language,
                series=series,
                cleanup=cleanup,
                user_dir=user_dir,
            )
        except BaseException:
            turn.release()
            raise
        game._turn = turn
        return game

    @classmethod
    def _launch_now(
        cls,
        save: str,
        *,
        output: str | Path,
        ai: bool,
        mods: tuple[str, ...],
        options: tuple[str, ...],
        load_timeout: float,
        mouse_policy: str,
        background: bool,
        console_scancode: int,
        ocr_language: str,
        series: Series | None,
        cleanup: CleanupPolicy | None,
        user_dir: str | Path | None,
    ) -> Game:
        """Launch the game: its turn has come."""
        if is_game_running():
            raise PilotError(
                "CK3 is already running: refusing to start a second instance "
                "(active player session?)."
            )
        exe = find_exe()
        user_dir, options = launch_user_dir(user_dir, options)
        refuse_leftovers(user_dir)  # before the checks that the stopped run could mislead
        output_path = Path(output).resolve()
        guardian, save_file, starting = _check_start(save, output_path, user_dir)
        kind, initial_date = starting.kind, starting.date
        if cleanup is not None and cleanup.active:
            _clean_output(output_path, cleanup)
        total_bytes = sum(
            path.stat().st_size for path in guardian.files_to_copy(loaded_save=save_file)
        )
        probe_dir = output_path
        while not probe_dir.exists() and probe_dir != probe_dir.parent:
            probe_dir = probe_dir.parent
        free_bytes = shutil.disk_usage(probe_dir).free
        if free_bytes < 2 * total_bytes:
            raise PilotError(
                f"insufficient disk space on {probe_dir}: "
                f"{free_bytes} bytes free, need at least {2 * total_bytes} bytes"
            )
        resolved_ocr_language = (
            detect_ocr_language(user_dir) if ocr_language == "auto" else ocr_language
        )
        _protect(guardian, save_file)
        dlc_load = user_dir / "dlc_load.json"
        dlc_created = not dlc_load.exists()
        args = [str(exe), "-gdpr-compliant", "-debug_mode", f"-loadsave={save}"]
        if not ai:
            args.append("-disable_ai")
        args += options
        debug_log = DebugLog(user_dir / "logs" / "debug.log")
        error_log = error_log_probe.ErrorLog(user_dir / "logs" / "error.log")
        watcher = None
        try:
            watcher = cls._start_watcher(guardian, output_path)
            mod_files = None
            if mods:
                _write_mod_list(dlc_load, mods)
                with suppress(ModDescriptorError):  # only refresh_mods() needs them
                    mod_files = mod_refresh.ModFiles(user_dir, mods, skip=[output_path])
            error_log.skip_existing()
            previous_window = keys.user32.GetForegroundWindow() if background else 0
            started = time.time()
            t_launch = timing._clock()
            try:
                proc = subprocess.Popen(  # noqa: S603  argument list built by Puppet King, no shell
                    args, cwd=str(exe.parent)
                )
            except Exception as exc:
                raise PilotError(f"failed to launch CK3 ({exe}): {exc}") from exc
        except BaseException as exc:  # no Game to close
            if _undo_launch(guardian, exc) and watcher is not None:
                watcher.release()  # otherwise it still has files to restore
            raise
        if watcher is not None:
            watcher.game_started(proc.pid)
        game = cls(
            proc,
            debug_log,
            guardian,
            output_path,
            initial_date,
            console_scancode=console_scancode,
            error_log=error_log,
        )
        game._watcher = watcher
        game._mod_files = mod_files
        game.save_name = save
        game.save_date = initial_date
        game.game_version = installed_version(exe)
        game._background = background
        game._previous_window = previous_window
        game._dlc_load_created = dlc_load if (mods and dlc_created) else None
        if series is not None:
            game._series = series
            series._log = game._log
            series._game_version = game.game_version
            game._listeners.append(series)
        save_label = Path(save).name
        active_token: tuple[int, int | None, str, float] | None = None
        active_kind: str | None = None
        try:
            game_queue.game_started(proc.pid)
            game._log(f"CK3 version: {describe_version(game.game_version)}")
            game._mods_hash = timing.mods_hash(mods)
            launch_id, launch_parent, launch_label, _ = game._begin(
                "launch", f"launch {save_label}"
            )
            active_token = (launch_id, launch_parent, launch_label, t_launch)
            active_kind = "launch"
            game._wait_for_new_log(started)
            game._end(active_token, "launch", True, save=save_label)
            active_token = None
            active_kind = None
            active_token = game._begin("load", f"load {save_label}")
            active_kind = "load"
            game._wait_first_load(save, load_timeout)
            if mods:
                debug_log.read()
                missing = _missing_mods(debug_log.lines, mods)
                if missing:
                    raise PilotError(
                        f"mod(s) not loaded by the game: {', '.join(missing)} "
                        "(expected a line '<name>|<mod>|Enabled' in debug.log; "
                        "check the path in dlc_load.json, e.g. mod/<name>.mod)"
                    )
                if mod_files is not None:
                    mod_files.loaded()
            for _ in range(16):  # allow the UI to finish rendering (~8 s)
                game._monitor_loading()
                time.sleep(0.5)
            game._end(active_token, "load", True, save=save_label)
            active_token = None
            active_kind = None
            game.hwnd = keys.process_window(proc.pid)
            if not game.hwnd:
                raise PilotError("game window not found")
            game._restore_foreground_if_needed(game.hwnd)
            game._keys = keys.WindowMessages(game.hwnd)
            game.screen = screen.Screen(
                game.hwnd,
                output_dir=output_path / "captures",
                log=game._log,
                language=resolved_ocr_language,
                step=lambda: game.current_step,
                step_path=lambda: game.current_step_path,
            )
            game.mouse = mouse.Mouse(game.hwnd, mouse_policy, log=game._log)
            if kind == "01":
                try:
                    probed = game._probe_date(30)
                except Exception as exc:
                    raise PilotError(
                        f"could not read starting date of binary save {save!r} (kind 01): {exc}"
                    ) from exc
                game.date = probed
                game.save_date = probed
        except BaseException:
            if active_token is not None and active_kind is not None:
                game._end(active_token, active_kind, False, save=save_label)
            while True:
                try:
                    game.close()
                    break
                except KeyboardInterrupt:  # Ctrl+C again: a second call finishes the closing
                    continue
            raise
        return game

    @classmethod
    def _start_watcher(cls, guardian: Guardian, output: Path) -> restore_watch.Watcher | None:
        """Start the process that restores the player files if this one is killed."""
        watcher = restore_watch.start(
            restore_watch.Watch(
                user_dir=str(guardian.user_dir.resolve()),
                backup_dir=str(guardian.backup_dir.resolve()),
                output=str(output),
            )
        )
        if watcher is None:
            _append_log(
                output,
                "the process that restores the player files after a sudden stop did not start: "
                "if this run is killed, close CK3, then run: "
                f'python -m puppetking restore "{output}"',
            )
        elif watcher.in_job:
            _append_log(
                output,
                "Windows may end the process that restores the player files after a sudden stop "
                "together with this terminal",
            )
        return watcher

    def _log(self, msg: str) -> None:
        self.output.mkdir(parents=True, exist_ok=True)
        timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
        with (self.output / "pilot_log.txt").open("a", encoding="utf-8") as f:
            f.write(f"[{timestamp}] {msg}\n")

    def _record_output(self, path: Path, kind: str) -> None:
        """Record a file written by this run, so that a later cleanup recognises it."""
        try:
            output_files.record_file(self.output, path, kind)
        except Exception as exc:  # noqa: BLE001
            with suppress(Exception):
                self._log(f"{path.name} not recorded: {type(exc).__name__}: {exc}")

    @contextmanager
    def step(self, name: str) -> Iterator[None]:
        """Label commands and failure captures recorded inside the ``with`` block."""
        with self._step(name):
            yield

    @contextmanager
    def _step(self, name: str, *, timed: bool = True) -> Iterator[None]:
        """Open a step; with ``timed=False`` it labels commands but writes no timing record.

        Used by the pytest plugin for its own per-test steps, so that only the steps
        written by the test author appear in the timing journal.
        """
        if not name or not name.strip():
            raise ValueError("step name must be a non-empty string")
        previous = self.current_step
        previous_path = self.current_step_path
        self.current_step = name
        self.current_step_path = (*previous_path, name)
        self._log(f"step start: {name}")
        token = self._begin("step", name) if timed else None
        untimed = self._untimed_seconds
        if token is not None:
            self._step_ids.append(token[0])
        ok = False
        try:
            yield
            ok = True
        finally:
            if token is not None:
                self._step_ids.pop()
                started = token[3] + self._untimed_seconds - untimed
                token = (*token[:3], started)
                self._end(token, "step", ok)
            self.current_step = previous
            self.current_step_path = previous_path
            self._log(f"step end: {name}")

    def _restore_foreground_if_needed(self, game_hwnd: int | None = None) -> bool:
        if not self._background or not self._previous_window:
            return False
        target = game_hwnd if game_hwnd is not None else keys.process_window(self.process.pid)
        if not target or target == self._previous_window:
            return False
        if keys.user32.GetForegroundWindow() == target:
            if keys.restore_foreground(self._previous_window):
                self._foreground_failure_logged = False
                self._log("foreground restored")
                return True
            if not self._foreground_failure_logged:
                self._foreground_failure_logged = True
                self._log("foreground not restored (game kept focus)")
            return False
        return False

    def _monitor_loading(self) -> None:
        self._ensure_alive()
        self._restore_foreground_if_needed()

    def _wait_first_load(self, save: str, timeout: float) -> None:
        """Wait until the save given to CK3 at launch is loaded.

        Raises :class:`PilotError` as soon as the game clearly stays on its main menu.
        """
        menu = main_menu.MainMenuWatch(lambda: self.debug_log.lines)

        def fail_on_menu(seconds: float) -> NoReturn:
            errors: list[str] = []
            if self.error_log is not None:
                self.error_log.read()
                errors = self.error_log.lines
            label = Path(save).name  # a full path names the Windows account
            raise PilotError(main_menu.explain(label, seconds, errors, _is_steam_running()))

        def check() -> None:
            self._monitor_loading()
            if menu.is_stuck():
                fail_on_menu(menu.seconds() or 0)

        try:
            self.debug_log.wait_for(
                r"Setting idler 'In Game'", timeout, start=0, check_alive=check
            )
        except LogTimeout:
            if not menu.is_stuck(main_menu.SHORT_WAIT):  # still starting, or a slow computer
                raise
            fail_on_menu(menu.seconds() or 0)

    def _wait_for_new_log(self, started: float, timeout: float = 120) -> None:
        """Wait until CK3 recreates ``debug.log`` on launch."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            self._monitor_loading()
            try:
                if self.debug_log.path.stat().st_mtime >= started - 1:
                    self.debug_log.reset()
                    return
            except FileNotFoundError:
                pass
            time.sleep(0.5)
        raise PilotError("debug.log was not recreated by the game")

    def _ensure_alive(self) -> None:
        if self.process.poll() is not None:
            raise PilotError(f"game process exited (code {self.process.returncode})")

    def shortcut(self, name: str) -> None:
        """Send a named shortcut from ``game/gui/shortcuts.shortcuts``."""
        if self._shortcuts is None:
            self._shortcuts = shortcuts.read_shortcuts(shortcuts.shortcuts_file())
        if name not in self._shortcuts:
            close = difflib.get_close_matches(name, self._shortcuts.keys(), n=3)
            hint = f"; did you mean: {', '.join(close)}" if close else ""
            raise PilotError(f"unknown shortcut: {name!r}{hint}")
        self._ensure_alive()
        if self._keys is None:
            raise PilotError("game window not initialized")
        self._shortcuts_sent += 1
        try:
            self._keys.combo(self._shortcuts[name])
        except ValueError as exc:
            raise PilotError(f"shortcut {name!r}: {exc}") from exc

    # --- commands ------------------------------------------------------------
    def _backspaces(self, command: str) -> int:
        """Return how many Backspaces are sure to empty the console line before ``command``.

        A command that writes a save always gets them all: somebody at the computer may have
        typed in the console, and what is left could change the name of the save.
        """
        if self._line_left == 0 and not console_rules.types_a_save(command):
            return _BACKSPACES_AFTER_CONFIRMED
        return max(_BACKSPACES_MIN, self._line_left + 1)

    def _forget_console_line(self) -> None:
        """Note that somebody else may have typed in the console."""
        self._line_left = max(self._line_left, _LINE_UNKNOWN)

    def _prove_empty_line(self, timeout: float = 15) -> None:
        """Send a harmless command never sent before; once confirmed, the line is empty.

        Messages reach the game in order, so every command typed before was read too. A text
        already sent could be confirmed by its first copy, arriving late.
        """
        self._line_checks += 1
        self._run(f'effect debug_log = "puppetking line {self._line_checks}"', timeout, probe=True)

    def _note_days(self, commands: Iterable[str]) -> None:
        """Note when the days of the short advances in ``commands`` have passed."""
        days = sum(int(tick.group(1)) for text in commands if (tick := _TICK_DAY.match(text)))
        if days:
            wait = min(days, _SHORT_ADVANCE_DAYS) * _SECONDS_PER_SHORT_DAY
            self._days_end = time.monotonic() + max(wait, _SHORT_ADVANCE_LEAST)

    def _type_command(self, command: str) -> None:
        km = self._keys
        assert km is not None  # noqa: S101  type narrowing, set in Game.launch
        if self._days_end is not None:
            time.sleep(max(0.0, self._days_end - time.monotonic()))
            self._days_end = None
        km.key(self._console_scancode)  # open console...
        time.sleep(0.5)
        for _ in range(self._backspaces(command)):  # ...and clear what is on its line
            km.key(keys.SC_BACKSPACE)
        # Counted before typing: an interruption can leave any part of it on the line.
        self._line_left += len(command) + 2  # each press of the console key can add a character
        km.text(command)
        km.key(keys.SC_ENTER)
        time.sleep(0.3)
        km.key(self._console_scancode)  # close console

    def run(self, command: str, timeout: float = 15) -> None:
        """Type a command into the console and wait for confirmation.

        Confirmation always comes from ``console_history.txt`` (flushed
        immediately). If ``command`` matches the last non-empty line already in
        the history, CK3 does not rewrite ``console_history.txt``: Puppet King
        first sends a neutral separator (``effect debug_log_date = yes``, or
        ``effect debug_log_date=yes`` when repeating that probe) so the command
        is confirmed through ``console_history.txt`` like any other. The
        separator is also recorded in ``self.history`` with ``probe=True``.

        Refuses a command that could overwrite a player save: ``save`` without a name,
        with a path, or with the name of a save that has no backup; ``autosave`` and
        ``pause_and_save_on``; and any of them next to a ``;``. Characters that the console
        cannot take, such as a line break, a tab, or an emoji, raise ``ValueError``.

        A command that does not arrive exactly as written raises ``PilotError``, which says
        what the game received, and is never sent a second time. ``save`` is then refused
        until another command is confirmed, because the name of the save could be altered.
        """
        with self._timed("run", command):
            self._run(command, timeout, probe=False)

    def _run(self, command: str, timeout: float = 15, probe: bool = False) -> None:
        if not command.strip() or not can_be_typed(command):
            raise ValueError(
                "expected a single non-empty line command, without tabs, emoji, "
                "or invisible characters"
            )
        refusal = self.guardian.why_not_save(command, [entry.command for entry in self.history])
        if refusal is not None:
            raise PilotError(
                f"command {command!r} not sent: {refusal}; "
                'use game.save("<new name>") instead, which moves the save to the output folder '
                "(after game.advance_to(<date>) to save on a given date)"
            )
        if self._unconfirmed and console_rules.types_a_save(command):
            raise PilotError(
                f"command {command!r} not sent: the game did not confirm "
                f"{self._unconfirmed[-1]!r}, and what is left of it could change the name of "
                "the save; run another command first"
            )
        self._ensure_alive()
        target = command.strip()
        hist_path = self.guardian.user_dir / "console_history.txt"
        is_duplicate = False
        if hist_path.exists():
            lines_before = [
                line.strip()
                for line in hist_path.read_text(encoding="utf-8", errors="replace").splitlines()
                if line.strip()
            ]
            is_duplicate = bool(lines_before) and lines_before[-1] == target
        if is_duplicate:
            sep = _DATE_PROBES[0] if target != _DATE_PROBES[0] else _DATE_PROBES[1]
            try:
                self._run(sep, timeout=timeout, probe=True)
            except PilotError as exc:
                raise PilotError(
                    f"separator {sep!r} before repeated command {command!r} not confirmed: "
                    f"{command!r} was not sent ({exc})"
                ) from exc
        if target in self._unconfirmed:
            # The first copy may still arrive, late, and be taken for this one.
            try:
                self._prove_empty_line(timeout)
            except PilotError as exc:
                raise PilotError(
                    f"command {command!r} not sent again: the game does not answer ({exc})"
                ) from exc
        before_mtime = hist_path.stat().st_mtime_ns if hist_path.exists() else 0
        self._unconfirmed.append(target)
        self._type_command(command)
        deadline = time.time() + timeout
        while time.time() < deadline:
            self._ensure_alive()
            if hist_path.exists() and hist_path.stat().st_mtime_ns != before_mtime:
                lines = hist_path.read_text(encoding="utf-8", errors="replace").splitlines()
                if lines and lines[-1].strip() == target:
                    # The days of an advance confirmed too late start passing only now.
                    self._note_days(self._unconfirmed)
                    self._line_left, self._unconfirmed = 0, []
                    self.history.append(
                        HistoryEntry(
                            time.time(),
                            command,
                            self.current_step,
                            self.current_step_path,
                            probe=probe,
                        )
                    )
                    return
            time.sleep(0.2)
        received = f"nothing in console_history.txt after {timeout:g} s"
        if hist_path.exists() and hist_path.stat().st_mtime_ns != before_mtime:
            lines = hist_path.read_text(encoding="utf-8", errors="replace").split("\n")
            last = next((line.strip() for line in reversed(lines) if line.strip()), "")
            if last and last != target:
                received = f"it received {last!r} instead"
        raise PilotError(
            f"command not received by the game: {command} ({received}; it was not sent again)"
        )

    def _send_probe(self, timeout: float, avoid: str) -> str:
        """Send one date probe and return it, without waiting for its reply or DATE line.

        The probe text is never ``avoid`` and, when possible, differs from the last
        command in ``self.history`` so that ``run`` adds no separator before it.
        """
        last = self.history[-1].command.strip() if self.history else None
        choices = [p for p in _DATE_PROBES if p != avoid] or list(_DATE_PROBES)
        preferred = [p for p in choices if p != last] or choices
        text = _DATE_PROBES[self._next_probe]
        if text not in preferred:
            text = preferred[0]
        self._next_probe = 1 - _DATE_PROBES.index(text)
        self._run(text, timeout, probe=True)
        return text

    def response(self, command: str, timeout: float = 60) -> str:
        """Return the console reply to the latest ``run`` of ``command``, read from ``debug.log``.

        If ``command`` was sent N times through ``run``, wait for the N-th
        ``Running console command: <command>`` line and read the reply on the
        next line. If it was never sent through ``run``, read the reply to the
        last such line already in the log, or wait for the first one.

        While the game is paused, CK3 holds back some ``debug.log`` lines until
        another command writes to the file. If the command line or its reply has
        not appeared after 2 s (``_RESPONSE_PROBE_AFTER``) and time remains,
        Puppet King sends at most one ``effect debug_log_date = yes`` probe (or
        ``effect debug_log_date=yes`` when awaiting that probe) to flush the
        log, then waits the rest of ``timeout``. The probe is recorded in
        ``self.history`` with ``probe=True``, and its own reply is not awaited.

        A leading ``console_success: `` is removed; any other reply line (a
        warning or an error) is returned as it is. Raises ``LogTimeout`` if a
        line does not appear within ``timeout`` seconds, or ``PilotError`` if
        the probe command is not confirmed.

        Raises ``LogSilent``, a kind of ``LogTimeout``, when the game confirmed the
        command and the probe but wrote no line for the probe: ``debug.log`` is silent,
        usually until the game is launched again. Later calls then send their probe at
        once and fail within a few seconds, unless ``debug.log`` is written again.
        """
        with self._timed("response", command) as extra:
            reply = self._response(command, timeout)
            extra["reply"] = reply
            return reply

    def _response(self, command: str, timeout: float = 60) -> str:
        target = command.strip()
        sent = any(entry[1].strip() == target for entry in self.history)
        silent = sent and self._debug_log_is_silent()
        line_wait = self._probe_line_wait()
        deadline = time.monotonic() + timeout
        probe_at = time.monotonic() + (0.0 if silent else min(_RESPONSE_PROBE_AFTER, timeout))
        give_up = deadline
        probe: str | None = None
        start, confirmed, logged = 0, 0.0, False
        while True:
            now = time.monotonic()  # before reading, so that a late line is not missed
            self.debug_log.read()
            if probe is not None and not logged:
                logged = self._was_logged(probe, start)
            line = self._command_line(target, after_restart=logged or not silent)
            reply = None if line is None else self._reply_after(line, trusted=logged)
            if reply is not None:
                return reply.removeprefix(_CONSOLE_SUCCESS)
            self._ensure_alive()
            if now >= (deadline if logged else give_up):
                break
            if probe is None and now >= probe_at:
                start = len(self.debug_log.lines)
                probe = self._send_probe(min(15, deadline - now), avoid=target)
                confirmed = time.monotonic()
                if line_wait == _PROBE_LINE_WAIT:
                    give_up = min(deadline, confirmed + line_wait)
                continue
            time.sleep(0.5)

        what = (
            f"no 'Running console command: {target}' line in debug.log"
            if line is None
            else f"no reply line after 'Running console command: {target}' in debug.log"
        )
        if probe is None:
            raise LogTimeout(f"{what} within {timeout:.0f} s (no probe was sent)")
        restart = (len(self.history), len(self.debug_log.lines))
        if sent and not logged and now - confirmed >= line_wait:
            self._note_silence()
            self._missed_probe = (probe, start)
            self._log_restart = restart
            raise LogSilent(
                f"debug.log is silent: {what}, even after one 'effect debug_log_date = yes' probe, "
                "although the game confirmed both; launch the game again to read console replies"
            )
        if logged:  # what is missing was lost: count the next runs from here
            self._log_restart = restart
        raise LogTimeout(
            f"{what} within {timeout:.0f} s (even after one 'effect debug_log_date = yes' probe)"
        )

    def _probe_line_wait(self) -> float:
        """Seconds without the line of a confirmed probe that mean a silent ``debug.log``.

        Short once a silence is known, unless the probe missed then came since: ``debug.log``
        was only late.
        """
        if not self._debug_log_is_silent():
            return _FIRST_PROBE_LINE_WAIT
        if self._missed_probe is not None and self._was_logged(*self._missed_probe):
            return _FIRST_PROBE_LINE_WAIT
        return _PROBE_LINE_WAIT

    def _was_logged(self, command: str, start: int) -> bool:
        """Return whether ``debug.log`` shows ``command`` from line ``start`` on."""
        sent = re.compile(rf"Running console command: {re.escape(command)}\s*$")
        return any(sent.search(line) for line in self.debug_log.lines[start:])

    def _command_line(self, target: str, *, after_restart: bool) -> int | None:
        """Index in ``debug.log`` of the line of the latest ``run`` of ``target``, if any.

        Lines are counted, since two runs can give the same line. The lines lost during a
        silence break that count: with ``after_restart``, the runs sent since
        ``debug.log`` came back are also counted on their own.
        """
        pattern = re.compile(rf"Running console command: {re.escape(target)}\s*$")
        found = [i for i, line in enumerate(self.debug_log.lines) if pattern.search(line)]
        runs = [i for i, entry in enumerate(self.history) if entry[1].strip() == target]
        if not runs:
            return found[-1] if found else None
        if len(found) >= len(runs):
            return found[len(runs) - 1]
        first_run, first_line = self._log_restart
        recent = sum(i >= first_run for i in runs)
        found = [i for i in found if i >= first_line]
        if after_restart and 0 < recent <= len(found):
            return found[recent - 1]
        return None

    def _reply_after(self, index: int, *, trusted: bool) -> str | None:
        """Return the first text written to ``debug.log`` after line ``index``, if any.

        A silent ``debug.log`` still gets the errors of the game. An error is taken for the
        reply only if a normal line came after it, or if ``trusted``. The lines that Puppet
        King writes to ``error.log``, which the game copies there, are never a reply.
        """
        lines = self.debug_log.lines
        for i in range(index + 1, len(lines)):
            if live_script.is_marked(lines[i]) or f"{error_log_probe.MARK}|" in lines[i]:
                continue
            if match := _LOG_REPLY.search(lines[i]):
                if match.group(1).startswith("Running console command: "):
                    return None  # the next command: the reply was lost
                if trusted or not _ERROR_LINE.search(lines[i]):
                    return match.group(1)
                if any(_NORMAL_LOG_LINE in line for line in lines[i + 1 :]):
                    return match.group(1)
                return None
        return None

    def errors(self) -> list[str]:
        """Return the ``logs/error.log`` lines written since the game was launched.

        Lines caused by a live question (``is_true``, ``value``, ``values``,
        ``explain``) are left out: the question reports them itself.
        """
        return self._live.errors()

    def refresh_mods(self, timeout: float = 60) -> mod_refresh.ModRefresh:
        """Say which mod files changed since the launch or the last call, and are now used.

        The game reads some files again by itself. Waits until it wrote that it did, or for a
        measured time when it writes nothing, and returns a ``ModRefresh``: nothing is taken for
        used without that line. The mod folders are only read. Call it while the game is
        paused; the state of the game is not reset: see :meth:`reload`.

        Raises ``PilotError`` when a file has no such line after ``timeout`` seconds, when the
        files are still changing by then, or when the game was launched without ``mods``, and
        ``LogSilent`` when ``debug.log`` is silent.
        """
        if self._mod_files is None:
            raise PilotError(
                "refresh_mods needs a game started by Game.launch with mods, each one with its "
                "folder in its descriptor (path=)"
            )
        return mod_refresh.refresh(self, self._mod_files, timeout)

    # --- live questions ------------------------------------------------------
    def is_true(self, condition: str, *, scope: str | None = None, timeout: float = 60) -> bool:
        """Ask the running game whether ``condition`` is true, without writing a save.

        ``condition`` is one or more triggers as written in a mod file, such as
        ``"gold >= 100"``. ``scope`` is where to evaluate them, such as
        ``"title:k_poland.holder"``; by default, the played character.

        Raises ``LiveQueryError`` when the game gives no clear answer (unknown
        trigger, missing scope, no played character...): a doubtful answer is never
        returned as ``False``. Raises ``ValueError`` before sending anything when the
        text is not a condition.
        """
        question = live_script.Condition(condition, scope)
        with self._timed("run", f"is_true {question.label}"):
            (result,) = self._live.ask([question], timeout)
            return live_query.single(question, result)

    def value(self, value: str, *, scope: str | None = None, timeout: float = 60) -> float:
        """Read a number from the running game, without writing a save.

        ``value`` is a numeric trigger (``"gold"``) or a script value block
        (``"{ value = gold multiply = 2 }"``), read in ``scope`` (by default, the
        played character). Raises ``LiveQueryError`` when the number is missing or
        cannot be read for sure. To read several numbers, ``values`` is much faster.
        """
        question = live_number.Value(value, scope)
        with self._timed("run", f"value {question.label}"):
            (result,) = self._live.ask([question], timeout)
            return live_query.single(question, result)

    def values(
        self, wanted: Mapping[str, str | tuple[str, str]], *, timeout: float = 60
    ) -> dict[str, float]:
        """Read several numbers at once, on the same day and for the price of one.

        ``wanted`` gives each number a name of your choice: ``{"gold": "gold",
        "control": ("title:c_bethen", "county_control")}``. A pair is ``(scope,
        value)``. Raises ``LiveQueryError`` listing every number that could not be read.
        """
        questions = {}
        for name, entry in wanted.items():
            if isinstance(entry, str):
                questions[name] = live_number.Value(entry)
            elif isinstance(entry, tuple) and len(entry) == 2:
                questions[name] = live_number.Value(entry[1], entry[0])
            else:
                raise TypeError(f"{name!r}: expected a value or a (scope, value) pair")
        if not questions:
            return {}
        with self._timed("run", f"values {', '.join(map(str, questions))}"):
            results = self._live.ask(list(questions.values()), timeout)
            return live_query.named(questions, results)

    def explain(
        self, conditions: str | Iterable[str], *, scope: str | None = None, timeout: float = 60
    ) -> live_explain.Explanation:
        """Ask the running game which conditions of a trigger are true or false.

        ``conditions`` is the content of a ``trigger`` block, pasted as it is, or a
        list of conditions. ``print()`` the result to see one line per condition. A
        condition that the game cannot evaluate is shown with ``?`` and its error,
        never as false. Raises ``LiveQueryError`` when the game answers nothing.
        """
        questions = live_explain.questions(conditions, scope)
        with self._timed("run", f"explain {questions[0].label}"):
            results = self._live.ask(questions, timeout)
            return live_explain.explanation(questions, results)

    def _probe_date(self, timeout: float = 30) -> str:
        """Send one date probe and return the latest date written to ``debug.log`` after it."""
        self.debug_log.read()
        start = len(self.debug_log.lines)
        probe = _DATE_PROBES[self._next_probe]
        self._next_probe = 1 - self._next_probe
        self._run(probe, probe=True)
        try:
            self.debug_log.wait_for(
                _DATE_LINE,
                timeout=timeout,
                start=start,
                check_alive=self._ensure_alive,
            )
        except LogTimeout as exc:
            raise PilotError(
                f"no DATE line in debug.log within {timeout:.0f} s after {probe!r}"
            ) from exc
        self.debug_log.read()
        seen = [
            match.group(1)
            for line in self.debug_log.lines[start:]
            if (match := re.search(_DATE_LINE, line))
        ]
        return max(seen, key=dates.to_days)

    def _debug_log_is_silent(self) -> bool:
        """Return whether ``debug.log`` went silent and has not caught up with the game since.

        It has caught up once it shows the last command sent to ``error.log``. Any other
        line may have been held back, with a date read before a reload.
        """
        if self._silent_from is None:
            return False
        self.debug_log.read()
        sent = f"Running console command: run {self._error_probe.last_file}"
        found = [i for i, line in enumerate(self.debug_log.lines) if sent in line]
        if found and found[-1] >= self._silent_from:
            self._silent_from = None
            asked = f"run {self._error_probe.last_file}"
            for i, entry in enumerate(self.history):
                if entry[1] == asked:
                    self._log_restart = (i + 1, found[-1] + 1)
            self._log("debug.log is written again: reading the date from it")
            return False
        return True

    def _note_silence(self) -> bool:
        """Remember that ``debug.log`` is silent; return whether ``error.log`` can replace it."""
        if self.error_log is None:
            return False
        if self._silent_from is None:
            self._silent_from = len(self.debug_log.lines)
            self._missed_probe = None
            self._log_restart = (len(self.history), len(self.debug_log.lines))
            self._log("debug.log is silent: reading the date from error.log")
        return True

    def _read_date(self, timeout: float = 30, expected: str | None = None) -> str:
        """Return the date of the paused game, from ``error.log`` if ``debug.log`` is silent."""
        if not self._debug_log_is_silent():
            try:
                return self._probe_date(timeout)
            except PilotError as exc:
                if not isinstance(exc.__cause__, LogTimeout) or not self._note_silence():
                    raise
        day = dates.to_days(expected) if expected is not None else None
        return str(self._error_probe.exact(timeout, expected=day))

    def _wait_for_date(self, target: str, timeout: float, start: str | None = None) -> str:
        """Send date probes until ``target`` is reached or exceeded, and return the date read.

        The date is read from ``debug.log``, or from ``error.log`` once ``debug.log`` has
        gone silent. Fails fast after ``_STALL_AFTER`` seconds if confirmed probes get no
        answer or if the date stays unchanged; ``timeout`` still caps the total wait.
        """
        now = time.monotonic()
        deadline = now + timeout
        last_date_at = now
        last: error_log_probe.DateRange | None = None
        target_day = dates.to_days(target)
        stuck: error_log_probe.DateRange | None = None
        if start is not None:
            stuck = error_log_probe.DateRange(dates.to_days(start), dates.to_days(start))
        stuck_since = now
        unanswered = False
        while True:
            now = time.monotonic()
            silence_elapsed = now - last_date_at
            silence_remaining = _STALL_AFTER - silence_elapsed
            if silence_remaining < _MIN_PROBE_WAIT:
                detail = (
                    f"last date read: {last}, {silence_elapsed:.0f} s ago"
                    if last is not None
                    else "no date read yet"
                )
                if self._silent_from is not None:
                    detail += "; error.log gave no answer either"
                raise PilotError(
                    f"debug.log stopped receiving console lines for {silence_elapsed:.0f} s "
                    f"while waiting for {target} ({detail}); the game may be waiting on event "
                    "windows; close open player event windows in the foreground and retry"
                )
            stuck_remaining: float | None = None
            if not unanswered and stuck is not None:
                stuck_elapsed = last_date_at - stuck_since
                stuck_remaining = _STALL_AFTER - stuck_elapsed
                if stuck_remaining < _MIN_PROBE_WAIT:
                    raise PilotError(
                        f"the date stayed at {stuck} for {stuck_elapsed:.0f} s after "
                        f"tick_day was confirmed (waiting for {target}); "
                        "check that the console is closed and that no event window is open"
                    )
            remaining = deadline - now
            if remaining <= 0:
                raise PilotError(
                    f"the game did not reach {target} "
                    f"within {timeout:.0f} s (last date seen: {last})"
                )
            probe_timeout = min(30.0, remaining, silence_remaining)
            if stuck_remaining is not None:
                probe_timeout = min(probe_timeout, stuck_remaining)
            silent = self._debug_log_is_silent()
            try:
                if silent:
                    known = last or stuck
                    if known is None:
                        current = self._error_probe.exact(probe_timeout)
                    else:
                        current = self._error_probe.toward(known.low, target_day, probe_timeout)
                else:
                    day = dates.to_days(self._probe_date(probe_timeout))
                    current = error_log_probe.DateRange(day, day)
            except PilotError as exc:
                if isinstance(exc.__cause__, LogTimeout):
                    if not silent:
                        self._note_silence()
                    unanswered = True
                    continue
                raise
            if current.low >= target_day:
                return dates.from_days(current.low)
            now = time.monotonic()
            last = current
            last_date_at = now
            unanswered = False
            # Two ranges that overlap do not prove that the date moved.
            if stuck is None or current.low > stuck.high or current.high < stuck.low:
                stuck = current
                stuck_since = now
            elif current.high < stuck.high:
                stuck = error_log_probe.DateRange(current.low, current.high)

    def advance(self, days: int, timeout: float | None = None) -> None:
        """Advance ``days`` in-game days while paused via ``tick_day``.

        Advances of 10 days or fewer are not probed and return once ``tick_day``
        is confirmed. For longer advances, if ``self.date`` is ``None`` a date
        probe is sent before ``tick_day`` to read the starting date; after
        ``tick_day`` is confirmed, Puppet King polls ``debug.log`` with
        ``effect debug_log_date = yes`` until the target date is reached (or
        exceeded), waiting up to ``120 + days`` seconds by default before
        raising ``PilotError``. CK3 can stop writing to ``debug.log`` during a long
        advance with the AI on: the date is then asked through a temporary ``run``
        file and read from ``error.log``. It fails early after 90 s
        (``_STALL_AFTER``) with ``PilotError`` in two cases: if confirmed probes
        get no answer in either file (likely pending player event windows), or if
        the date read stays unchanged for 90 s (check that the console is closed).
        On failure during the wait, ``self.date`` is reset to ``None``.
        Those probes are recorded in ``self.history`` (and therefore in
        ``report.md``).
        """
        if days < 1:
            raise ValueError("days must be at least 1")
        days = int(days)
        with self._timed("advance", f"advance {days}", days=days):
            if days <= _SHORT_ADVANCE_DAYS:
                self.run(f"tick_day {days}")
                if self.date:
                    self.date = dates.add_days(self.date, days)
                return
            wait = timeout if timeout is not None else 120 + days
            start = self.date if self.date is not None else self._read_date(min(30, wait))
            target = dates.add_days(start, days)
            self.run(f"tick_day {days}")
            self._days_end = None  # the probes tell when they have passed
            try:
                self.date = self._wait_for_date(target, wait, start=start)
            except BaseException:
                self.date = None
                raise

    def advance_to(self, date: str, timeout: float | None = None) -> None:
        """Advance to the target CK3 ``date`` string (``YYYY.M.D``).

        Passes ``timeout`` through to ``advance``.
        """
        if not self.date:
            raise PilotError("in-game date unknown: use advance(days)")
        delta = dates.days_between(self.date, date)
        if delta < 0:
            raise PilotError(f"{date} is before the current in-game date {self.date}")
        with self._timed("advance", f"advance_to {date}", days=delta):
            if delta:
                self.advance(delta, timeout=timeout)

    def wait_until(
        self,
        condition: Callable[[], object],
        *,
        max_days: int,
        step_days: int = 1,
        message: str | None = None,
    ) -> int:
        """Advance step by step until ``condition()`` is truthy; return the days advanced.

        ``condition`` is called once before any advance (returning ``0`` if it is
        already true), then after each step of ``step_days`` days. The total never
        exceeds ``max_days`` (the last step is shortened). Each step of 10 days or
        fewer sends ``tick_day`` then one date probe, so the days have passed and
        ``self.date`` is the real date before ``condition`` is called; longer steps
        rely on the probes sent by ``advance()``. Raises ``WaitTimeout`` when the
        budget is used up. An exception raised by ``condition`` propagates at once.
        """
        if isinstance(max_days, bool) or int(max_days) != max_days or max_days < 1:
            raise ValueError("max_days must be an integer of at least 1")
        if isinstance(step_days, bool) or int(step_days) != step_days or step_days < 1:
            raise ValueError("step_days must be an integer of at least 1")
        max_days = int(max_days)
        step_days = int(step_days)
        description = message or getattr(condition, "__name__", None) or repr(condition)
        with self._timed("wait", f"wait_until {description}", days=0) as extra:
            start = self.date
            last = condition()
            if last:
                return 0
            days = 0
            while days < max_days:
                step = min(step_days, max_days - days)
                self.advance(step)
                if step <= _SHORT_ADVANCE_DAYS:
                    try:
                        self.date = self._read_date(expected=self.date)
                    except BaseException:
                        self.date = None
                        raise
                days += step
                extra["days"] = days
                last = condition()
                if last:
                    return days
            value = _shorten(repr(last), _WAIT_REPR_LIMIT)
            raise WaitTimeout(
                f"condition {description!r} still false after {days} days "
                f"(start date: {start or 'unknown'}, last date read: {self.date or 'unknown'}, "
                f"last value: {value})"
            )

    def expect_text(
        self,
        text: str,
        *,
        within_days: int,
        step_days: int = 1,
        zone: tuple[int, int, int, int] | None = None,
        threshold: float = 0.8,
    ) -> int:
        """Advance step by step until ``text`` is read on screen; return the days advanced.

        Built on ``wait_until`` with the matching rules of ``Screen.contains``. On
        timeout, raises ``WaitTimeout`` with the last lines read and saves the last
        capture as ``failure_<timestamp>.png`` (recorded in ``screen.captures``).
        Raises ``PilotError`` before sending anything if there is no screen or if the
        ``screen`` extra is not installed.
        """
        scr = self.screen
        if scr is None:
            raise PilotError("expect_text needs the game screen, but game.screen is None")
        missing = extras.missing_screen_modules()
        if missing:
            raise PilotError(
                f"expect_text needs the screen extra: missing {', '.join(missing)} "
                f"({extras.SCREEN_INSTALL})"
            )
        state: dict[str, Any] = {"image": None, "lines": []}

        def _text_on_screen() -> bool:
            image = scr.capture()
            lines = scr.read(zone=zone, image=image)
            state["image"], state["lines"] = image, lines
            return screen._lines_contain(lines, text, threshold)

        try:
            return self.wait_until(
                _text_on_screen,
                max_days=within_days,
                step_days=step_days,
                message=f"text {text!r} on screen",
            )
        except WaitTimeout as exc:
            failure_path = scr._save_failure(state["image"])
            image_detail = f"; screenshot: {failure_path}" if failure_path is not None else ""
            lines = _shorten(repr(state["lines"]), _WAIT_LINES_LIMIT)
            raise WaitTimeout(f"{exc}; read lines: {lines}{image_detail}") from None

    def save(self, name: str, timeout: float = 300, *, check_date: bool = True) -> Path:
        """Write save ``name``, wait for completion, verify its date, and move it to ``output``.

        A ``<name>.ck3`` already in ``output`` is replaced only if it was written by this
        method; any other file is renamed to ``<name>_kept<N>.ck3``.
        """
        if not re.fullmatch(r"[A-Za-z0-9_\-]+", name):
            raise ValueError("save name must contain only letters, digits, _ and -")
        target = self.guardian.saves_dir / f"{name}.ck3"
        if target.exists():
            raise PilotError(f"save {target.name} already exists: choose a different name")
        with self._timed("save", f"save {name}", save=name) as extra:
            if self._unconfirmed:
                self._prove_empty_line()
            self.run(f"save {name}")
            deadline, stable, last_size = time.time() + timeout, 0, -1
            while time.time() < deadline:
                self._ensure_alive()
                if target.exists():
                    size = target.stat().st_size
                    stable = stable + 1 if (size == last_size and size > 0) else 0
                    last_size = size
                    if stable >= 4:  # size unchanged for ~2 s
                        break
                time.sleep(0.5)
            else:
                raise PilotError(f"save {target.name} not written after {timeout:.0f} s")
            actual_date = save_date(target)
            if (
                check_date
                and self.date
                and actual_date
                and dates.to_days(actual_date) != dates.to_days(self.date)
            ):
                raise PilotError(f"save date {actual_date} != expected date {self.date}")
            self.date = actual_date or self.date
            self.output.mkdir(parents=True, exist_ok=True)
            dest = self.output / target.name
            for _ in range(20):  # the game may keep the handle open briefly
                try:
                    kept = self.guardian.move_run_save(target, dest)
                    if kept is not None:
                        with suppress(OSError):
                            self._log(f"{dest.name} already existed: kept as {kept.name}")
                    break
                except PermissionError:
                    time.sleep(0.5)
            else:
                raise PilotError(f"could not move {target}")
            self._saves_written.append(dest)
            extra["size_bytes"] = dest.stat().st_size
            self._record_output(dest, "save")
            return dest

    def _open_pause_menu(self, menu_timeout: float) -> tuple[int, int]:
        """Send Escape until ``Load Game`` is read, and return its position.

        Escape can be ignored, or only close a window or a search box that was open.
        At most ``_RELOAD_MENU_PRESSES`` are sent, each one only after the screen was
        read for ``_RELOAD_MENU_RETRY`` seconds without the menu, because one more
        Escape would close it. Waits with ``find``, so that a menu that opens late
        leaves no failure capture behind.
        """
        assert (  # noqa: S101  type narrowing, checked in reload()
            self._keys is not None and self.screen is not None
        )
        self._keys.key(keys.SC_ESCAPE)
        polls = int(_RELOAD_MENU_RETRY / 0.4) + 1
        for press in range(2, _RELOAD_MENU_PRESSES + 1):
            for i in range(polls):
                if i:
                    time.sleep(0.4)
                image = self.screen.capture()
                pos = self.screen.find(_RELOAD_LOAD_GAME, image=image)
                if pos is not None:
                    return pos
            # The image just searched, not a later one that could already show the menu.
            lines = _shorten(repr(self.screen.read(image=image)), 500)
            self._log(
                "reload: pause menu not open, sending Escape again "
                f"({press} of {_RELOAD_MENU_PRESSES}); read on screen: {lines}"
            )
            self._keys.key(keys.SC_ESCAPE)
        return self.screen.wait_for_position(_RELOAD_LOAD_GAME, timeout=menu_timeout)

    def _find_save_entry(self, menu_timeout: float) -> tuple[int, int]:
        assert (  # noqa: S101  type narrowing, checked in reload()
            self.screen is not None
            and self.mouse is not None
            and self.save_name is not None
        )
        anchor_x, anchor_y = self.screen.wait_for_position(
            _RELOAD_LIST_ANCHOR,
            timeout=menu_timeout,
            exact=False,
        )
        prev_texts: list[str] | None = None
        last_img = None
        for scroll_idx in range(_RELOAD_MAX_SCROLLS + 1):
            last_img = self.screen.capture()
            items = self.screen.positions(image=last_img)
            above = [
                (line, (x, y, w, h))
                for line, (x, y, w, h) in items
                if y + h // 2 < anchor_y
            ]
            pos = screen._find_in_positions(above, self.save_name, exact=True)
            if pos is not None:
                return pos
            above_texts = [screen._normalize(line) for line, _ in above]
            if prev_texts is not None and above_texts == prev_texts:
                self._log(f"reload: read on the load menu: {[line for line, _ in items]!r}")
                failure_path = self.screen._save_failure(last_img)
                image_detail = f"; screenshot: {failure_path}" if failure_path is not None else ""
                raise PilotError(
                    f"save {self.save_name!r} not found in the load list "
                    f"(list did not move after scrolling){image_detail}"
                )
            prev_texts = above_texts
            if scroll_idx == _RELOAD_MAX_SCROLLS:
                break
            with self.mouse.borrow("reload: scroll save list", max_duration=3) as loan:
                loan.scroll(
                    anchor_x,
                    anchor_y - _RELOAD_LIST_OFFSET,
                    _RELOAD_SCROLL_NOTCHES,
                )
            time.sleep(0.5)

        self._log(f"reload: read on the load menu: {[line for line, _ in items]!r}")
        failure_path = self.screen._save_failure(last_img)
        image_detail = f"; screenshot: {failure_path}" if failure_path is not None else ""
        raise PilotError(
            f"save {self.save_name!r} not found in the load list "
            f"after {_RELOAD_MAX_SCROLLS} scrolls{image_detail}"
        )

    def _check_selected_save(self, menu_timeout: float) -> tuple[int, int]:
        """Return the position of ``Load`` once the panel names the starting save.

        Reads the menu again until ``menu_timeout``, since the panel may still be
        appearing. It never gives up after a single image, even if reading that one took
        longer than ``menu_timeout`` (14 s once in a while [T]). On failure, the last image
        goes to the ``captures`` folder and everything read on it to ``pilot_log.txt``.
        Raises ``_NameNotShown`` if no image had a ``Filename:`` line, even one that is
        unclear.
        """
        assert (  # noqa: S101  type narrowing, checked in reload()
            self.screen is not None and self.save_name is not None
        )
        known = load_menu.save_names(self.guardian.saves_dir)
        label_read = False
        deadline = time.monotonic() + menu_timeout
        for i in range(max(1, int(menu_timeout / _RELOAD_POLL)) + 1):
            if i:
                time.sleep(_RELOAD_POLL)
            image = self.screen.capture()
            selection = load_menu.read_selection(self.screen, image, self.save_name, known)
            if selection.accepted and selection.load is not None:
                if len(selection.readings) > 1:
                    self._log(f"reload: save name read as {selection.names!r}")
                return selection.load
            label_read = label_read or selection.label_read
            if i and time.monotonic() >= deadline:
                break

        for zone, lines in selection.readings:
            self._log(f"reload: read on the load menu ({zone}): {lines!r}")
        failure_path = self.screen._save_failure(image)
        image_detail = f"; screenshot: {failure_path}" if failure_path is not None else ""
        if selection.accepted:
            problem = "'Load' button not found on the load menu"
        elif selection.names:
            read = " / ".join(repr(name) for name in dict.fromkeys(selection.names))
            unsure = any(load_menu.may_be(name, self.save_name) for name in selection.names)
            problem = (
                "save name not read clearly on" if unsure else "wrong save selected in"
            ) + f" the load menu: Filename {read}, expected {self.save_name!r}"
            if unsure:
                problem += load_menu.advice(self.save_name, known)
        else:
            problem = "no 'Filename:' line on the load menu"
        error = PilotError if label_read else _NameNotShown
        raise error(f"{problem}; Load not clicked{image_detail}")

    def _close_reload_menus(self) -> bool:
        """Close any pause or load menu left open by a failed ``reload()``.

        Reads the screen before each ``Escape`` (at most ``_RELOAD_CLOSE_PRESSES``
        presses) so ``Escape`` is never sent onto the map, where it would open
        the pause menu. Returns ``True`` once no menu is read, ``False``
        otherwise (never raises ``Exception``).
        """
        if self.screen is None or self._keys is None:
            return False
        try:
            for _ in range(_RELOAD_CLOSE_PRESSES):
                if not _reload_menu_visible(self.screen.read()):
                    return True
                self._keys.key(keys.SC_ESCAPE)
                self._log("reload: closing menus (Escape)")
                time.sleep(_RELOAD_CLOSE_WAIT)
            return not _reload_menu_visible(self.screen.read())
        except Exception as exc:  # noqa: BLE001 - never hide the original reload error
            self._log(f"reload: could not close menus: {exc}")
            return False

    def reload(self, timeout: float = 120, menu_timeout: float = 10) -> None:
        """Reload the starting save through the pause menu to reset the session.

        Sends ``Escape`` (up to 4 times while the pause menu does not open) and
        performs three OCR-guided clicks via bounded mouse loans (``Load Game``
        -> starting save entry -> ``Load``). If the starting save is not
        immediately visible in the load list, scrolls down with the mouse wheel
        (up to 15 scrolls) above ``Show Invalid Savegames``. Before clicking
        ``Load``, checks that the right-hand panel displays ``Filename: <save>``
        matching ``self.save_name`` (English UI only), reading that line again
        larger if needed. If it does not, the image and the text read are kept
        in the output folder. If no ``Filename:`` line at all was read before
        ``menu_timeout``, on two images or more (the panel can still be too dark),
        closes the menus and does all of this a second time, once, with the same checks.

        On success, the game returns paused at the starting save's date, the
        pointer is parked just above the client area if it started inside it
        (on the title bar in a window; Windows keeps it at the top edge of the
        screen in fullscreen), and ``self.date`` is updated from a date probe (which is recorded
        in ``self.history``). If the parked pointer ends outside the client
        area, ``WM_MOUSELEAVE`` is posted to the game window so the game closes
        any map tooltip.

        A global variable with a new name is set just before opening the menu, and
        loading the save drops it. If ``debug.log`` is silent, or goes silent during the
        reload, the reload is confirmed once that variable is gone and the date read from
        ``error.log`` is the one of the save. If ``Load`` was not clicked, the variable
        is removed.

        If an error occurs after opening the pause menu
        and before clicking ``Load``, closes any pause or load menu still read
        by OCR with up to 3 ``Escape`` presses while leaving ``self.date``
        unchanged, then re-raises the error. If an error occurs after clicking
        ``Load``, ``self.date`` is reset to ``None`` before re-raising.
        """
        if self.save_name is None or self.save_date is None:
            raise PilotError(
                "reload needs a game started by Game.launch with -loadsave: starting save unknown"
            )
        self._ensure_alive()
        if self._keys is None or self.screen is None or self.mouse is None:
            raise PilotError("game window not initialized")
        if self.mouse.policy == "keyboard_only":
            raise PilotError(
                "mouse loan refused (keyboard_only): reload clicks through the pause menu"
            )
        twins = load_menu.look_alikes(
            self.save_name, load_menu.save_names(self.guardian.saves_dir)
        )
        if twins:  # OCR reads the menu: it could load the other one
            raise PilotError(
                f"reload refused: on the load menu, save {self.save_name!r} may be confused "
                f"with {', '.join(map(repr, twins))}; rename or move one of them"
            )

        save_label = Path(self.save_name).name
        with self._timed("reload", f"reload {save_label}", save=save_label):
            self._reload(timeout, menu_timeout)

    def _reload(self, timeout: float, menu_timeout: float) -> None:
        assert (  # noqa: S101  type narrowing, checked in reload()
            self.save_name is not None and self.save_date is not None
        )
        assert (  # noqa: S101  type narrowing, checked in reload()
            self.screen is not None and self.mouse is not None
        )
        self._log(f"reload: {self.save_name}")
        load_clicked = False
        silent = self._debug_log_is_silent()
        self.debug_log.read()
        start = len(self.debug_log.lines)
        load_mark = self._set_load_mark(needed=silent)
        first_error: PilotError | None = None  # set once the second try has started

        while True:
            if load_mark is None:  # lines held back until now belong to an earlier reload
                self.debug_log.read()
                start = len(self.debug_log.lines)
            try:
                pos = self._open_pause_menu(menu_timeout)
                with self.mouse.borrow("reload: click Load Game", max_duration=3) as loan:
                    loan.click(*pos)

                pos = self._find_save_entry(menu_timeout)
                with self.mouse.borrow("reload: click save entry", max_duration=3) as loan:
                    loan.click(*pos)

                pos = self._check_selected_save(menu_timeout)
                w, _h = mouse.client_size(self.hwnd or 0)
                rest = self._pointer_rest
                parking: dict[str, Any] = (
                    {"park": (w // 2, -16)}
                    if rest is None
                    else {"park": rest, "always_park": True}
                )
                with self.mouse.borrow("reload: click Load", max_duration=3, **parking) as loan:
                    loan.click(*pos)
                    load_clicked = True
                break
            except Exception as exc:
                if load_clicked:  # the save may be loading: no Escape, and the date is unknown
                    self.date = None
                    raise
                menus_closed = self._close_reload_menus()
                if menus_closed and first_error is None and isinstance(exc, _NameNotShown):
                    first_error = exc
                    self._log("reload: second try, no 'Filename:' line was read on the load menu")
                    continue
                if load_mark is not None:
                    self._clear_load_mark(load_mark)
                message, notes = str(exc), []
                if first_error is not None:
                    message = f"both tries failed; first: {first_error}; second: {exc}"
                    notes.append(f"second try of the reload; the first one failed: {first_error}")
                if not menus_closed:
                    message += "; the pause or load menu may still be open"
                    notes.append("the pause or load menu may still be open")
                if notes and menus_closed and isinstance(exc, mouse.MouseRefused):
                    raise mouse.MouseRefused(message, exc.refusal) from exc
                if notes and isinstance(exc, PilotError):
                    raise PilotError(message) from exc
                for text in notes:
                    exc.add_note(text)
                raise

        try:
            if silent and load_mark is not None:
                self._wait_silent_load(load_mark, timeout)
            else:
                self._wait_logged_load(timeout, start, load_mark)

            remaining = _RELOAD_SETTLE
            while remaining > 0:
                step = min(0.5, remaining)
                self._monitor_loading()
                time.sleep(step)
                remaining -= step

            seen = self._read_date(30, expected=self.save_date)
            if dates.to_days(seen) != dates.to_days(self.save_date):
                raise PilotError(f"reload: in-game date {seen} != save date {self.save_date}")
            self.date = seen
        except BaseException:
            self.date = None
            raise
        self._log("reload: done")

    def _set_load_mark(self, needed: bool) -> str | None:
        """Mark the running game, to tell later a finished load from a missed click.

        ``debug.log`` can go silent after this point, so the mark is set for every reload.
        It is only ``needed`` if ``debug.log`` is silent already: without it, the reload is
        then checked in ``debug.log`` alone.
        """
        if needed:
            return self._error_probe.set_mark(30)
        if self.error_log is None or self._marks_failed >= _MARK_TRIES:
            return None
        try:
            mark = self._error_probe.set_mark(15)
        except (PilotError, OSError) as exc:
            self._marks_failed += 1
            self._log(f"reload: no check through error.log if debug.log goes silent: {exc}")
            return None
        self._marks_failed = 0
        return mark

    def _quiet_time(self, timeout: float) -> float:
        """Seconds to leave to a load before typing anything, without news from ``debug.log``.

        Keys sent to a game that is loading could be lost, or leave the console open. That
        is ``_SILENT_RELOAD_WAIT``, or the time the save took to load at launch on this
        computer if it was longer, and half of ``timeout`` at most.
        """
        loads = [record.seconds for record in self._timings if record.kind == "load"]
        return min(max([_SILENT_RELOAD_WAIT, *loads]), timeout / 2)

    def _load_line(self, name: str, start: int, sent: str | None = None) -> int | None:
        """Index of the line after ``Setting idler '<name>'`` in ``debug.log``, if it came.

        With ``sent``, only a line after that command counts: the ones before may have been
        held back since an earlier reload.
        """
        lines = self.debug_log.lines
        if sent is not None:
            start = next((i for i in range(start, len(lines)) if sent in lines[i]), len(lines))
        wanted = f"Setting idler '{name}'"
        return next((i + 1 for i in range(start, len(lines)) if wanted in lines[i]), None)

    def _wait_load_line(
        self, name: str, timeout: float, start: int, sent: str | None = None
    ) -> int | None:
        """Wait for a line as in ``_load_line``; return None after ``timeout``."""
        deadline = time.monotonic() + timeout
        while True:
            self.debug_log.read()
            found = self._load_line(name, start, sent)
            if found is not None:
                return found
            self._monitor_loading()
            if time.monotonic() > deadline:
                return None
            time.sleep(0.5)

    def _wait_logged_load(self, timeout: float, start: int, mark: str | None = None) -> None:
        """Wait for the two lines that ``debug.log`` gets when a save is loaded.

        ``debug.log`` may have gone silent since the last command: if a line does not come,
        the game is asked whether it still holds ``mark``. The first line comes a few seconds
        after the click, so its absence is noticed early. Once it was seen, the game is
        loading, and nothing is typed before the end of ``timeout``.
        """
        sent, quiet = None, timeout
        if mark is not None:
            sent = f"Running console command: run {self._error_probe.last_file}"
            quiet = min(max(_SILENT_RELOAD_WAIT, self._quiet_time(timeout)), timeout)
        loading = self._wait_load_line("Load Save", quiet, start, sent)
        if loading is None and mark is not None:
            left = max(timeout - quiet, _SILENT_RELOAD_WAIT)
            loading = self._ask_load(mark, left, "Load Save", start, sent)
            if loading is None:
                return
        if loading is None:
            hint = ""
            written = any(_NORMAL_LOG_LINE in line for line in self.debug_log.lines[start:])
            if not written and self._note_silence():
                hint = (
                    "; debug.log got no normal line, so it may have gone silent although the "
                    "save was loaded: the next reload() will check through error.log"
                )
            raise PilotError(
                "reload: no \"Setting idler 'Load Save'\" line in debug.log "
                f"after {timeout:.0f} s{hint}"
            )
        if self._wait_load_line("In Game", timeout, loading) is not None:
            return
        if mark is None:
            raise PilotError(
                "reload: no \"Setting idler 'In Game'\" line in debug.log "
                f"after {timeout:.0f} s"
            )
        self._ask_load(mark, _SILENT_RELOAD_WAIT, "In Game", loading)

    def _ask_load(
        self, mark: str, timeout: float, name: str, start: int, sent: str | None = None
    ) -> int | None:
        """Ask the game whether it still holds ``mark``, while line ``name`` does not come.

        Returns None once the load is confirmed that way, or the index given by
        ``_load_line`` if the line comes after all. The mark proves a load only while
        ``debug.log`` is silent: if it shows the question but not the line, the game is
        still loading.
        """
        deadline = time.monotonic() + timeout
        problem, held = "no answer", False
        while time.monotonic() < deadline:
            self._monitor_loading()
            self._note_silence()  # until debug.log shows the question below
            gone = False
            try:
                held = self._error_probe.has_mark(mark, 15)
                gone = not held
                problem = "the game still holds what was set before the click on Load"
            except (PilotError, OSError) as exc:  # still loading
                problem = str(exc)
            silent = self._debug_log_is_silent()
            self.debug_log.read()
            found = self._load_line(name, start, sent)
            if found is not None:
                self._silent_from = None
                self._log_restart = (len(self.history), len(self.debug_log.lines))
                return found
            if gone and silent:
                self._log("reload: loaded, checked through error.log")
                return None
            if gone:
                problem = "debug.log is written, but does not show it"
            time.sleep(_SILENT_RELOAD_RETRY)
        if held:
            self._clear_load_mark(mark)
        raise PilotError(
            f"reload: no \"Setting idler '{name}'\" line in debug.log, and the load is not "
            f"confirmed through error.log ({problem})"
        )

    def _wait_silent_load(self, mark: str, timeout: float) -> None:
        """Wait until the running game no longer holds ``mark``, set just before the click.

        ``debug.log`` is not trusted here, even if it shows a load: the lines may have been
        held back since an earlier one. Nothing is typed during ``_quiet_time``.
        """
        deadline = time.monotonic() + timeout
        quiet_until = time.monotonic() + self._quiet_time(timeout)
        problem, held = "no answer", False
        while time.monotonic() < deadline:
            self._monitor_loading()
            if time.monotonic() >= quiet_until:
                try:
                    held = self._error_probe.has_mark(mark, 15)
                    if not held:
                        self._log("reload: loaded, checked through error.log")
                        return
                    problem = "the game still holds what was set before the click on Load"
                except PilotError as exc:  # still loading
                    problem = str(exc)
                time.sleep(_SILENT_RELOAD_RETRY)
            else:
                time.sleep(0.5)
        if held:
            self._clear_load_mark(mark)
        raise PilotError(
            f"reload: debug.log is silent and the load is not confirmed after {timeout:.0f} s "
            f"({problem})"
        )

    def _clear_load_mark(self, mark: str) -> None:
        """Remove ``mark`` from a game that was not reloaded (never raises ``Exception``)."""
        try:
            self._error_probe.clear_mark(mark, 15)
        except Exception as exc:  # noqa: BLE001 - never hide the original reload error
            self._log(f"reload: global variable {mark} may still be in the game: {exc}")

    # --- shutdown ------------------------------------------------------------
    def close(self) -> Report:
        """Terminate CK3 and restore all player files through the guardian.

        When it raises, nothing was restored, and you can call it again: it then takes the
        files it finds for yours, since you may have played in the meantime.
        """
        if self.report is None:
            try:
                with self._timed("close", "close"):
                    self._close()  # raises when nothing was restored: then the watch goes on
            except BaseException:
                self.guardian.keep_replaced = True  # see Guardian.resume
                raise
        if self._watcher is not None:
            self._watcher.release()
        if self._turn is not None:
            self._turn.release()
        return self.report

    def _close(self) -> Report:
        if self.mouse is not None:
            with suppress(Exception):
                self.mouse.close()
        if self.screen is not None:
            with suppress(Exception):
                self.screen.close()
            for capture in getattr(self.screen, "captures", ()):
                self._record_output(Path(capture.path), "capture")
        if self.process.poll() is not None:
            self._note_played_since(process_end(self.process))
        else:
            # Force-terminate: closing the window opens a confirmation modal that
            # posted messages cannot click.
            subprocess.run(  # noqa: S603  fixed argument list, no shell
                [system_tool("taskkill"), "/PID", str(self.process.pid), "/F"],
                check=False,
                capture_output=True,
            )
            try:
                self.process.wait(60)
            except subprocess.TimeoutExpired as exc:
                raise PilotError(
                    "game did not exit: restore skipped, "
                    f"backups kept in {self.guardian.backup_dir}"
                ) from exc
        time.sleep(2)
        with suppress(Exception):
            self._live.close()
        try:
            with self.guardian.locked():
                return self._restore()
        except AlreadyRestored as exc:
            with suppress(OSError):
                self._log(f"nothing changed by close: {exc}")
            self.report = Report(already_restored=True)
            return self.report
        except RestoreBusy as exc:
            raise PilotError(
                f"player files not restored: {exc}, or follow the recovery guide in "
                "docs/safety.md"
            ) from exc

    def _note_played_since(self, ended: float | None) -> None:
        """Keep the current files if one changed long after the game of the run ended.

        The player may have played in the meantime: see ``Guardian.resume``.
        """
        if ended is None or not played_since(self.guardian.user_dir, ended):
            return
        self.guardian.keep_replaced = True
        with suppress(OSError):
            self._log(
                "a save or a settings file changed after the game had closed: you may have played "
                "since, so each file replaced now is kept in the output folder"
            )

    def _restore(self) -> Report:
        """Restore the player files; the caller holds the lock of the backup."""
        try:
            running = is_game_running()
        except PilotError as exc:
            raise PilotError(
                f"{exc}; player files not restored: close CK3, then follow the recovery guide in "
                f"docs/safety.md (backups in {self.guardian.backup_dir})."
            ) from exc
        if running:
            raise PilotError(
                "another CK3 instance is running, player files not restored: "
                "close CK3, then follow the recovery guide in docs/safety.md "
                f"(backups in {self.guardian.backup_dir})."
            )
        self.report = self.guardian.restore(
            self.output, commands=[entry.command for entry in self.history]
        )
        for path in self.report.kept:
            with suppress(OSError):
                self._log(f"not overwritten, kept as {path}")
        if (
            self._dlc_load_created is not None
            and self._dlc_load_created.exists()
            and not self.guardian.keep_replaced  # it may now hold the player's own mod list
        ):
            try:
                self._dlc_load_created.unlink(missing_ok=True)
            except OSError as exc:
                self.report.anomalies.append(
                    f"could not remove created {self._dlc_load_created.name}: {exc}"
                )
        if self.report.anomalies:
            with suppress(OSError):
                self._log(
                    f"restored with anomalies: the backup is kept in {self.guardian.backup_dir}"
                )
        elif not self.guardian.discard():
            with suppress(OSError):
                self._log(f"files restored, but the backup stays in {self.guardian.backup_dir}")
        return self.report

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc) -> None:
        self.close()
