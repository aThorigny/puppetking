"""Windows jobs: groups of processes that a terminal or another program can end together.

A process started by a member of a job joins it, unless the job lets it leave. Jobs can be
nested: the ``python.exe`` of a virtual environment puts Python in a job of its own, which
every process may leave, inside the one of the terminal, if any. So a process started with
``CREATE_BREAKAWAY_FROM_JOB`` can start well and still be in the outer job.
"""

from __future__ import annotations

import ctypes
import os
import subprocess
from contextlib import suppress

from .system_tool import system_tool

CREATE_BREAKAWAY_FROM_JOB = 0x01000000
_PROCESS_QUERY_INFORMATION = 0x0400
_START_SECONDS = 40
# The command line goes through the environment: nothing in it can be read as PowerShell.
_START_SCRIPT = (
    "$s = New-CimInstance -ClassName Win32_ProcessStartup -ClientOnly "
    "-Property @{ShowWindow=[uint16]0}; "
    "$r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create "
    "-Arguments @{CommandLine=$env:PUPPETKING_COMMAND; ProcessStartupInformation=$s}; "
    'Write-Output "$($r.ReturnValue) $($r.ProcessId)"'
)


def in_job(pid: int) -> bool:
    """Return whether process ``pid`` belongs to a job; also true when Windows does not say.

    Ask this of a process just started from here, not of the current one: in a virtual
    environment, the current process is always in a job of its own.
    """
    if os.name != "nt":
        return False
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.IsProcessInJob.argtypes = [
        wintypes.HANDLE,
        wintypes.HANDLE,
        ctypes.POINTER(wintypes.BOOL),
    ]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel32.OpenProcess(_PROCESS_QUERY_INFORMATION, False, pid)
    if not handle:
        return True
    try:
        answer = wintypes.BOOL()
        done = kernel32.IsProcessInJob(handle, None, ctypes.byref(answer))
        return bool(answer.value) if done else True
    finally:
        kernel32.CloseHandle(handle)


def start_outside_jobs(command: list[str]) -> int | None:
    """Start a hidden process through Windows Management Instrumentation; return its number.

    Windows itself creates the process, so it joins none of the jobs of the current one
    (documented by Microsoft for ``Win32_Process.Create``). It gets the usual environment of
    the user, not the one of the current process, and no pipe. Returns ``None`` when it could
    not be started this way.
    """
    if os.name != "nt":
        return None
    environment = {**os.environ, "PUPPETKING_COMMAND": subprocess.list2cmdline(command)}
    # Without it, Windows PowerShell only loads its own modules. A PowerShell 7 that started
    # this process leaves the folders of modules that Windows PowerShell cannot load.
    environment = {k: v for k, v in environment.items() if k.upper() != "PSMODULEPATH"}
    with suppress(OSError, ValueError, subprocess.TimeoutExpired):
        done = subprocess.run(  # noqa: S603  fixed argument list, no shell
            [
                system_tool(r"WindowsPowerShell\v1.0\powershell"),
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                _START_SCRIPT,
            ],
            env=environment,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=_START_SECONDS,
            creationflags=subprocess.CREATE_NO_WINDOW,
            check=False,
        )
        result, pid = map(int, done.stdout.split())
        if result == 0:
            return pid
    return None
