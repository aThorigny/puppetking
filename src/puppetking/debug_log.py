"""Follow CK3's ``logs/debug.log`` to track game state without inspecting the screen.

CK3 recreates ``debug.log`` on every launch, so the reader resets automatically
whenever the file shrinks. Measured log lines (CK3 1.21.1.1):
- ``Setting idler 'In Game'``: the save is loaded and the game UI is active;
- ``Running console command: <cmd>`` followed by ``console_success: <reply>``
  (or another ``console_...`` line): console command output.

The same reader is used for ``logs/error.log``: ``skip_existing()`` ignores
content written before launch, and a fingerprint of the file's leading bytes
detects a recreated file even if it has already grown past the previous offset.
CK3 recreates ``error.log`` on every launch and writes errors as they happen
(measured, CK3 1.21.1.1).
"""

from __future__ import annotations

import os
import re
import time
from pathlib import Path


class LogTimeout(TimeoutError):
    """Raised when an expected pattern does not appear in ``debug.log`` in time."""


class DebugLog:
    """Incremental line reader for CK3's ``logs/debug.log``."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._pos = 0
        self._remainder = ""
        self._head: bytes | None = None
        self.lines: list[str] = []

    def reset(self) -> None:
        """Reset reader offset and buffered lines to the beginning of the file."""
        self._pos = 0
        self._remainder = ""
        self.lines = []

    def skip_existing(self) -> None:
        """Start reading from the current end of the file, ignoring earlier lines."""
        self._remainder = ""
        self.lines = []
        try:
            with open(self.path, "rb") as f:
                self._head = f.read(64)
                f.seek(0, os.SEEK_END)
                self._pos = f.tell()
        except FileNotFoundError:
            self._pos = 0
            self._head = b""

    def read(self) -> list[str]:
        """Read any newly completed lines without blocking."""
        try:
            size = self.path.stat().st_size
        except OSError:
            return []
        reset_needed = False
        if size < self._pos:  # file recreated on game relaunch
            if size == 0:
                self.reset()
                self._head = None
                return []
            reset_needed = True
            start_pos = 0
        else:
            start_pos = self._pos
            if size == start_pos and not self._head:
                return []
        try:
            with open(self.path, "rb") as f:
                if not reset_needed and self._head:
                    head = f.read(len(self._head))
                    if head != self._head:  # recreated and already past the old offset
                        reset_needed = True
                        start_pos = 0
                if size == start_pos:
                    return []
                f.seek(start_pos)
                chunk = f.read(size - start_pos)
        except OSError:
            return []
        if reset_needed:
            self.reset()
            self._head = None
        self._pos = start_pos + len(chunk)
        text = self._remainder + chunk.decode("utf-8", errors="replace")
        parts = text.split("\n")
        self._remainder = parts.pop()
        new_lines = [line.rstrip("\r") for line in parts]
        self.lines.extend(new_lines)
        return new_lines

    def wait_for(
        self,
        pattern: str,
        timeout: float,
        start: int | None = None,
        check_alive=None,
        poll: float = 0.5,
    ) -> re.Match[str]:
        """Wait for a line matching regex ``pattern``.

        ``start`` is the index in ``self.lines`` from which to start searching
        (defaults to only future lines). ``check_alive`` is called on each poll
        iteration and should raise if the game process exited.
        """
        rx = re.compile(pattern)
        idx = len(self.lines) if start is None else start
        deadline = time.monotonic() + timeout
        while True:
            self.read()
            while idx < len(self.lines):
                match = rx.search(self.lines[idx])
                idx += 1
                if match:
                    return match
            if check_alive is not None:
                check_alive()
            if time.monotonic() > deadline:
                raise LogTimeout(f"pattern not found in debug.log after {timeout:.0f} s: {pattern}")
            time.sleep(poll)

    def wait_for_nth(
        self,
        pattern: str,
        n: int,
        timeout: float,
        check_alive=None,
        poll: float = 0.5,
    ) -> int:
        """Wait until ``n`` lines match regex ``pattern`` and return the index of the n-th.

        The search always covers the whole file and works with line indexes, so
        identical lines (same text, same timestamp) are counted one by one.
        With ``n == 0``, return the last matching line already read, or wait for
        the first one.
        """
        rx = re.compile(pattern)
        deadline = time.monotonic() + timeout
        while True:
            self.read()
            found = [i for i, line in enumerate(self.lines) if rx.search(line)]
            if n > 0 and len(found) >= n:
                return found[n - 1]
            if n == 0 and found:
                return found[-1]
            if check_alive is not None:
                check_alive()
            if time.monotonic() > deadline:
                raise LogTimeout(
                    f"{max(n, 1)} line(s) matching {pattern} not found in debug.log "
                    f"after {timeout:.0f} s ({len(found)} found)"
                )
            time.sleep(poll)
