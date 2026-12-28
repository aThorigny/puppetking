"""Out-of-process window capture worker for Puppet King.

Launched as a standalone script (``python capture_service.py``) with no imports
from ``puppetking``. ``windows-capture`` runs native threads that can crash the
whole process, so it is kept away from the process that protects the player files.

Binary stdin / stdout protocol, all numbers big-endian:
- request: window handle (8 bytes), then the seconds to wait for a frame (8-byte float);
- reply: width and height (4 bytes each) and payload size (8 bytes), then the
  payload: RGB pixels, or a UTF-8 error message when width and height are ``0``.
"""

from __future__ import annotations

import ctypes
import faulthandler
import os
import struct
import sys
import threading
from contextlib import suppress

REQUEST = struct.Struct(">Qd")
REPLY = struct.Struct(">IIQ")

_MSG_DEPS = 'optional dependency missing: pip install "puppetking[screen]"'
_MSG_NO_FRAME = "no frame received from the game window"
# Longer than the parent waits: it only ends a frozen worker whose parent is gone.
_FROZEN_AFTER = 30.0


class CaptureError(Exception):
    """A failure to report to the parent; the worker goes on."""


def keep_com_loaded() -> None:
    """Hold one reference on the COM multithreaded apartment until the process ends.

    A precaution, not a proven fix: ``windows-capture`` 2.0.1 initialises COM in the
    thread of each capture and releases it at the end, and Windows may unload a library
    when COM has no user left. ``GraphicsCapture.dll`` was never seen unloaded that way.
    """
    with suppress(AttributeError, OSError):
        cookie = ctypes.c_void_p()
        ctypes.WinDLL("ole32").CoIncrementMTAUsage(ctypes.byref(cookie))


def set_dpi_aware() -> None:
    with suppress(AttributeError, OSError):
        ctypes.windll.shcore.SetProcessDpiAwareness(2)


class Grabber:
    """Take one frame per capture session, and never overlap two sessions."""

    def __init__(self) -> None:
        self._control = None
        self._session = None
        self._stopping = False

    def capture(self, hwnd: int, timeout: float) -> tuple[int, int, bytes]:
        """Return ``(width, height, RGB pixels)`` for one frame of the window ``hwnd``."""
        self.finish()
        try:
            from windows_capture import WindowsCapture
        except ImportError as exc:
            raise CaptureError(f"{_MSG_DEPS} ({exc})") from exc

        result: list[tuple[int, int, bytes]] = []
        done = threading.Event()
        session = WindowsCapture(cursor_capture=False, draw_border=False, window_hwnd=hwnd)
        self._session = session

        @session.event
        def on_frame_arrived(frame, control):
            if not done.is_set():  # a second frame may come before the session stops
                pixels = frame.frame_buffer  # height x width x BGRA
                height, width = pixels.shape[:2]
                result.append((width, height, pixels[:, :, 2::-1].tobytes()))
            control.stop()
            done.set()

        @session.event
        def on_closed():
            done.set()

        self._control = session.start_free_threaded()
        self._stopping = done.wait(timeout)
        if not result:
            raise CaptureError(_MSG_NO_FRAME)
        return result.pop()

    def finish(self) -> None:
        """Wait until the native thread of the last capture has ended, then free the session.

        A session that is already stopping is only waited for: ``stop`` would post a
        second quit message, which cuts its clean-up short.

        ``windows-capture`` 2.0.1 never frees a session by itself: the session and its native
        object keep each other alive, and Python cannot see that cycle. Anything that the event
        handlers hold, such as the image, would stay in memory until this process ends.
        """
        control, self._control = self._control, None
        if control is not None:
            with suppress(Exception):  # an error of the last session changes nothing here
                control.wait() if self._stopping else control.stop()
        session, self._session = self._session, None
        if session is not None:
            session.capture = None  # breaks the cycle


def _read_exact(stream, size: int) -> bytes:
    data = b""
    while len(data) < size:
        block = stream.read(size - len(data))
        if not block:
            return b""
        data += block
    return data


def serve(stdin, stdout, grabber) -> None:
    """Answer capture requests from ``stdin`` on ``stdout`` until ``stdin`` is closed."""
    while True:
        request = _read_exact(stdin, REQUEST.size)
        if not request:
            return
        hwnd, timeout = REQUEST.unpack(request)
        with suppress(AttributeError, OSError, RuntimeError, ValueError):  # no usable stderr
            faulthandler.dump_traceback_later(timeout + _FROZEN_AFTER, exit=True)
        try:
            width, height, payload = grabber.capture(hwnd, timeout)
        except CaptureError as exc:
            width, height, payload = 0, 0, str(exc).encode("utf-8")
        except Exception as exc:  # noqa: BLE001
            width, height = 0, 0
            payload = f"window capture failed: {type(exc).__name__}: {exc}".encode()
        stdout.write(REPLY.pack(width, height, len(payload)))
        stdout.write(payload)
        stdout.flush()
        # After the reply: a crash or a freeze while closing the session costs no image.
        grabber.finish()
        faulthandler.cancel_dump_traceback_later()


def main() -> None:
    # Keep the reply channel for replies: anything a library prints goes to stderr.
    stdout = os.fdopen(os.dup(sys.stdout.fileno()), "wb")
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    keep_com_loaded()
    set_dpi_aware()
    serve(sys.stdin.buffer, stdout, Grabber())


if __name__ == "__main__":
    main()
