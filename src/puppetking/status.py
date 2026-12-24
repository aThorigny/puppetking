"""Progress file (``status.json``) of a running series.

While a :class:`~puppetking.Series` with an output folder runs, it rewrites
``status.json`` at the start and end of every step, scenario and series. Any
program can read the file at any time with :func:`read_status` or
``python -m puppetking status <folder>``; no server or network port is used.

Each write goes to a uniquely named temporary file in the same folder, which
is then renamed over ``status.json`` with :func:`os.replace`, so a reader
never sees half a file.
"""

from __future__ import annotations

import ctypes
import json
import math
import os
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Mapping
from contextlib import suppress
from pathlib import Path
from typing import Any

from .estimate import format_duration

STATUS_FILE = "status.json"
STATUS_SCHEMA = 1
STATES: tuple[str, ...] = ("running", "stalled", "finished", "failed", "interrupted")
LIVE_STATES: tuple[str, ...] = ("running", "stalled")

REPLACE_RETRIES = 5
REPLACE_DELAY = 0.2

_sleep = time.sleep

_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_STILL_ACTIVE = 259


def _unix_time(value: Any) -> float:
    """Convert a ``FILETIME``, which counts 100 ns intervals since 1601-01-01."""
    ticks = (value.dwHighDateTime << 32) | value.dwLowDateTime
    return round(ticks / 10_000_000 - 11_644_473_600, 3)


def _windows_process_start(pid: int) -> float | None:
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    # Without argtypes, ctypes passes a handle as a 32-bit int on 64-bit Windows.
    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return None
    try:
        code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return None
        if code.value != _STILL_ACTIVE:
            return None
        creation = wintypes.FILETIME()
        exit_time = wintypes.FILETIME()
        kernel_time = wintypes.FILETIME()
        user_time = wintypes.FILETIME()
        if not kernel32.GetProcessTimes(
            handle,
            ctypes.byref(creation),
            ctypes.byref(exit_time),
            ctypes.byref(kernel_time),
            ctypes.byref(user_time),
        ):
            return None
        return _unix_time(creation)
    finally:
        kernel32.CloseHandle(handle)


def process_end(process: subprocess.Popen) -> float | None:
    """Return when ``process``, which has exited, ended; ``None`` when that is not known.

    Only Windows says it, for as long as ``process`` holds its handle.
    """
    if os.name != "nt" or process.poll() is None:
        return None
    from ctypes import wintypes

    with suppress(OSError, AttributeError, TypeError, ValueError):
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [
            ctypes.POINTER(wintypes.FILETIME)
        ] * 4
        times = [wintypes.FILETIME() for _ in range(4)]
        handle = int(process._handle)  # type: ignore[attr-defined]
        if kernel32.GetProcessTimes(handle, *(ctypes.byref(value) for value in times)):
            return _unix_time(times[1])
    return None


def _proc_process_start(pid: int) -> float | None:
    try:
        raw = Path(f"/proc/{pid}/stat").read_text(encoding="ascii", errors="replace")
    except OSError:
        return None
    fields = raw.rsplit(")", 1)[-1].split()
    if len(fields) < 20 or fields[0] == "Z":
        return None
    return float(fields[19])


def _process_start(pid: int) -> float | None:
    """Start time of process ``pid``, or ``None`` when it is not alive.

    The value is only meant to be compared with itself: Windows reuses
    process ids, so a live process with a different start time is another
    program.
    """
    try:
        if os.name == "nt":
            return _windows_process_start(pid)
        return _proc_process_start(pid)
    except (OSError, AttributeError, ValueError):
        return None


def current_process_start() -> float | None:
    """Start time of the current Python process (see :func:`_process_start`)."""
    return _process_start(os.getpid())


def _append_log(folder: Path, message: str) -> None:
    with suppress(Exception):
        folder.mkdir(parents=True, exist_ok=True)
        timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
        with (folder / "pilot_log.txt").open("a", encoding="utf-8") as f:
            f.write(f"[{timestamp}] {message}\n")


def write_status(
    folder: str | Path,
    data: Mapping[str, Any],
    log: Callable[[str], None] | None = None,
) -> bool:
    """Atomically write ``data`` as ``status.json`` in ``folder``.

    When the rename fails (on Windows, a reader may hold the file open), it
    is retried a few times over about 1 s; then this update is skipped with
    one line in ``pilot_log.txt``. Never raises. Returns ``True`` when the
    file was written.
    """
    target_dir = Path(folder)
    tmp_name: str | None = None
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
        fd, tmp_name = tempfile.mkstemp(prefix="status.", suffix=".tmp", dir=target_dir)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(payload)
        last_error: OSError | None = None
        for attempt in range(REPLACE_RETRIES):
            try:
                os.replace(tmp_name, target_dir / STATUS_FILE)
            except OSError as exc:
                last_error = exc
                if attempt < REPLACE_RETRIES - 1:
                    _sleep(REPLACE_DELAY)
                continue
            tmp_name = None
            return True
        raise last_error if last_error is not None else OSError("rename failed")
    except Exception as exc:  # noqa: BLE001
        message = f"status.json update skipped: {type(exc).__name__}"
        if log is not None:
            try:
                log(message)
            except Exception:  # noqa: BLE001
                _append_log(target_dir, message)
        else:
            _append_log(target_dir, message)
        return False
    finally:
        if tmp_name is not None:
            with suppress(OSError):
                os.remove(tmp_name)


def read_status(folder: str | Path) -> dict[str, Any] | None:
    """Return the content of ``status.json`` in ``folder`` plus a ``stale`` flag.

    ``stale`` is true when the file says the series is still running (or
    stalled) but the process that wrote it is no longer alive, or the
    process id now belongs to another program. Returns ``None`` when there
    is no readable ``status.json``.
    """
    path = Path(folder) / STATUS_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(data, dict):
        return None
    stale = False
    if data.get("state") in LIVE_STATES:
        pid = data.get("pid")
        started = data.get("pid_started")
        if isinstance(pid, int) and not isinstance(pid, bool):
            current = _process_start(pid)
            reused = (
                current is not None
                and (recorded := _number(started)) is not None
                and abs(current - recorded) > 0.01
            )
            stale = current is None or reused
        else:
            stale = True
    data["stale"] = stale
    return data


def _number(value: object) -> float | None:
    """Return a number of the file as a finite float, or ``None``: the file may be damaged."""
    if not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) else None


def _scenario_text(scenario: object) -> str | None:
    if not isinstance(scenario, dict) or not scenario:
        return None
    index = scenario.get("index")
    total = scenario.get("total")
    position = f"{index}/{total}" if total else f"{index}"
    return f"{position} {scenario.get('name')}"


def format_status(data: Mapping[str, Any]) -> list[str]:
    """Human-readable lines describing a status dict from :func:`read_status`."""
    lines = [f"series: {data.get('series')} (run {data.get('run')}): {data.get('state')}"]
    scenario = _scenario_text(data.get("scenario"))
    if scenario:
        lines.append(f"scenario: {scenario}")
    step = data.get("step")
    if isinstance(step, dict) and step:
        text = f"step: {step.get('label')} (started {step.get('started')}"
        expected = _number(step.get("expected_s"))
        if expected is not None:
            text += f", usually {format_duration(expected)}"
        lines.append(text + ")")
    remaining = data.get("remaining")
    counts = f"done: {data.get('done', 0)}, failed: {data.get('failed', 0)}"
    if remaining is not None:
        counts += f", remaining: {remaining}"
    lines.append(counts)
    eta = _number(data.get("eta_s"))
    if eta is not None:
        basis = data.get("eta_basis")
        suffix = f" ({basis})" if basis else ""
        lines.append(f"time left: about {format_duration(eta)}{suffix}")
    elif data.get("state") in LIVE_STATES:
        lines.append("time left: unknown")
    if data.get("stale"):
        lines.append("stale: the run is no longer alive")
    return lines


def print_line(line: str) -> None:
    """Default progress printer: one line on standard output, never crashing."""
    stream = sys.stdout
    try:
        stream.write(line + "\n")
    except UnicodeEncodeError:
        encoding = getattr(stream, "encoding", None) or "ascii"
        stream.write(line.encode(encoding, errors="replace").decode(encoding) + "\n")
    with suppress(Exception):
        stream.flush()


__all__ = [
    "STATES",
    "STATUS_FILE",
    "STATUS_SCHEMA",
    "current_process_start",
    "format_status",
    "print_line",
    "read_status",
    "write_status",
]
