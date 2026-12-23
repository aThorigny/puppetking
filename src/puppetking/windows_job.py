"""Windows jobs: groups of processes that a terminal or another program can end together.

A process started by a member of a job joins it, unless the job lets it leave. Jobs can be
nested: the ``python.exe`` of a virtual environment puts Python in a job of its own, which
every process may leave, inside the one of the terminal, if any. So a process started with
``CREATE_BREAKAWAY_FROM_JOB`` can start well and still be in the outer job.
"""

from __future__ import annotations

import ctypes
import os

CREATE_BREAKAWAY_FROM_JOB = 0x01000000
_PROCESS_QUERY_INFORMATION = 0x0400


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
