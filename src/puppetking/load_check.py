"""Headless load check for Crusader Kings III via ``-nographics -shutdown_after_history``.

Launches CK3 without a window, waits for it to build history and exit on its own,
then reports whether history completed, which requested mods failed to load, and
which ``logs/error.log`` lines were written by this launch.

Measured facts `[T]` (CK3 1.21.1.1, Windows 11):
- The game exits on its own with code 0 in ~36 s.
- Before exiting, ``debug.log`` contains ``Completed running through post-history.``
  followed by ``Quit: Quit from inside game``.
- A loaded mod produces a ``<name>|mod/<x>.mod|Enabled`` line in ``debug.log``.
- ``error.log`` is recreated on every launch.
"""

from __future__ import annotations

import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from . import game_queue
from .debug_log import DebugLog
from .game import (
    PilotError,
    _missing_mods,
    _protect,
    _undo_launch,
    _write_mod_list,
    find_exe,
    game_turn,
    is_game_running,
    launch_user_dir,
    refuse_leftovers,
)
from .guardian import AlreadyRestored, Guardian, Report, RestoreBusy
from .status import _append_log
from .system_tool import system_tool
from .user_folder import refuse_two_folders

_HISTORY_DONE_MARKER = "Completed running through post-history."


class LoadTimeout(PilotError):
    """Raised when the game did not exit in time, once it is closed and files are restored."""


@dataclass(frozen=True)
class LoadCheckResult:
    """Result returned by :func:`check_load`."""

    exit_code: int
    duration: float
    history_done: bool
    missing_mods: list[str]
    errors: list[str]
    report: Report
    log_written: bool = True

    @property
    def ok(self) -> bool:
        """Return True if the game exited with code 0, finished history, and loaded all mods."""
        return self.exit_code == 0 and self.history_done and not self.missing_mods


def _written_since(path: Path, started: float) -> bool:
    """Return True if ``path`` was modified at or after ``started`` (a stale log is ignored)."""
    try:
        return path.stat().st_mtime >= started - 1
    except OSError:
        return False


def _wait_exit(proc: subprocess.Popen, timeout: float) -> int:
    """Wait for ``proc`` to exit by polling, so that Ctrl+C is handled on Windows.

    ``Popen.wait(timeout)`` blocks in a single Windows wait call that Ctrl+C does
    not interrupt; polling every 0.5 s keeps the wait interruptible.
    """
    deadline = time.monotonic() + timeout
    while True:
        code = proc.poll()
        if code is not None:
            return code
        if time.monotonic() >= deadline:
            raise subprocess.TimeoutExpired(proc.args, timeout)
        time.sleep(0.5)


def _terminate(proc: subprocess.Popen, guardian: Guardian) -> None:
    """Force-terminate CK3 and wait up to 60 s for it to exit."""
    subprocess.run(  # noqa: S603  fixed argument list, no shell
        [system_tool("taskkill"), "/PID", str(proc.pid), "/F"],
        check=False,
        capture_output=True,
    )
    try:
        proc.wait(60)
    except subprocess.TimeoutExpired:
        raise PilotError(
            f"game did not exit: restore skipped, backups kept in {guardian.backup_dir}"
        ) from None


def _restore(guardian: Guardian, output: Path, dlc_created: Path | None) -> Report:
    """Restore the player files, unless another process already did.

    ``dlc_created`` is the ``dlc_load.json`` written for this launch when there was none.
    """
    try:
        with guardian.locked():
            try:
                running = is_game_running()
            except PilotError as exc:
                raise PilotError(
                    f"{exc}; player files not restored: close CK3, then follow the recovery "
                    f"guide in docs/safety.md (backups in {guardian.backup_dir})."
                ) from exc
            if running:
                raise PilotError(
                    "another CK3 instance is running, player files not restored: "
                    "close CK3, then follow the recovery guide in docs/safety.md "
                    f"(backups in {guardian.backup_dir})."
                )
            report = guardian.restore(output)
            if dlc_created is not None and dlc_created.exists():
                try:
                    dlc_created.unlink(missing_ok=True)
                except OSError as exc:
                    report.anomalies.append(f"could not remove created {dlc_created.name}: {exc}")
            if report.anomalies:
                _append_log(
                    output, f"restored with anomalies: the backup is kept in {guardian.backup_dir}"
                )
            else:
                guardian.discard()
            return report
    except AlreadyRestored:
        return Report(already_restored=True)
    except RestoreBusy as exc:
        raise PilotError(
            f"player files not restored: {exc}, or follow the recovery guide in docs/safety.md"
        ) from exc


def check_load(
    *,
    output: str | Path,
    mods: tuple[str, ...] = (),
    options: tuple[str, ...] = (),
    timeout: float = 300,
    user_dir: str | Path | None = None,
    temporary_user_dir: bool = False,
    wait: float = game_queue.DEFAULT_WAIT,
) -> LoadCheckResult:
    """Launch CK3 without a window, wait for it to finish history and exit, and report results.

    With ``user_dir``, the game runs with ``-userdir=<user_dir>/`` and that folder is used
    instead of the player's one. The launch is refused when the game and Puppet King would use
    two different folders, or while an earlier run of that folder still has files to put back.

    ``temporary_user_dir`` tells that ``user_dir`` was made for this launch only and holds no
    file of the player: if it is stopped abruptly, it does not prevent the next launches.

    When another program or the player uses the game, it waits for its turn, up to ``wait``
    seconds, then raises :class:`~puppetking.GameBusy`: at once with ``0``.
    """
    options_tuple = tuple(options)
    for opt in options_tuple:
        if opt.lower().startswith("-loadsave"):
            raise ValueError(f"check_load never loads a save; refusing option {opt!r}")
    refuse_two_folders(user_dir, options_tuple)
    with game_turn(wait=wait, user_dir=user_dir, options=options_tuple):
        return _check_now(
            output, tuple(mods), options_tuple, timeout, user_dir, temporary_user_dir
        )


def _check_now(
    output: str | Path,
    mods: tuple[str, ...],
    options_tuple: tuple[str, ...],
    timeout: float,
    user_dir: str | Path | None,
    temporary_user_dir: bool,
) -> LoadCheckResult:
    """Launch the game: its turn has come."""
    if is_game_running():
        raise PilotError(
            "CK3 is already running: refusing to start a second instance "
            "(active player session?)."
        )
    exe = find_exe()
    user_dir, options_tuple = launch_user_dir(user_dir, options_tuple)
    if not temporary_user_dir:
        refuse_leftovers(user_dir)
    output_path = Path(output).resolve()
    save_games_dir = (user_dir / "save games").resolve()
    if output_path == save_games_dir or save_games_dir in output_path.parents:
        raise PilotError(f"output directory cannot be inside 'save games': {output_path}")
    guardian = Guardian(
        user_dir, output_path / "_guardian_backup", temporary_user_dir=temporary_user_dir
    )
    total_bytes = sum(path.stat().st_size for path in guardian.files_to_copy())
    probe_dir = output_path
    while not probe_dir.exists() and probe_dir != probe_dir.parent:
        probe_dir = probe_dir.parent
    free_bytes = shutil.disk_usage(probe_dir).free
    if free_bytes < 2 * total_bytes:
        raise PilotError(
            f"insufficient disk space on {probe_dir}: "
            f"{free_bytes} bytes free, need at least {2 * total_bytes} bytes"
        )
    _protect(guardian)
    dlc_load = user_dir / "dlc_load.json"
    dlc_created = not dlc_load.exists()
    dlc_modified = False
    mods_tuple = mods
    debug_log = DebugLog(user_dir / "logs" / "debug.log")
    error_log = DebugLog(user_dir / "logs" / "error.log")
    args = [
        str(exe),
        "-gdpr-compliant",
        "-debug_mode",
        "-nographics",
        "-shutdown_after_history",
        *options_tuple,
    ]
    try:
        if mods_tuple:
            dlc_modified = True
            _write_mod_list(dlc_load, mods_tuple)
        error_log.skip_existing()
        started = time.monotonic()
        started_wall = time.time()
        try:
            proc = subprocess.Popen(  # noqa: S603  argument list built by Puppet King, no shell
                args, cwd=str(exe.parent)
            )
        except Exception as exc:
            raise PilotError(f"failed to launch CK3 ({exe}): {exc}") from exc
    except BaseException as exc:
        _undo_launch(guardian, exc)
        raise

    timed_out = False
    skip_restore = False
    exit_code: int | None = None
    duration = 0.0
    history_done = False
    log_written = False
    missing_mods: list[str] = []
    errors: list[str] = []
    report: Report | None = None
    try:
        game_queue.game_started(proc.pid)
        try:
            exit_code = _wait_exit(proc, timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            try:
                _terminate(proc, guardian)
            except PilotError:
                skip_restore = True
                raise
        duration = time.monotonic() - started
        log_written = _written_since(debug_log.path, started_wall)
        if not timed_out and log_written:
            debug_log.read()
            history_done = any(_HISTORY_DONE_MARKER in line for line in debug_log.lines)
        missing_mods = _missing_mods(debug_log.lines, mods_tuple)
        if not timed_out:
            error_log.read()
            errors = list(error_log.lines)
    finally:
        if not skip_restore:
            if proc.poll() is None:
                _terminate(proc, guardian)
            time.sleep(2)
            report = _restore(
                guardian, output_path, dlc_load if dlc_modified and dlc_created else None
            )

    assert report is not None  # noqa: S101  type narrowing, set in finally block
    if timed_out:
        if report.anomalies:
            details = "; ".join(report.anomalies)
            raise PilotError(
                f"the game did not exit after {timeout:.0f} s: terminated; "
                f"restore anomalies: {details}; backups kept in {guardian.backup_dir}"
            )
        raise LoadTimeout(
            f"the game did not exit after {timeout:.0f} s: terminated, player files restored"
        )
    assert exit_code is not None  # noqa: S101  type narrowing, set when not timed_out
    return LoadCheckResult(
        exit_code=exit_code,
        duration=duration,
        history_done=history_done,
        missing_mods=missing_mods,
        errors=errors,
        report=report,
        log_written=log_written,
    )
