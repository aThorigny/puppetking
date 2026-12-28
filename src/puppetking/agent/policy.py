"""Limits of an agent session, fixed by the person who starts the server.

Nothing in this module can be changed by a tool call: the agent only sees the result of
each check. Pure Python: importing this module imports no Windows-only module.
"""

from __future__ import annotations

import fnmatch
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from ..console_key import DEFAULT_CONSOLE_SCANCODE, check_console_scancode
from ..console_rules import EXIT_COMMANDS, LOAD_COMMANDS, SAVE_COMMANDS
from ..game_queue import DEFAULT_WAIT


class PolicyError(ValueError):
    """Raised when a request goes beyond what the person allowed."""


#: Console commands an agent may send unless the person adds others. ``effect``, ``run``,
#: ``observe`` and ``AI.Enabled`` are measured in ``docs/measured-facts.md``. ``play`` works,
#: ``event`` gives no reply, and the syntax of ``trigger`` is not known (one session).
DEFAULT_COMMANDS = ("AI.Enabled", "effect", "event", "observe", "play", "run", "trigger")

#: Commands that stay refused even with ``--allow-command``, and what to do instead.
FORBIDDEN_COMMANDS = {
    **dict.fromkeys(SAVE_COMMANDS, "it could overwrite a player save; use the save_game tool"),
    "tick_day": "the in-game date would no longer be tracked; use the advance_days tool",
    **dict.fromkeys(LOAD_COMMANDS, "a session only plays the save it was launched with"),
    "reload": "a session only plays the save it was launched with",
    **dict.fromkeys(EXIT_COMMANDS, "use the close_game tool, which restores the player's files"),
}

MAX_COMMAND_LENGTH = 500
_COMMAND_WORD_RE = re.compile(r"[A-Za-z0-9_.]+")
_RUN_FILE_RE = re.compile(r"[A-Za-z0-9_\-]+(?:\.[A-Za-z0-9_\-]+)*\.txt")
_SAVE_NAME_RE = re.compile(r"[A-Za-z0-9_\-]{1,64}")
_NOT_IN_SAVE_NAME = re.compile(r'[/\\:"\x00-\x1f]|\.\.')
# Device names that Windows resolves in any folder, whatever the extension.
_WINDOWS_DEVICES = re.compile(r"(?:con|prn|aux|nul|com[0-9]|lpt[0-9])", re.IGNORECASE)


def _is_save_name(name: str) -> bool:
    """Return True if ``name`` can only be a file directly inside ``save games``."""
    return bool(name.strip()) and _NOT_IN_SAVE_NAME.search(name) is None


@dataclass(frozen=True, slots=True)
class Policy:
    """What the agent may do. Built once from the command line, then read-only.

    ``saves`` holds names or patterns (``PK_*``) of the saves the agent may start from and
    read. ``mods`` are the only mods that can be enabled. ``mouse`` stays
    ``"keyboard_only"`` unless the person lends the mouse.
    """

    output: Path
    saves: tuple[str, ...]
    mods: tuple[str, ...] = ()
    commands: tuple[str, ...] = DEFAULT_COMMANDS
    game_options: tuple[str, ...] = ()
    mouse: str = "keyboard_only"
    max_days: int = 365
    max_session_minutes: float = 120
    idle_minutes: float = 15
    max_saves: int = 20
    call_seconds: float = 40
    wait_minutes: float = DEFAULT_WAIT / 60
    console_scancode: int = DEFAULT_CONSOLE_SCANCODE
    user_dir: Path | None = None
    _commands: frozenset[str] = field(init=False, repr=False)

    def __post_init__(self) -> None:
        if not self.saves:
            raise PolicyError("allow at least one save, for example --save MyTest_1066_09_15")
        for pattern in self.saves:
            if not _is_save_name(pattern):
                raise PolicyError(
                    f"not a save name: {pattern!r} (name inside 'save games', without a folder)"
                )
        for label, value in (
            ("max days", self.max_days),
            ("max saves", self.max_saves),
            ("session minutes", self.max_session_minutes),
            ("idle minutes", self.idle_minutes),
            ("call seconds", self.call_seconds),
        ):
            if not 0 < value < float("inf"):
                raise PolicyError(f"{label} must be a number above 0")
        if not 0 <= self.wait_minutes < float("inf"):
            raise PolicyError("wait minutes must be a number, 0 or more")
        try:
            check_console_scancode(self.console_scancode)
        except ValueError as exc:
            raise PolicyError(str(exc)) from None
        names = set()
        for command in self.commands:
            if not _COMMAND_WORD_RE.fullmatch(command):
                raise PolicyError(f"not a console command name: {command!r} (first word only)")
            reason = FORBIDDEN_COMMANDS.get(command.casefold())
            if reason is not None:
                raise PolicyError(f"the command {command!r} cannot be allowed: {reason}")
            names.add(command.casefold())
        object.__setattr__(self, "output", Path(self.output).resolve())
        if self.user_dir is not None:
            object.__setattr__(self, "user_dir", Path(self.user_dir).absolute())
        object.__setattr__(self, "_commands", frozenset(names))

    @property
    def mouse_allowed(self) -> bool:
        return self.mouse != "keyboard_only"

    def allows_save(self, name: str) -> bool:
        """Return True if ``name`` (without ``.ck3``) matches one of the allowed saves.

        A name with a folder never matches, whatever the patterns.
        """
        if not _is_save_name(name):
            return False
        folded = name.casefold()
        return any(fnmatch.fnmatchcase(folded, pattern.casefold()) for pattern in self.saves)

    def check_command(self, command: str) -> str:
        """Return ``command`` stripped, or raise :class:`PolicyError` if it is refused."""
        text = command.strip()
        if not text:
            raise PolicyError("the command is empty")
        if len(text) > MAX_COMMAND_LENGTH:
            raise PolicyError(f"the command is longer than {MAX_COMMAND_LENGTH} characters")
        # The console types one UTF-16 unit per character, hence the limit at U+FFFF.
        if any(not ch.isprintable() or ord(ch) > 0xFFFF for ch in text):
            raise PolicyError("the command must be one line of printable characters")
        if ";" in text:
            raise PolicyError("send one command at a time, without ';'")
        word, *rest = text.split(" ", 1)
        folded = word.casefold()
        if folded in FORBIDDEN_COMMANDS:
            raise PolicyError(f"the command {word!r} is refused: {FORBIDDEN_COMMANDS[folded]}")
        if folded not in self._commands:
            raise PolicyError(
                f"the command {word[:40]!r} is not allowed "
                f"(allowed: {', '.join(sorted(self.commands, key=str.casefold))}); only the "
                "person who starts the server can add one, with --allow-command"
            )
        if folded == "run" and not _RUN_FILE_RE.fullmatch(rest[0].strip() if rest else ""):
            raise PolicyError(
                "expected 'run <file>.txt', a file directly inside the 'run' folder "
                "of the CK3 user directory"
            )
        return text

    def check_days(self, days: int) -> int:
        """Return ``days``, or raise if it is outside the limit of one advance."""
        if not 1 <= days <= self.max_days:
            raise PolicyError(f"days must be between 1 and {self.max_days} for one call")
        return days

    def check_save_name(self, name: str) -> str:
        """Return ``name`` if it is safe as the name of a new save."""
        if not _SAVE_NAME_RE.fullmatch(name) or _WINDOWS_DEVICES.fullmatch(name):
            raise PolicyError(
                "a save name holds 1 to 64 letters, digits, '_' or '-', "
                "and is not a Windows device name"
            )
        if re.match(r"autosave|last_save", name, re.IGNORECASE):
            raise PolicyError("names starting with 'autosave' or 'last_save' belong to the game")
        return name

    def check_mods(self, mods: Iterable[str] | None) -> tuple[str, ...]:
        """Return the mods to enable: all the allowed ones when ``mods`` is None."""
        if mods is None:
            return self.mods
        chosen = tuple(dict.fromkeys(mods))
        for mod in chosen:
            if mod not in self.mods:
                allowed = ", ".join(self.mods) or "none"
                raise PolicyError(f"the mod {mod[:80]!r} is not allowed (allowed: {allowed})")
        return chosen
