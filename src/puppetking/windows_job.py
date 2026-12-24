"""Windows jobs: groups of processes that a terminal or another program can end together.

A process started by a member of a job joins it, unless the job lets it leave. Jobs can be
nested: the ``python.exe`` of a virtual environment puts Python in a job of its own, which
every process may leave, inside the one of the terminal, if any. So a process started with
``CREATE_BREAKAWAY_FROM_JOB`` can start well and still be in the outer job.

On some computers, Windows itself puts every process in a job. So being in a job does not
mean being in the one that ends with the terminal, and Windows does not say which jobs a
process is in. :func:`start_outside_jobs` has another proof: the session of the parent.
"""

from __future__ import annotations

import ctypes
import os
import subprocess
from contextlib import suppress
from dataclasses import dataclass

from .system_tool import system_tool

CREATE_BREAKAWAY_FROM_JOB = 0x01000000
_PROCESS_QUERY_INFORMATION = 0x0400
_START_SECONDS = 40
# The command line goes through the environment: nothing in it can be read as PowerShell.
# First, only the modules of Windows itself: at the first command, PowerShell reads all the
# modules it can find, which takes long on a computer that has many (16 s with 400 small ones,
# 1 s without them).
_START_SCRIPT = (
    '$env:PSModulePath = "$PSHOME\\Modules"; '
    "$s = New-CimInstance -ClassName Win32_ProcessStartup -ClientOnly "
    "-Property @{ShowWindow=[uint16]0}; "
    "$r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create "
    "-Arguments @{CommandLine=$env:PUPPETKING_COMMAND; ProcessStartupInformation=$s}; "
    'Write-Output "$($r.ReturnValue) $($r.ProcessId)"; '
    # A line of its own: if this fails, the first one is still read.
    "$p = (Get-CimInstance -ClassName Win32_Process -Property ParentProcessId "
    '-Filter "ProcessId=$($r.ProcessId)").ParentProcessId; '
    'Write-Output "$((Get-Process -Id $PID).SessionId) $((Get-Process -Id $p).SessionId)"'
)


@dataclass(frozen=True)
class Outsider:
    """A process started by Windows itself. ``outside``: it is surely in no job of this one."""

    pid: int
    outside: bool


def in_job(pid: int) -> bool:
    """Return whether process ``pid`` belongs to a job; also true when Windows does not say.

    Ask this of a process just started from here, not of the current one: in a virtual
    environment, the current process is always in a job of its own. ``False`` is a proof that
    no job can end the process; ``True`` is not a proof that one will.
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


def _differ(sessions: str) -> bool:
    """Whether ``sessions`` holds two numbers, and not the same one twice."""
    words = sessions.split()
    return len(words) == 2 and all(map(str.isdecimal, words)) and int(words[0]) != int(words[1])


def start_outside_jobs(command: list[str]) -> Outsider | None:
    """Start a hidden process through Windows Management Instrumentation (WMI).

    It gets the usual environment of the user, not the one of the current process, and no
    pipe. Returns ``None`` when it could not be started this way.

    A new process joins the jobs of its parent, here a service of Windows. That service runs
    in another session than the current process, and all the processes of a job are in the
    same session (both documented by Microsoft): so the two share no job. When the sessions
    are the same or not known, as when this runs in a service, only a process in no job at
    all is said to be outside.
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
        started, _, sessions = done.stdout.strip().partition("\n")
        result, pid = map(int, started.split())
        if result == 0:
            return Outsider(pid, _differ(sessions) or not in_job(pid))
    return None
