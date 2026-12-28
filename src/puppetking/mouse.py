"""Short, bounded mouse loans for CK3 running in the background (Windows, experimental).

Measured facts (CK3 1.21.1.1, Windows 11):
- The game reads clicks and hovers at the real OS cursor position even when not
  in the foreground; posted mouse messages only wake it up.
- A ``WH_MOUSE_LL`` hook that returns ``1`` for events without ``LLMHF_INJECTED``
  freezes physical mouse input while ``SetCursorPos`` still works.
- ``GetLastInputInfo`` also counts simulated input, so user idleness is tracked
  from the timestamp of the last physical event seen by the hook.
"""

from __future__ import annotations

import ctypes
import threading
import time
import winsound
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from ctypes import wintypes

from .game import PilotError

POLICIES = ("autonomous", "shared", "keyboard_only")

IN_USE, PAUSED, KEYBOARD_ONLY = "in use", "pause", "keyboard_only"


class MouseRefused(PilotError):
    """The mouse was not lent, or the person took it back with the ``Pause`` key.

    ``refusal`` says why: ``"in use"`` (the person was using the mouse), ``"pause"``
    (``Pause`` was pressed) or ``"keyboard_only"`` (the policy lends nothing).
    """

    def __init__(self, message: str, refusal: str = IN_USE):
        super().__init__(message)
        self.refusal = refusal


user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

WH_MOUSE_LL, WH_KEYBOARD_LL = 14, 13
LLMHF_INJECTED = 0x01
VK_PAUSE = 0x13
WM_MOUSEMOVE, WM_LBUTTONDOWN, WM_LBUTTONUP, WM_QUIT = 0x0200, 0x0201, 0x0202, 0x0012
WM_MOUSEWHEEL = 0x020A
WM_MOUSELEAVE = 0x02A3
WHEEL_DELTA = 120
MK_LBUTTON = 0x0001

LRESULT = ctypes.c_ssize_t
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
user32.SetWindowsHookExW.argtypes = (ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD)
user32.SetWindowsHookExW.restype = wintypes.HHOOK
user32.CallNextHookEx.argtypes = (wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
user32.CallNextHookEx.restype = LRESULT
user32.UnhookWindowsHookEx.argtypes = (wintypes.HHOOK,)
user32.PostThreadMessageW.argtypes = (
    wintypes.DWORD,
    wintypes.UINT,
    wintypes.WPARAM,
    wintypes.LPARAM,
)
user32.PostMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
user32.PostMessageW.restype = wintypes.BOOL

_DPI_INITIALIZED = False


def _ensure_dpi() -> None:
    global _DPI_INITIALIZED
    if _DPI_INITIALIZED:
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except (OSError, AttributeError):
        pass
    _DPI_INITIALIZED = True


def lparam(x: int, y: int) -> int:
    return (y & 0xFFFF) << 16 | (x & 0xFFFF)


def cursor_position() -> tuple[int, int]:
    _ensure_dpi()
    pt = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


def set_cursor_position(x: int, y: int) -> None:
    _ensure_dpi()
    user32.SetCursorPos(int(x), int(y))


def return_cursor(place: tuple[int, int]) -> tuple[int, int]:
    """Put the cursor at ``place``, on any screen, and return where it is then.

    Screens on the left of the main one, or above it, have negative coordinates. A second try
    serves when the first one ends elsewhere, as it could between two screen scales [?].
    """
    for _ in range(2):
        set_cursor_position(*place)
        if cursor_position() == place:
            break
    return cursor_position()


def client_to_screen(hwnd: int, x: int, y: int) -> tuple[int, int]:
    _ensure_dpi()
    pt = wintypes.POINT(int(x), int(y))
    user32.ClientToScreen(hwnd, ctypes.byref(pt))
    return pt.x, pt.y


def client_size(hwnd: int) -> tuple[int, int]:
    _ensure_dpi()
    rect = wintypes.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(rect))
    return rect.right, rect.bottom


def post_message(hwnd: int, msg: int, wparam: int, lp: int) -> bool:
    """Post ``msg`` to ``hwnd``; return ``False`` if Windows refused it."""
    return bool(user32.PostMessageW(hwnd, msg, wparam, lp))


def beep() -> None:
    try:
        winsound.MessageBeep()
    except RuntimeError:
        pass


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("pt", wintypes.POINT),
        ("mouseData", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class MouseHooks:
    """Low-level mouse and keyboard hooks running in a dedicated message-loop thread."""

    def __init__(self):
        self.active = False
        self.blocked = 0
        self.aborted = False
        self.ok = False
        self.last_activity = time.monotonic()
        self._tid: int | None = None
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        self._ready.wait(5)

    def _loop(self) -> None:
        self._tid = kernel32.GetCurrentThreadId()

        def mouse_cb(n, w, lp):
            if n == 0:
                info = ctypes.cast(lp, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                if not (info.flags & LLMHF_INJECTED):
                    self.last_activity = time.monotonic()
                    if self.active:
                        self.blocked += 1
                        return 1  # swallow physical mouse move/click during loan
            return user32.CallNextHookEx(None, n, w, lp)

        def keyboard_cb(n, w, lp):
            if (
                n == 0
                and ctypes.cast(lp, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents.vkCode == VK_PAUSE
            ):
                self.aborted = True
                self.active = False
            return user32.CallNextHookEx(None, n, w, lp)

        self._cb = (HOOKPROC(mouse_cb), HOOKPROC(keyboard_cb))  # keep callbacks alive
        h1 = user32.SetWindowsHookExW(WH_MOUSE_LL, self._cb[0], None, 0)
        h2 = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._cb[1], None, 0)
        self.ok = bool(h1 and h2)
        self._ready.set()
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        if h1:
            user32.UnhookWindowsHookEx(h1)
        if h2:
            user32.UnhookWindowsHookEx(h2)

    def close(self) -> None:
        self.active = False
        if self._tid is not None:
            user32.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)
        self._thread.join(3)


class Loan:
    """Permitted gestures during an active mouse loan (client coordinates)."""

    def __init__(self, hwnd: int, hooks: MouseHooks, expired: threading.Event):
        self._hwnd = hwnd
        self._hooks = hooks
        self._expired = expired

    def _ensure_active(self) -> None:
        if self._hooks.aborted:
            raise MouseRefused("mouse loan ended (cut by Pause key)", PAUSED)
        if self._expired.is_set():
            raise PilotError("mouse loan ended (cut after max_duration)")
        if not self._hooks.active:
            raise PilotError("mouse loan ended")

    def move(self, x: int, y: int) -> None:
        """Move the cursor to client coordinates ``(x, y)`` and wake the game."""
        self._ensure_active()
        sx, sy = client_to_screen(self._hwnd, x, y)
        set_cursor_position(sx, sy)
        post_message(self._hwnd, WM_MOUSEMOVE, 0, lparam(x, y))
        actual = cursor_position()
        if actual != (sx, sy):
            raise PilotError(
                f"cursor is not at expected position ({sx}, {sy}): seen at {actual}"
            )

    def hover(self, x: int, y: int, wait: float = 1.0) -> None:
        """Move the cursor to ``(x, y)`` and wait ``wait`` seconds."""
        self.move(x, y)
        deadline = time.monotonic() + wait
        while True:
            self._ensure_active()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            time.sleep(min(0.05, remaining))

    def click(self, x: int, y: int) -> None:
        """Move the cursor to ``(x, y)``, wait 0.15 s, then post a left click."""
        self.move(x, y)
        time.sleep(0.15)
        self._ensure_active()
        post_message(self._hwnd, WM_LBUTTONDOWN, MK_LBUTTON, lparam(x, y))
        time.sleep(0.05)
        post_message(self._hwnd, WM_LBUTTONUP, 0, lparam(x, y))

    def scroll(self, x: int, y: int, notches: int) -> None:
        """Move the cursor to ``(x, y)`` and post ``WM_MOUSEWHEEL`` for ``notches`` steps.

        Positive ``notches`` scrolls down, negative scrolls up, and ``0`` posts
        nothing. Whether CK3 handles posted ``WM_MOUSEWHEEL`` messages is not
        measured yet [?].
        """
        self._ensure_active()
        if notches == 0:
            return
        self.move(x, y)
        time.sleep(0.15)
        sx, sy = client_to_screen(self._hwnd, x, y)
        lp = lparam(sx, sy)
        sign = 1 if notches > 0 else -1
        wparam = ((-WHEEL_DELTA * sign) & 0xFFFF) << 16
        for idx in range(abs(notches)):
            if idx > 0:
                time.sleep(0.05)
            self._ensure_active()
            post_message(self._hwnd, WM_MOUSEWHEEL, wparam, lp)


class Mouse:
    """Coordinate bounded mouse loans according to the chosen policy."""

    hooks_cls = MouseHooks

    def __init__(
        self,
        hwnd: int,
        policy: str = "shared",
        log=print,
        idle: float = 2.0,
        max_wait: float = 30.0,
        warning: float = 3.0,
    ):
        if policy not in POLICIES:
            raise ValueError(
                f"unknown mouse policy: {policy!r} (expected: {', '.join(POLICIES)})"
            )
        self.hwnd = hwnd
        self.policy = policy
        self.log = log
        self.idle = idle
        self.max_wait = max_wait
        self.warning = warning
        self.loan_changes: int = 0  # loans started plus loans ended
        self._hooks: MouseHooks | None = None
        self._loan_ended = 0.0

    def used_since_loan(self) -> bool:
        """Whether the physical mouse was used since the end of the last loan."""
        return self._hooks is not None and self._hooks.last_activity > self._loan_ended

    def _ensure_hooks(self) -> MouseHooks:
        if self._hooks is None:
            hooks = self.hooks_cls()
            if not getattr(hooks, "ok", True):
                hooks.close()
                raise PilotError("failed to install Windows low-level mouse/keyboard hooks")
            self._hooks = hooks
        return self._hooks

    def _refuse(self, message: str, refusal: str) -> MouseRefused:
        self.log(message)
        return MouseRefused(message, refusal)

    def wait_until_free(
        self, timeout: float, idle: float, *, stop: Callable[[], object] | None = None
    ) -> bool:
        """Wait until the physical mouse has not been used for ``idle`` seconds.

        Borrows nothing and never blocks the mouse. Returns ``False`` when it is still
        in use after ``timeout`` seconds, or as soon as ``stop()`` is true. Raises
        ``MouseRefused`` if ``Pause`` is pressed, or was since the last loan was asked for.
        """
        hooks = self._ensure_hooks()
        deadline = time.monotonic() + timeout
        while True:
            if hooks.aborted:
                raise self._refuse("Pause pressed while waiting for the mouse", PAUSED)
            if stop is not None and stop():
                return False
            now = time.monotonic()
            if now - hooks.last_activity >= idle:
                return True
            if now >= deadline:
                return False
            time.sleep(min(0.05, deadline - now))

    @contextmanager
    def borrow(
        self,
        reason: str,
        max_duration: float = 3.0,
        *,
        park: tuple[int, int] | None = None,
        always_park: bool = False,
    ) -> Iterator[Loan]:
        """Borrow the mouse for the duration of the block and always restore it.

        When ``park`` (client coordinates ``(x, y)``) is given and the pointer
        started inside the game window's client area, the pointer is moved to
        ``park`` instead of returning to its original position. This avoids
        leaving the pointer over the map where it can trigger a tooltip. With
        ``always_park``, it is moved there wherever it started, and the game is told
        so: otherwise CK3 kept the tooltip of the last click open ([T] 25 Dec 2026). If the
        actual cursor position after parking is outside the client area, posts
        ``WM_MOUSELEAVE`` to the game window so CK3 closes any open map tooltip
        (in windowed mode, moving the cursor onto the title bar with
        ``SetCursorPos`` left a map tooltip open for at least 10 s, and posting
        ``WM_MOUSELEAVE`` closed it within 1 s, [T] 16 Dec 2026).

        Raises ``MouseRefused`` if the policy lends nothing, if the mouse stays in use,
        or if ``Pause`` is pressed at any moment from this call to the end of the loan:
        when the last gesture was already made, the error comes at the end of the block.
        """
        if self.policy == "keyboard_only":
            raise self._refuse(f"mouse loan refused (keyboard_only): {reason}", KEYBOARD_ONLY)

        hooks = self._ensure_hooks()
        hooks.aborted = False  # from here on, a press of Pause is never forgotten
        refused = f"mouse loan refused by user (Pause pressed): {reason}"

        if self.policy == "shared":
            deadline = time.monotonic() + self.max_wait
            while time.monotonic() - hooks.last_activity < self.idle:
                if hooks.aborted:
                    raise self._refuse(refused, PAUSED)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise self._refuse(
                        f"mouse loan refused (mouse still in use after {self.max_wait:g} s): "
                        f"{reason}",
                        IN_USE,
                    )
                time.sleep(min(0.05, remaining))

            self.log(
                f"mouse will be borrowed for {max_duration:g} s: {reason}; press Pause to refuse"
            )
            beep()
            warn_deadline = time.monotonic() + self.warning
            while True:
                if hooks.aborted:
                    raise self._refuse(refused, PAUSED)
                remaining = warn_deadline - time.monotonic()
                if remaining <= 0:
                    break
                time.sleep(min(0.05, remaining))

        origin = cursor_position()
        hooks.blocked = 0
        expired = threading.Event()
        self.loan_changes += 1
        hooks.active = True

        def _cut_timeout() -> None:
            expired.set()
            hooks.active = False

        timer = threading.Timer(max_duration, _cut_timeout)
        timer.daemon = True
        timer.start()
        started = time.monotonic()
        cut = f"mouse loan cut by Pause key: {reason}"
        try:
            loan = Loan(self.hwnd, hooks, expired)
            loan._ensure_active()  # Pause may have been pressed just before the loan
            yield loan
        except PilotError as exc:
            if hooks.aborted and not isinstance(exc, MouseRefused):
                raise MouseRefused(f"{cut} ({exc})", PAUSED) from exc
            raise
        finally:
            self.loan_changes += 1
            timer.cancel()
            parked_at: tuple[int, int] | None = None
            client_bounds: tuple[int, int, int, int] | None = None
            try:
                target = origin
                if park is not None:
                    cw, ch = client_size(self.hwnd)
                    left, top = client_to_screen(self.hwnd, 0, 0)
                    right, bottom = client_to_screen(self.hwnd, cw, ch)
                    inside = left <= origin[0] < right and top <= origin[1] < bottom
                    if always_park or inside:
                        target = client_to_screen(self.hwnd, *park)
                        client_bounds = (left, top, right, bottom)
                set_cursor_position(*target)
                if client_bounds is not None:
                    parked_at = cursor_position()
            finally:
                hooks.active = False
            if parked_at is not None:
                self.log(f"loan: pointer parked at ({parked_at[0]}, {parked_at[1]})")
                assert client_bounds is not None  # noqa: S101  set when parked_at is set
                left, top, right, bottom = client_bounds
                if always_park:
                    at = lparam(parked_at[0] - left, parked_at[1] - top)
                    try:
                        post_message(self.hwnd, WM_MOUSEMOVE, 0, at)
                    except Exception as exc:  # noqa: BLE001 - as below
                        self.log(f"loan: WM_MOUSEMOVE failed: {exc}")
                if not (left <= parked_at[0] < right and top <= parked_at[1] < bottom):
                    try:
                        posted = post_message(self.hwnd, WM_MOUSELEAVE, 0, 0)
                    except Exception as exc:  # noqa: BLE001 - a failed post must not fail the loan
                        self.log(f"loan: WM_MOUSELEAVE failed: {exc}")
                    else:
                        if posted:
                            self.log("loan: pointer left the client area, WM_MOUSELEAVE posted")
                        else:
                            self.log("loan: WM_MOUSELEAVE failed: PostMessageW refused it")
            self._loan_ended = time.monotonic()
            duration = self._loan_ended - started
            if hooks.aborted:
                status = "cut by Pause key"
            elif expired.is_set():
                status = "cut after max_duration"
            else:
                status = "granted"
            self.log(
                f"loan: {reason}; {duration:.2f} s; {hooks.blocked} blocked events; {status}"
            )
        if hooks.aborted:  # pressed after the last gesture
            raise MouseRefused(cut, PAUSED)

    def close(self) -> None:
        """Uninstall low-level hooks if they were installed."""
        if self._hooks is not None:
            self._hooks.close()
            self._hooks = None
