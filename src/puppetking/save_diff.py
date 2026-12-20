"""Compare a scoped block across two Crusader Kings III saves.

This module uses only the Python standard library and pure-Python modules in
:mod:`puppetking`, so it can be imported on any platform without loading
Windows-only code.
"""

from __future__ import annotations

import math
import os
from collections import Counter
from collections.abc import Iterable, Sequence
from contextlib import ExitStack
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from .paradox_text import Block, Op, Tagged
from .save_errors import SaveFormatError, SavePathError
from .save_views import (
    _is_empty_block,
    _normalize_char_id,
    _read_traits_lookup,
    find_character_block,
    trait_names,
)

if TYPE_CHECKING:
    from .save import Save

__all__ = [
    "Change",
    "SaveDiff",
]

_FLOAT_TOL = 1e-9
_MAX_REPR = 80


def _short_repr(value: object, limit: int = _MAX_REPR) -> str:
    text = repr(value)
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


@dataclass(frozen=True, slots=True)
class Change:
    """One difference found between two save values at ``path``."""

    path: tuple[str | int, ...]
    kind: Literal["added", "removed", "changed"]
    before: Any
    after: Any

    def __str__(self) -> str:
        joined = ".".join(str(part) for part in self.path)
        if self.kind == "added":
            return f"{joined}: added {_short_repr(self.after)}"
        if self.kind == "removed":
            return f"{joined}: removed {_short_repr(self.before)}"
        return f"{joined}: {_short_repr(self.before)} -> {_short_repr(self.after)}"


class SaveDiff(list[Change]):
    """Ordered list of :class:`Change` entries returned by :meth:`Save.diff`.

    ``truncated`` is the number of additional changes not kept because
    ``max_changes`` was reached.
    """

    def __init__(
        self,
        changes: Iterable[Change] = (),
        *,
        truncated: int = 0,
    ) -> None:
        super().__init__(changes)
        self.truncated: int = truncated

    def __str__(self) -> str:
        if not self and self.truncated == 0:
            return "no change"
        lines = [str(change) for change in self]
        if self.truncated > 0:
            lines.append(f"… and {self.truncated} more changes")
        return "\n".join(lines)

    def __repr__(self) -> str:
        return f"SaveDiff({super().__repr__()}, truncated={self.truncated})"


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_plain(value: Any) -> bool:
    return value is None or isinstance(value, (bool, int, float, str))




def _scalars_equal(a: Any, b: Any) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if isinstance(a, int) and isinstance(b, int):
        return a == b
    if _is_number(a) and _is_number(b):
        return math.isclose(a, b, rel_tol=0.0, abs_tol=_FLOAT_TOL)
    return type(a) is type(b) and a == b


def _tagged_values_equal(a: Any, b: Any) -> bool:
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(
            _tagged_values_equal(x, y) for x, y in zip(a, b, strict=True)
        )
    if _is_plain(a) and _is_plain(b):
        return _scalars_equal(a, b)
    return type(a) is type(b) and a == b


def _record(change: Change, out: list[Change], limit: int | None) -> int:
    if limit is None or len(out) < limit:
        out.append(change)
    return 1


def _compare_plain_lists(
    a: list[Any],
    b: list[Any],
    path: tuple[str | int, ...],
    out: list[Change],
    limit: int | None,
) -> int:
    count = 0
    has_float = any(isinstance(v, float) for v in a) or any(
        isinstance(v, float) for v in b
    )

    if not has_float:
        ca: Counter[tuple[type[Any], Any]] = Counter((type(v), v) for v in a)
        cb: Counter[tuple[type[Any], Any]] = Counter((type(v), v) for v in b)
        for (_, val), n in (cb - ca).items():
            for _ in range(n):
                count += _record(Change(path, "added", None, val), out, limit)
        for (_, val), n in (ca - cb).items():
            for _ in range(n):
                count += _record(Change(path, "removed", val, None), out, limit)
        return count

    other_a: Counter[tuple[type[Any], Any]] = Counter(
        (type(v), v) for v in a if not _is_number(v)
    )
    other_b: Counter[tuple[type[Any], Any]] = Counter(
        (type(v), v) for v in b if not _is_number(v)
    )
    for (_, val), n in (other_b - other_a).items():
        for _ in range(n):
            count += _record(Change(path, "added", None, val), out, limit)
    for (_, val), n in (other_a - other_b).items():
        for _ in range(n):
            count += _record(Change(path, "removed", val, None), out, limit)

    nums_a: list[int | float] = []
    nums_b: list[int | float] = []
    for v in a:
        if _is_number(v):
            if isinstance(v, float) and math.isnan(v):
                count += _record(Change(path, "removed", v, None), out, limit)
            else:
                nums_a.append(v)
    for v in b:
        if _is_number(v):
            if isinstance(v, float) and math.isnan(v):
                count += _record(Change(path, "added", None, v), out, limit)
            else:
                nums_b.append(v)

    num_ca: Counter[int | float] = Counter(nums_a)
    num_cb: Counter[int | float] = Counter(nums_b)
    rem_a = sorted((num_ca - num_cb).elements())
    rem_b = sorted((num_cb - num_ca).elements())

    ia = 0
    ib = 0
    while ia < len(rem_a) and ib < len(rem_b):
        va = rem_a[ia]
        vb = rem_b[ib]
        if _scalars_equal(va, vb):
            ia += 1
            ib += 1
        elif va < vb:
            count += _record(Change(path, "removed", va, None), out, limit)
            ia += 1
        else:
            count += _record(Change(path, "added", None, vb), out, limit)
            ib += 1
    while ia < len(rem_a):
        count += _record(Change(path, "removed", rem_a[ia], None), out, limit)
        ia += 1
    while ib < len(rem_b):
        count += _record(Change(path, "added", None, rem_b[ib]), out, limit)
        ib += 1

    return count


def _compare_lists(
    a: list[Any],
    b: list[Any],
    path: tuple[str | int, ...],
    out: list[Change],
    limit: int | None,
) -> int:
    if all(_is_plain(v) for v in a) and all(_is_plain(v) for v in b):
        return _compare_plain_lists(a, b, path, out, limit)

    count = 0
    shared = min(len(a), len(b))
    for idx in range(shared):
        count += _compare(a[idx], b[idx], (*path, idx), out, limit)
    for idx in range(shared, len(b)):
        count += _record(Change((*path, idx), "added", None, b[idx]), out, limit)
    for idx in range(shared, len(a)):
        count += _record(Change((*path, idx), "removed", a[idx], None), out, limit)
    return count


def _compare_blocks(
    a: Block,
    b: Block,
    path: tuple[str | int, ...],
    out: list[Change],
    limit: int | None,
) -> int:
    count = 0
    all_keys = dict.fromkeys((*a.keys(), *b.keys()))
    for key in all_keys:
        vals_a = a.get_all(key)
        vals_b = b.get_all(key)
        na = len(vals_a)
        nb = len(vals_b)

        if na == 0:
            if nb == 1:
                count += _record(
                    Change((*path, key), "added", None, vals_b[0]), out, limit
                )
            else:
                for idx, val in enumerate(vals_b):
                    count += _record(
                        Change((*path, key, idx), "added", None, val), out, limit
                    )
        elif nb == 0:
            if na == 1:
                count += _record(
                    Change((*path, key), "removed", vals_a[0], None), out, limit
                )
            else:
                for idx, val in enumerate(vals_a):
                    count += _record(
                        Change((*path, key, idx), "removed", val, None), out, limit
                    )
        elif na == 1 and nb == 1:
            count += _compare(vals_a[0], vals_b[0], (*path, key), out, limit)
        else:
            shared = min(na, nb)
            for idx in range(shared):
                count += _compare(
                    vals_a[idx], vals_b[idx], (*path, key, idx), out, limit
                )
            for idx in range(shared, nb):
                count += _record(
                    Change((*path, key, idx), "added", None, vals_b[idx]), out, limit
                )
            for idx in range(shared, na):
                count += _record(
                    Change((*path, key, idx), "removed", vals_a[idx], None), out, limit
                )

    if a.extra or b.extra:
        count += _compare_lists(a.extra, b.extra, (*path, "extra"), out, limit)

    return count


def _compare(
    a: Any,
    b: Any,
    path: tuple[str | int, ...],
    out: list[Change],
    limit: int | None = None,
) -> int:
    """Recursively compare two parsed Paradox values and record changes in ``out``.

    Returns the total number of changes found (which may exceed ``limit`` when
    ``limit`` is not ``None``).
    """
    if _is_empty_block(a) and isinstance(b, list):
        return _compare_lists([], b, path, out, limit)
    if isinstance(a, list) and _is_empty_block(b):
        return _compare_lists(a, [], path, out, limit)
    if isinstance(a, Block) and isinstance(b, Block):
        return _compare_blocks(a, b, path, out, limit)
    if isinstance(a, list) and isinstance(b, list):
        return _compare_lists(a, b, path, out, limit)
    if isinstance(a, Tagged) and isinstance(b, Tagged):
        if a.tag != b.tag:
            return _record(Change(path, "changed", a, b), out, limit)
        if isinstance(a.value, Block) and isinstance(b.value, Block):
            return _compare_blocks(a.value, b.value, path, out, limit)
        if _tagged_values_equal(a.value, b.value):
            return 0
        return _record(Change(path, "changed", a, b), out, limit)
    if isinstance(a, Op) and isinstance(b, Op):
        if a.op != b.op:
            return _record(Change(path, "changed", a, b), out, limit)
        if isinstance(a.value, Block) and isinstance(b.value, Block):
            return _compare_blocks(a.value, b.value, path, out, limit)
        probe: list[Change] = []
        if _compare(a.value, b.value, path, probe, 1) == 0:
            return 0
        return _record(Change(path, "changed", a, b), out, limit)
    if _is_plain(a) and _is_plain(b):
        if _scalars_equal(a, b):
            return 0
        return _record(Change(path, "changed", a, b), out, limit)
    return _record(Change(path, "changed", a, b), out, limit)


def _path_sort_key(path: tuple[str | int, ...]) -> tuple[tuple[int, int | str], ...]:
    return tuple((0, part) if isinstance(part, int) else (1, part) for part in path)


def _change_sort_key(
    change: Change,
) -> tuple[tuple[tuple[int, int | str], ...], str, str, str]:
    return (
        _path_sort_key(change.path),
        change.kind,
        repr(change.before),
        repr(change.after),
    )


def _validate_scope(scope: Any) -> tuple[str | int, ...]:
    if isinstance(scope, (str, bytes)) or not isinstance(scope, Sequence):
        raise TypeError(
            f"scope must be a tuple of path segments, got {type(scope).__name__}"
        )
    result = tuple(scope)
    if not result:
        raise TypeError("scope must contain at least one segment")
    for part in result:
        if isinstance(part, bool) or not isinstance(part, (str, int)):
            raise TypeError(
                f"scope segments must be str or int, got {type(part).__name__}"
            )
    return result


def _validate_max_changes(max_changes: Any) -> int:
    if isinstance(max_changes, bool) or not isinstance(max_changes, int):
        raise TypeError(
            f"max_changes must be an integer, got {type(max_changes).__name__}"
        )
    if max_changes < 0:
        raise ValueError(f"max_changes must be >= 0, got {max_changes}")
    return max_changes






def _resolve_character_traits(save: Save, block: Block) -> tuple[bool, list[str]]:
    if "traits" not in block:
        return False, []
    raw_traits = block["traits"]
    if _is_empty_block(raw_traits):
        return True, []
    if not isinstance(raw_traits, list):
        raise SaveFormatError(
            f"character field 'traits' must be a list of integers, "
            f"got {type(raw_traits).__name__}"
        )
    if not raw_traits:
        return True, []
    lookup = _read_traits_lookup(save)
    return True, list(trait_names(raw_traits, lookup))


def _without_key(block: Block, excluded: str) -> Block:
    if excluded not in block:
        return block
    return Block([(k, v) for k, v in block.items() if k != excluded], block.extra)


def _block_with_resolved_traits(save: Save, block: Block) -> Block:
    has_traits, names = _resolve_character_traits(save, block)
    if not has_traits:
        return block
    return Block(
        [(k, names if k == "traits" else v) for k, v in block.items()],
        block.extra,
    )


def _find_character_optional(
    save: Save, char_id: int
) -> tuple[bool, str | None, Block | None, SavePathError | None]:
    try:
        section, block = find_character_block(save, char_id)
    except SavePathError as exc:
        return False, None, None, exc
    return True, section, block, None


def _diff_character(
    save_a: Save,
    save_b: Save,
    char_id: int,
    out: list[Change],
) -> None:
    prefix: tuple[str | int, ...] = ("character", char_id)

    found_a, section_a, block_a, err_a = _find_character_optional(save_a, char_id)
    found_b, section_b, block_b, _ = _find_character_optional(save_b, char_id)

    if not found_a and not found_b:
        if err_a is not None:
            raise err_a
        raise SavePathError(
            f"character {char_id} does not exist or was pruned by the game"
        )
    if not found_a and block_b is not None:
        out.append(
            Change(prefix, "added", None, _block_with_resolved_traits(save_b, block_b))
        )
        return
    if not found_b and block_a is not None:
        out.append(
            Change(prefix, "removed", _block_with_resolved_traits(save_a, block_a), None)
        )
        return

    if block_a is None or block_b is None:  # pragma: no cover
        return

    alive_a = section_a == "living"
    alive_b = section_b == "living"
    if alive_a != alive_b:
        out.append(Change((*prefix, "alive"), "changed", alive_a, alive_b))

    has_traits_a, traits_a = _resolve_character_traits(save_a, block_a)
    has_traits_b, traits_b = _resolve_character_traits(save_b, block_b)

    _compare(
        _without_key(block_a, "traits"),
        _without_key(block_b, "traits"),
        prefix,
        out,
        None,
    )
    if has_traits_a or has_traits_b:
        _compare(traits_a, traits_b, (*prefix, "traits"), out, None)


def _read_scope_optional(
    save: Save, scope: tuple[str | int, ...]
) -> tuple[bool, Any, SavePathError | None]:
    try:
        return True, save.raw(*scope), None
    except SavePathError as exc:
        if save.has(*scope):
            raise
        return False, None, exc


def _diff_general(
    save_a: Save,
    save_b: Save,
    scope: tuple[str | int, ...],
    out: list[Change],
) -> None:
    found_a, val_a, err_a = _read_scope_optional(save_a, scope)
    found_b, val_b, _ = _read_scope_optional(save_b, scope)

    if not found_a and not found_b:
        if err_a is not None:
            raise err_a
        raise SavePathError(f"scope not found in either save: {scope!r}")
    if not found_a:
        out.append(Change(scope, "added", None, val_b))
        return
    if not found_b:
        out.append(Change(scope, "removed", val_a, None))
        return

    _compare(val_a, val_b, scope, out, None)


def _open_if_path(
    target: Save | str | os.PathLike[str],
    stack: ExitStack,
) -> Save:
    from .save import Save

    if isinstance(target, Save):
        return target
    if isinstance(target, (str, os.PathLike)):
        return stack.enter_context(Save.open(target))
    raise TypeError(f"expected a Save or path, got {type(target).__name__}")


def _diff_saves(
    a: Save | str | os.PathLike[str],
    b: Save | str | os.PathLike[str],
    *,
    scope: Sequence[str | int],
    max_changes: int = 200,
) -> SaveDiff:
    norm_scope = _validate_scope(scope)
    limit = _validate_max_changes(max_changes)
    is_char_scope = len(norm_scope) == 2 and norm_scope[0] == "character"
    char_id = _normalize_char_id(norm_scope[1])[0] if is_char_scope else None

    all_changes: list[Change] = []
    with ExitStack() as stack:
        save_a = _open_if_path(a, stack)
        save_b = _open_if_path(b, stack)
        if char_id is not None:
            _diff_character(save_a, save_b, char_id, all_changes)
        else:
            _diff_general(save_a, save_b, norm_scope, all_changes)

    all_changes.sort(key=_change_sort_key)
    kept = all_changes[:limit]
    truncated = len(all_changes) - len(kept)
    return SaveDiff(kept, truncated=truncated)
