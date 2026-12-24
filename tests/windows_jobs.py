"""A Windows job that kills its processes when it is closed, as some programs make."""

from __future__ import annotations

import ctypes
import subprocess

_KILL_ON_JOB_CLOSE = 0x2000
_EXTENDED_LIMITS = 9


class _Limits(ctypes.Structure):  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
    _fields_ = [
        ("times", ctypes.c_int64 * 2),
        ("flags", ctypes.c_uint32),
        ("working_set", ctypes.c_size_t * 2),
        ("active_processes", ctypes.c_uint32),
        ("affinity", ctypes.c_size_t),
        ("classes", ctypes.c_uint32 * 2),
        ("io", ctypes.c_uint64 * 6),
        ("memory", ctypes.c_size_t * 4),
    ]


class KillJob:
    """Its processes may not leave it, and :meth:`close` ends them all."""

    def __init__(self):
        self._api = api = ctypes.WinDLL("kernel32", use_last_error=True)
        api.CreateJobObjectW.restype = ctypes.c_void_p
        api.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
        api.SetInformationJobObject.argtypes = [
            ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32
        ]
        api.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        api.CloseHandle.argtypes = [ctypes.c_void_p]
        self._handle = api.CreateJobObjectW(None, None)
        limits = _Limits(flags=_KILL_ON_JOB_CLOSE)
        assert api.SetInformationJobObject(
            self._handle, _EXTENDED_LIMITS, ctypes.byref(limits), ctypes.sizeof(limits)
        ), ctypes.get_last_error()

    def add(self, process: subprocess.Popen) -> None:
        """Add a process, before it starts others: only those join the job with it."""
        assert self._api.AssignProcessToJobObject(
            self._handle, int(process._handle)
        ), ctypes.get_last_error()

    def close(self) -> None:
        if self._handle is not None:
            self._api.CloseHandle(self._handle)
            self._handle = None
