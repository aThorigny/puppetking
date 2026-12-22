"""Read a set of named values from a save in one call.

A value is described either by the path given to :meth:`Save.raw
<puppetking.save.Save.raw>`, by the ``("character", id, field)`` shortcut, or by a
function that receives the open save::

    from puppetking import read_values

    read_values("after.ck3", {
        "gold": ("character", "player", "gold"),
        "holder": ("landed_titles", "landed_titles", 4001, "holder"),
        "trait count": lambda save: len(save.character(50001).traits),
    })

This module uses only the Python standard library and pure-Python modules in
:mod:`puppetking`, so it can be imported on any platform.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping, Sequence
from contextlib import ExitStack
from dataclasses import dataclass, fields
from typing import TYPE_CHECKING, Any

from .save_diff import _open_if_path
from .save_errors import SavePathError
from .save_views import Character, _normalize_char_id

if TYPE_CHECKING:
    from .save import Save

__all__ = ["ValueSource", "read_values"]

ValueSource = Sequence[str | int] | Callable[["Save"], Any]
"""How to read one value: a path, a ``("character", ...)`` shortcut, or a function."""

PLAYER = "player"
_CHARACTER = "character"
_CHARACTER_FIELDS: tuple[str, ...] = tuple(f.name for f in fields(Character) if f.name != "raw")


@dataclass(frozen=True, slots=True)
class _Reader:
    """One checked entry of the mapping given to :func:`read_values`."""

    name: str
    path: tuple[str | int, ...] = ()
    function: Callable[[Save], Any] | None = None

    @property
    def is_character(self) -> bool:
        return self.function is None and self.path[0] == _CHARACTER

    @property
    def uses_player(self) -> bool:
        return self.is_character and self.path[1] == PLAYER


def _check_character_path(name: str, path: tuple[str | int, ...]) -> None:
    if len(path) < 2:
        raise ValueError(f"value {name!r}: a character path needs an id or 'player'")
    if path[1] != PLAYER:
        try:
            _normalize_char_id(path[1])
        except ValueError as exc:
            raise ValueError(f"value {name!r}: {exc} (use a number or 'player')") from None
    if len(path) > 2 and path[2] not in _CHARACTER_FIELDS:
        raise ValueError(
            f"value {name!r}: unknown character field {path[2]!r}; "
            f"known fields: {', '.join(_CHARACTER_FIELDS)}. For any other key, give the "
            "full path, for example ('living', <id>, 'alive_data', <key>)"
        )
    if len(path) > 3 and (path[2] != "skills" or len(path) > 4):
        raise ValueError(f"value {name!r}: character field {path[2]!r} has nothing below it")


def _compile(values: Mapping[str, ValueSource]) -> tuple[_Reader, ...]:
    """Check ``values`` without opening any save."""
    if not isinstance(values, Mapping):
        raise TypeError(f"values must be a mapping of names, got {type(values).__name__}")
    if not values:
        raise ValueError("no value to read: give at least one name")
    readers: list[_Reader] = []
    for name, source in values.items():
        if not isinstance(name, str):
            raise TypeError(f"value names must be str, got {type(name).__name__}")
        if not name or name != name.strip() or not name.isprintable():
            raise ValueError(
                f"invalid value name {name!r}: use one line of text without spaces around it"
            )
        if callable(source):
            readers.append(_Reader(name, function=source))
            continue
        if isinstance(source, (str, bytes)) or not isinstance(source, Sequence):
            raise TypeError(
                f"value {name!r} must be a path (a tuple of keys) or a function, "
                f"got {type(source).__name__}"
            )
        path = tuple(source)
        if not path:
            raise ValueError(f"value {name!r} has an empty path")
        for part in path:
            if isinstance(part, bool) or not isinstance(part, (str, int)):
                raise TypeError(
                    f"value {name!r}: path segments must be str or int, "
                    f"got {type(part).__name__}"
                )
        if path[0] == _CHARACTER:
            _check_character_path(name, path)
        readers.append(_Reader(name, path=path))
    return tuple(readers)


def _player_id(save: Save) -> int:
    player_id = save.player_id
    if player_id is None:
        raise SavePathError(
            "this save has no played character (observe mode?): "
            "give a character id instead of 'player'"
        )
    return player_id


class _ValueReader:
    """Read checked values from one open save, parsing each character once."""

    def __init__(self, save: Save, player_id: int | None = None) -> None:
        self._save = save
        self._player_id = player_id
        self._characters: dict[int, Character] = {}

    def read(self, reader: _Reader) -> Any:
        try:
            if reader.function is not None:
                return reader.function(self._save)
            if reader.is_character:
                return self._read_character(reader.path)
            return self._save.raw(*reader.path)
        except Exception as exc:
            exc.add_note(f"while reading the value {reader.name!r}")
            raise

    def _read_character(self, path: tuple[str | int, ...]) -> Any:
        if path[1] == PLAYER:
            if self._player_id is None:
                self._player_id = _player_id(self._save)
            char_id = self._player_id
        else:
            char_id = _normalize_char_id(path[1])[0]
        character = self._characters.get(char_id)
        if character is None:
            character = self._characters[char_id] = self._save.character(char_id)
        if len(path) == 2:
            return {field: getattr(character, field) for field in _CHARACTER_FIELDS}
        value = getattr(character, str(path[2]))
        if len(path) == 3:
            return value
        if path[3] not in value:
            known = ", ".join(value) or "none in this save"
            raise SavePathError(f"character {char_id} has no skill {path[3]!r}; skills: {known}")
        return value[path[3]]


def read_values(
    save: Save | str | os.PathLike[str], values: Mapping[str, ValueSource]
) -> dict[str, Any]:
    """Read several named values from ``save`` and return them in the same order.

    ``save`` is a path (opened, then closed) or an open :class:`Save`. Each entry of
    ``values`` gives a name and where the value comes from:

    - a path, read with :meth:`Save.raw`: ``("living", 50001, "culture")``;
    - ``("character", id, field)``, where ``id`` is a character id or ``"player"`` and
      ``field`` is a field of :class:`Character`; ``("character", id, "skills", name)``
      reads one base skill, and ``("character", id)`` every field as a ``dict``;
    - a function that receives the open :class:`Save` and returns the value.

    All entries are checked before the save is opened. Raises ``TypeError`` or
    ``ValueError`` for an invalid entry, and :class:`SavePathError` when a value is
    not in the save: use a function with ``save.get(..., default=0)`` for a key that
    the game may leave out.
    """
    readers = _compile(values)
    with ExitStack() as stack:
        reader = _ValueReader(_open_if_path(save, stack))
        return {entry.name: reader.read(entry) for entry in readers}
