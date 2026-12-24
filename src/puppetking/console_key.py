"""The key that opens the console, as chosen by the person. Pure Python."""

from __future__ import annotations

import argparse

#: Key to the left of ``1``: opens the console on French and US layouts [T] (CK3 1.21.1.1).
DEFAULT_CONSOLE_SCANCODE = 0x29
SCANCODE_HELP = "hardware code of the console key, such as 0x2B or 43; default: 0x29"


def check_console_scancode(scancode: int) -> int:
    """Return ``scancode``, or raise ``ValueError`` when no key has this code."""
    if isinstance(scancode, bool) or not isinstance(scancode, int) or not (1 <= scancode <= 0x7F):
        raise ValueError(
            f"console_scancode must be an integer between 0x01 and 0x7F, got {scancode!r}"
        )
    return scancode


def scancode_argument(text: str) -> int:
    """Type of the command-line options: a decimal or ``0x`` value."""
    try:
        return check_console_scancode(int(text, 0))
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"{text!r} is not a key code between 0x01 and 0x7F (1 and 127), see docs/keyboard.md"
        ) from None
