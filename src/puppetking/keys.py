"""Send keystrokes to the CK3 window (Windows only).

Two backends:
- :class:`WindowMessages`: Windows messages posted directly to the game window
  (``WM_KEYDOWN`` / ``WM_CHAR``). Does not require foreground focus or an idle
  keyboard.
- :class:`GlobalKeyboard`: ``SendInput`` global keyboard injection. Requires
  foreground focus and no concurrent user typing. Text is sent as Unicode
  (``KEYEVENTF_UNICODE``), independent of keyboard layout.

Control keys use physical scancodes (key positions rather than characters):
by default, the console key is to the left of ``1`` (scancode ``0x29``,
````` on QWERTY, ``²`` on AZERTY).
"""

from __future__ import annotations

import ctypes
import time
from ctypes import wintypes

from .console_key import DEFAULT_CONSOLE_SCANCODE

user32 = ctypes.WinDLL("user32", use_last_error=True)

SC_CONSOLE = DEFAULT_CONSOLE_SCANCODE  # key to the left of '1'
SC_ENTER = 0x1C
SC_SPACE = 0x39
SC_BACKSPACE = 0x0E
SC_ESCAPE = 0x01

WM_KEYDOWN, WM_KEYUP, WM_CHAR = 0x0100, 0x0101, 0x0102
WM_SYSKEYDOWN, WM_SYSKEYUP = 0x0104, 0x0105
MAPVK_VK_TO_VSC = 0
MAPVK_VSC_TO_VK_EX = 3

VK_SHIFT, VK_CONTROL, VK_MENU = 0x10, 0x11, 0x12
SC_SHIFT, SC_CTRL, SC_ALT = 0x2A, 0x1D, 0x38

_MODIFIERS: dict[str, tuple[int, int]] = {
    "alt": (VK_MENU, SC_ALT),
    "ctrl": (VK_CONTROL, SC_CTRL),
    "shift": (VK_SHIFT, SC_SHIFT),
}

_SCANCODE_KEYS: dict[str, int] = {
    "F1": 0x3B,
    "F2": 0x3C,
    "F3": 0x3D,
    "F4": 0x3E,
    "F5": 0x3F,
    "F6": 0x40,
    "F7": 0x41,
    "F8": 0x42,
    "F9": 0x43,
    "F10": 0x44,
    "F11": 0x57,
    "F12": 0x58,
    "ESCAPE": SC_ESCAPE,
    "RETURN": SC_ENTER,
    "SPACE": SC_SPACE,
    "TAB": 0x0F,
    "PAGE_UP": 0x49,
    "PAGE_DOWN": 0x51,
    "LEFT": 0x4B,
    "RIGHT": 0x4D,
    "UP": 0x48,
    "DOWN": 0x50,
}

# Seconds between two Backspace messages. CK3 lost none, even without a pause (measured).
BACKSPACE_PAUSE = 0.001

# Extended keys require bit 24 set in lParam (PAGE_UP, PAGE_DOWN, arrows).
_EXTENDED = {0x49, 0x51, 0x4B, 0x4D, 0x48, 0x50}

user32.MapVirtualKeyW.restype = wintypes.UINT
user32.MapVirtualKeyW.argtypes = (wintypes.UINT, wintypes.UINT)
user32.PostMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
user32.PostMessageW.restype = wintypes.BOOL


def process_window(pid: int) -> int | None:
    """Return the HWND of the largest visible window belonging to ``pid``."""
    found: list[tuple[int, int]] = []
    enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def callback(hwnd, _):
        proc_id = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(proc_id))
        if proc_id.value == pid and user32.IsWindowVisible(hwnd):
            rect = wintypes.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rect))
            found.append(((rect.right - rect.left) * (rect.bottom - rect.top), hwnd))
        return True

    user32.EnumWindows(enum_proc(callback), 0)
    return max(found)[1] if found else None


class WindowMessages:
    """Post key messages directly to a window without stealing foreground focus."""

    def __init__(self, hwnd: int, pause: float = 0.03):
        self.hwnd = hwnd
        self.pause = pause

    def _lparam(self, sc: int, key_up: bool, alt: bool = False) -> int:
        lp = 1 | (sc << 16)
        if sc in _EXTENDED:
            lp |= 1 << 24
        if alt:
            lp |= 1 << 29
        if key_up:
            lp |= (1 << 30) | (1 << 31)
        return lp

    def key(self, sc: int) -> None:
        """Press and release a key identified by its hardware scancode.

        Only Backspace uses the shorter ``BACKSPACE_PAUSE``: the other keys were not measured.
        """
        pause = min(self.pause, BACKSPACE_PAUSE) if sc == SC_BACKSPACE else self.pause
        vk = user32.MapVirtualKeyW(sc, MAPVK_VSC_TO_VK_EX)
        user32.PostMessageW(self.hwnd, WM_KEYDOWN, vk, self._lparam(sc, False))
        time.sleep(pause)
        user32.PostMessageW(self.hwnd, WM_KEYUP, vk, self._lparam(sc, True))
        time.sleep(pause)

    def combo(self, text: str) -> None:
        """Send a shortcut string such as ``F1``, ``alt+t``, ``ctrl+G``, or ``PAGE_DOWN``.

        Alt combinations use ``WM_SYSKEYDOWN``/``WM_SYSKEYUP`` with bit 29 set.
        Ctrl combinations use ``WM_KEYDOWN``/``WM_KEYUP``. Shift is ignored by
        CK3 when posted to a background window, so any combination containing
        ``shift`` is rejected with :class:`ValueError`.
        """
        parts = [part.strip() for part in text.split("+")]
        if not parts or any(not part for part in parts):
            raise ValueError(f"empty or malformed key combination: {text!r}")

        mods: list[str] = []
        for part in parts[:-1]:
            mod_name = part.lower()
            if mod_name not in _MODIFIERS or mod_name in mods:
                raise ValueError(f"unknown or repeated modifier: {part!r}")
            mods.append(mod_name)

        if "shift" in mods:
            raise ValueError(
                f"Shift is not delivered to the game via posted messages: rejected combo {text!r}"
            )

        key_name = parts[-1].upper()
        if len(key_name) == 1 and ("A" <= key_name <= "Z" or "0" <= key_name <= "9"):
            # Letter virtual key codes work directly across layouts (measured on AZERTY).
            vk = ord(key_name)
            sc = user32.MapVirtualKeyW(vk, MAPVK_VK_TO_VSC)
            is_char_key = True
        elif key_name in _SCANCODE_KEYS:
            sc = _SCANCODE_KEYS[key_name]
            vk = user32.MapVirtualKeyW(sc, MAPVK_VSC_TO_VK_EX)
            is_char_key = False
        else:
            raise ValueError(f"unknown key: {parts[-1]!r}")

        if not mods:
            if not is_char_key:
                self.key(sc)
                return
            user32.PostMessageW(self.hwnd, WM_KEYDOWN, vk, self._lparam(sc, False))
            time.sleep(self.pause)
            user32.PostMessageW(self.hwnd, WM_KEYUP, vk, self._lparam(sc, True))
            time.sleep(self.pause)
            return

        if "alt" in mods:
            for mod_name in mods:
                vk_m, sc_m = _MODIFIERS[mod_name]
                if mod_name == "alt":
                    user32.PostMessageW(
                        self.hwnd, WM_SYSKEYDOWN, vk_m, self._lparam(sc_m, False, alt=True)
                    )
                else:
                    user32.PostMessageW(
                        self.hwnd, WM_KEYDOWN, vk_m, self._lparam(sc_m, False)
                    )
                time.sleep(self.pause)
            user32.PostMessageW(
                self.hwnd, WM_SYSKEYDOWN, vk, self._lparam(sc, False, alt=True)
            )
            time.sleep(self.pause)
            user32.PostMessageW(
                self.hwnd, WM_SYSKEYUP, vk, self._lparam(sc, True, alt=True)
            )
            time.sleep(self.pause)
            for mod_name in reversed(mods):
                vk_m, sc_m = _MODIFIERS[mod_name]
                user32.PostMessageW(self.hwnd, WM_KEYUP, vk_m, self._lparam(sc_m, True))
                time.sleep(self.pause)
        else:
            for mod_name in mods:
                vk_m, sc_m = _MODIFIERS[mod_name]
                user32.PostMessageW(self.hwnd, WM_KEYDOWN, vk_m, self._lparam(sc_m, False))
                time.sleep(self.pause)
            user32.PostMessageW(self.hwnd, WM_KEYDOWN, vk, self._lparam(sc, False))
            time.sleep(self.pause)
            user32.PostMessageW(self.hwnd, WM_KEYUP, vk, self._lparam(sc, True))
            time.sleep(self.pause)
            for mod_name in reversed(mods):
                vk_m, sc_m = _MODIFIERS[mod_name]
                user32.PostMessageW(self.hwnd, WM_KEYUP, vk_m, self._lparam(sc_m, True))
                time.sleep(self.pause)

    def text(self, s: str) -> None:
        """Post Unicode characters via ``WM_CHAR``."""
        for ch in s:
            user32.PostMessageW(self.hwnd, WM_CHAR, ord(ch), 1)
            time.sleep(self.pause)


# --- SendInput ---------------------------------------------------------------
INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP, KEYEVENTF_UNICODE, KEYEVENTF_SCANCODE = 0x0002, 0x0004, 0x0008


class _KI(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _MI(ctypes.Structure):  # only used to size the INPUT union properly
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _U(ctypes.Union):
    _fields_ = [("ki", _KI), ("mi", _MI)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _U)]


def _send_input(*events: tuple[int, int, int]) -> None:
    arr = (_INPUT * len(events))()
    for i, (vk, sc, flags) in enumerate(events):
        arr[i].type = INPUT_KEYBOARD
        arr[i].u.ki = _KI(vk, sc, flags, 0, 0)
    user32.SendInput(len(events), arr, ctypes.sizeof(_INPUT))


def restore_foreground(hwnd: int) -> bool:
    """Restore foreground focus to ``hwnd`` without minimizing the game window."""
    _send_input((0x12, 0, 0), (0x12, 0, KEYEVENTF_KEYUP))  # Alt tap allows SetForegroundWindow
    user32.SetForegroundWindow(hwnd)
    time.sleep(0.5)
    return user32.GetForegroundWindow() == hwnd


class GlobalKeyboard:
    """Simulated global keyboard (``SendInput``); requires the target window in foreground."""

    def __init__(self, hwnd: int, pause: float = 0.03):
        self.hwnd = hwnd
        self.pause = pause

    def focus(self) -> bool:
        """Bring the target window to the foreground."""
        _send_input((0x12, 0, 0), (0x12, 0, KEYEVENTF_KEYUP))
        user32.ShowWindow(self.hwnd, 9)  # SW_RESTORE
        ok = bool(user32.SetForegroundWindow(self.hwnd))
        time.sleep(0.4)
        return ok and user32.GetForegroundWindow() == self.hwnd

    def key(self, sc: int) -> None:
        """Press and release a hardware scancode via ``SendInput``."""
        _send_input((0, sc, KEYEVENTF_SCANCODE), (0, sc, KEYEVENTF_SCANCODE | KEYEVENTF_KEYUP))
        time.sleep(self.pause)

    def text(self, s: str) -> None:
        """Type Unicode text via ``SendInput``."""
        for ch in s:
            _send_input(
                (0, ord(ch), KEYEVENTF_UNICODE),
                (0, ord(ch), KEYEVENTF_UNICODE | KEYEVENTF_KEYUP),
            )
            time.sleep(self.pause)
