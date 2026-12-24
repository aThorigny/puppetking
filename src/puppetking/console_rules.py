"""Console commands that Puppet King must not send as they are, in one shared list.

:class:`~puppetking.guardian.Guardian`, the no-code scenarios and the agent policy all read
it, so that a command added here is refused everywhere it should be. Pure Python.
"""

from __future__ import annotations

import re
import unicodedata

#: Write a save: the game could replace one of the player's.
SAVE_COMMANDS = ("save", "autosave", "pause_and_save_on")
#: Load a save: Puppet King would lose track of the date and of the loaded save.
#: ``reload`` is not one of them: it reads the files of the game and the mods again.
LOAD_COMMANDS = ("load", "load_game", "loadsave", "reloadsave")
#: Close the game without ``Game.close``.
EXIT_COMMANDS = ("exit", "quit")

_WORD_RE = re.compile(r"[^\w.]*([\w.]*)")
# Unicode categories never typed: control, format, line and paragraph separators.
_NOT_TYPED = {"Cc", "Cf", "Zl", "Zp"}


def can_be_typed(command: str) -> bool:
    """Return True if every character of ``command`` can be typed in the console as it is.

    A key message carries one UTF-16 unit, hence the limit at U+FFFF (no emoji).
    """
    return all(ord(ch) <= 0xFFFF and unicodedata.category(ch) not in _NOT_TYPED for ch in command)


def command_word(command: str) -> str:
    """Return the first word of ``command`` in lower case, or ``""``.

    How the console reads punctuation next to a word is not measured ``[?]``, so it is left
    out: ``"save x"`` and ``save=x`` both give ``save``.
    """
    match = _WORD_RE.match(command)
    return match.group(1).casefold() if match else ""


def split_commands(command: str) -> list[str]:
    """Return every command that the console could read in one typed line.

    Whether the console takes ``;`` as a separator is not measured ``[?]``, not even inside
    quotes. So each part is returned as a possible command, without the quotes around it.
    ``effect debug_log = "gold; stress"`` gives ``stress``, which is harmless.
    """
    if ";" not in command:
        return [command.strip()]
    parts = (part.strip(" \t\"'") for part in command.split(";"))
    return [part for part in parts if part]


def types_a_save(command: str) -> bool:
    """Return True if the console could read a command that writes a save in ``command``."""
    return any(command_word(part) in SAVE_COMMANDS for part in split_commands(command))
