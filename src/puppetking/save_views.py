"""Typed read-only views over Crusader Kings III save blocks.

This module uses only the Python standard library and pure-Python modules in
:mod:`puppetking`, so it can be imported on any platform without loading
Windows-only code.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

from .paradox_text import Block
from .save_errors import SaveFormatError, SavePathError

if TYPE_CHECKING:
    from .save import Save

__all__ = [
    "Character",
    "find_character_block",
    "trait_names",
]

_MISSING = object()
_EMPTY_SKILLS: Mapping[str, int] = MappingProxyType({})

# Measured base skill order in CK3 1.21.1.1 saves ([T], docs/measured-facts.md).
_SKILL_NAMES: tuple[str, ...] = (
    "diplomacy",
    "martial",
    "stewardship",
    "intrigue",
    "learning",
    "prowess",
)


@dataclass(frozen=True, slots=True)
class _FieldSpec:
    """Mapping from a :class:`Character` attribute to its relative save path."""

    path: tuple[str, ...]
    default: Any
    living_only: bool = False


# Relative paths from a character block in ``living`` or ``dead_unprunable``.
# Copied verbatim in ``docs/api.md``; update here if a game patch moves a key.
_FIELDS: dict[str, _FieldSpec] = {
    "first_name": _FieldSpec(("first_name",), None),
    "birth": _FieldSpec(("birth",), None),
    "death_date": _FieldSpec(("dead_data", "date"), None),
    "dynasty_house": _FieldSpec(("dynasty_house",), None),
    "culture": _FieldSpec(("culture",), None),
    "faith": _FieldSpec(("rite",), None),
    "gold": _FieldSpec(("alive_data", "gold", "value"), 0, living_only=True),
    "prestige": _FieldSpec(("alive_data", "prestige", "currency"), 0, living_only=True),
    "piety": _FieldSpec(("alive_data", "piety", "currency"), 0, living_only=True),
    "stress": _FieldSpec(("alive_data", "stress"), 0, living_only=True),
    "health": _FieldSpec(("alive_data", "health"), None, living_only=True),
    "traits": _FieldSpec(("traits",), ()),
    "skills": _FieldSpec(("skill",), _EMPTY_SKILLS),
}


@dataclass(frozen=True, slots=True)
class Character:
    """Read-only view of a CK3 character from ``living`` or ``dead_unprunable``.

    ``raw`` holds the character's parsed :class:`~puppetking.paradox_text.Block`
    for fields not exposed directly on this view, and is excluded from equality
    comparisons and ``repr()``.
    """

    id: int
    first_name: str | None
    birth: str | None
    alive: bool
    death_date: str | None
    dynasty_house: int | None
    culture: int | None
    faith: int | None
    gold: int | float | None
    prestige: int | float | None
    piety: int | float | None
    stress: int | float | None
    health: int | float | None
    traits: tuple[str, ...]
    skills: Mapping[str, int]
    raw: Block = field(compare=False, repr=False)


def _normalize_char_id(char_id: int | str) -> tuple[int, str]:
    if isinstance(char_id, bool):
        raise TypeError("character id must be int or str, got bool")
    if isinstance(char_id, int):
        return char_id, str(char_id)
    if isinstance(char_id, str):
        try:
            parsed = int(char_id)
        except ValueError as exc:
            raise ValueError(f"invalid character id: {char_id!r}") from exc
        if str(parsed) != char_id:
            raise ValueError(f"invalid character id: {char_id!r}")
        return parsed, char_id
    raise TypeError(f"character id must be int or str, got {type(char_id).__name__}")


def find_character_block(save: Save, char_id: int | str) -> tuple[str, Block]:
    """Locate ``char_id`` in ``save`` and return ``(section, block)``.

    Checks ``living`` first, then ``dead_unprunable``, returning either
    ``"living"`` or ``"dead_unprunable"`` paired with the character's parsed
    :class:`~puppetking.paradox_text.Block`. Only the top-level block,
    ``living`` (and ``dead_unprunable`` when not found in ``living``), and the
    character's own block are read.

    Raises :class:`SavePathError` if ``char_id`` is absent from both sections,
    :class:`SaveFormatError` if the entry is not a block or the save is
    malformed, :class:`TypeError` if ``char_id`` is not an ``int`` or ``str``,
    or :class:`ValueError` if a ``str`` id is not a valid integer.
    """
    char_id_int, key = _normalize_char_id(char_id)
    for section in ("living", "dead_unprunable"):
        try:
            block = save.raw(section, key)
        except SavePathError:
            continue
        if not isinstance(block, Block):
            raise SaveFormatError(
                f"character entry {section} > {key} is not a block "
                f"(got {type(block).__name__})"
            )
        return section, block
    raise SavePathError(
        f"character {char_id_int} does not exist or was pruned by the game"
    )


def trait_names(indexes: Iterable[int], lookup: Sequence[str]) -> tuple[str, ...]:
    """Resolve 0-based trait ``indexes`` against a save's ``traits_lookup`` table.

    Returns trait names in the order of ``indexes``. Raises
    :class:`SaveFormatError` (never :class:`IndexError`) if any index is not an
    integer, is negative, or falls outside ``lookup``, or if a referenced entry
    in ``lookup`` is not a string.
    """
    lookup_len = len(lookup)
    names: list[str] = []
    for idx in indexes:
        if isinstance(idx, bool) or not isinstance(idx, int):
            raise SaveFormatError(
                f"trait index must be an integer, got {type(idx).__name__} ({idx!r})"
            )
        if idx < 0 or idx >= lookup_len:
            raise SaveFormatError(
                f"trait index {idx} out of range for traits_lookup (length {lookup_len})"
            )
        name = lookup[idx]
        if not isinstance(name, str):
            raise SaveFormatError(
                f"traits_lookup entry at index {idx} must be a string, "
                f"got {type(name).__name__}"
            )
        names.append(name)
    return tuple(names)


def _is_empty_block(value: Any) -> bool:
    return isinstance(value, Block) and len(value) == 0 and not value.extra


def _walk_block(block: Block, path: tuple[str, ...]) -> Any:
    current: Any = block
    for segment in path:
        if not isinstance(current, Block):
            return _MISSING
        current = current.get(segment, _MISSING)
        if current is _MISSING:
            return _MISSING
    return current


def _extract_field(block: Block, name: str, *, alive: bool) -> Any:
    spec = _FIELDS[name]
    if spec.living_only and not alive:
        return None
    if name == "death_date" and alive:
        return None
    value = _walk_block(block, spec.path)
    if value is _MISSING:
        return spec.default
    return value


def _as_opt_str(value: Any, name: str) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    raise SaveFormatError(
        f"character field {name!r} must be a string, got {type(value).__name__}"
    )


def _as_opt_int(value: Any, name: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    raise SaveFormatError(
        f"character field {name!r} must be an integer, got {type(value).__name__}"
    )


def _as_opt_number(value: Any, name: str) -> int | float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value
    raise SaveFormatError(
        f"character field {name!r} must be a number, got {type(value).__name__}"
    )


def _read_traits_lookup(save: Save) -> Sequence[str]:
    try:
        raw_lookup = save.raw("traits_lookup")
    except SavePathError as exc:
        raise SaveFormatError(
            "missing 'traits_lookup' in save; cannot resolve trait indexes"
        ) from exc
    if _is_empty_block(raw_lookup):
        return ()
    if not isinstance(raw_lookup, list):
        raise SaveFormatError(
            f"'traits_lookup' must be a list of trait names, got {type(raw_lookup).__name__}"
        )
    return raw_lookup


def _resolve_traits(save: Save, raw_traits: Any) -> tuple[str, ...]:
    if raw_traits == () or _is_empty_block(raw_traits):
        return ()
    if not isinstance(raw_traits, list):
        raise SaveFormatError(
            f"character field 'traits' must be a list of integers, "
            f"got {type(raw_traits).__name__}"
        )
    if not raw_traits:
        return ()
    lookup = _read_traits_lookup(save)
    return trait_names(raw_traits, lookup)


def _parse_skills(raw_skills: Any) -> Mapping[str, int]:
    if raw_skills is _EMPTY_SKILLS or _is_empty_block(raw_skills):
        return _EMPTY_SKILLS
    if not isinstance(raw_skills, list):
        raise SaveFormatError(
            f"character field 'skill' must be a list of {len(_SKILL_NAMES)} integers, "
            f"got {type(raw_skills).__name__}"
        )
    if len(raw_skills) != len(_SKILL_NAMES):
        raise SaveFormatError(
            f"character field 'skill' must have {len(_SKILL_NAMES)} values, "
            f"got {len(raw_skills)}"
        )
    skills: dict[str, int] = {}
    for skill_name, value in zip(_SKILL_NAMES, raw_skills, strict=True):
        if isinstance(value, bool) or not isinstance(value, int):
            raise SaveFormatError(
                f"character skill {skill_name!r} must be an integer, "
                f"got {type(value).__name__}"
            )
        skills[skill_name] = value
    return MappingProxyType(skills)


def _read_character(save: Save, char_id: int | str) -> Character:
    """Build a :class:`Character` view for ``char_id`` from ``save``."""
    char_id_int, _ = _normalize_char_id(char_id)
    section, block = find_character_block(save, char_id_int)
    alive = section == "living"

    return Character(
        id=char_id_int,
        first_name=_as_opt_str(_extract_field(block, "first_name", alive=alive), "first_name"),
        birth=_as_opt_str(_extract_field(block, "birth", alive=alive), "birth"),
        alive=alive,
        death_date=_as_opt_str(_extract_field(block, "death_date", alive=alive), "death_date"),
        dynasty_house=_as_opt_int(
            _extract_field(block, "dynasty_house", alive=alive), "dynasty_house"
        ),
        culture=_as_opt_int(_extract_field(block, "culture", alive=alive), "culture"),
        faith=_as_opt_int(_extract_field(block, "faith", alive=alive), "faith"),
        gold=_as_opt_number(_extract_field(block, "gold", alive=alive), "gold"),
        prestige=_as_opt_number(_extract_field(block, "prestige", alive=alive), "prestige"),
        piety=_as_opt_number(_extract_field(block, "piety", alive=alive), "piety"),
        stress=_as_opt_number(_extract_field(block, "stress", alive=alive), "stress"),
        health=_as_opt_number(_extract_field(block, "health", alive=alive), "health"),
        traits=_resolve_traits(save, _extract_field(block, "traits", alive=alive)),
        skills=_parse_skills(_extract_field(block, "skills", alive=alive)),
        raw=block,
    )
