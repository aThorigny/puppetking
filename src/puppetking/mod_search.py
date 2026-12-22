"""Find the smallest group of mods that reproduces a problem.

This module is pure Python and knows nothing about the game: it asks a function whether a
list of mods has the problem. The method is delta debugging ("ddmin"): halves first, then
smaller and smaller parts, so it also finds problems that need several mods together.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Literal

Outcome = Literal["bad", "good", "unknown"]
Purpose = Literal["all", "none", "search", "confirm", "others"]
Status = Literal["found", "not-reproduced", "without-mods", "unclear", "not-confirmed"]


@dataclass(frozen=True)
class Trial:
    """A list of mods to load, in the original load order.

    ``purpose`` is ``all`` (every mod), ``none`` (only the mods always kept), ``search``,
    ``confirm`` (the group found, once more), or ``others`` (every mod without the group).
    ``suspects`` is the number of mods still in question.
    """

    mods: tuple[str, ...]
    purpose: Purpose
    suspects: int


@dataclass(frozen=True)
class SearchResult:
    """How a search ended.

    ``mods`` is the group that reproduces the problem (``found`` and ``not-confirmed``).
    ``smallest`` is True when removing any mod of the group, with the mods that need it, was
    seen to make the problem go away. ``others`` is the outcome of the full list without the
    group, or None if the group is the full list. ``stopped_by`` is the trial that ended the
    search early.
    """

    status: Status
    mods: tuple[str, ...] = ()
    smallest: bool = False
    others: Outcome | None = None
    stopped_by: Purpose | None = None


def _reach(start: Iterable[str], links: Mapping[str, Iterable[str]]) -> set[str]:
    """``start`` and everything linked to it, directly or not."""
    seen, todo = set(), list(start)
    while todo:
        mod = todo.pop()
        if mod not in seen:
            seen.add(mod)
            todo.extend(links.get(mod, ()))
    return seen


def _split(items: list[str], parts: int) -> list[list[str]]:
    edges = [len(items) * i // parts for i in range(parts + 1)]
    return [items[a:b] for a, b in zip(edges, edges[1:], strict=False)]


def find_smallest_group(
    mods: Iterable[str],
    test: Callable[[Trial], Outcome],
    *,
    requires: Mapping[str, Iterable[str]] | None = None,
    keep: Iterable[str] = (),
) -> SearchResult:
    """Search ``mods`` for the smallest group for which ``test`` answers ``bad``.

    ``requires`` gives, for each mod, the mods it needs: a mod is never tried without them.
    ``keep`` lists mods that stay in every trial. Only ``bad`` narrows the search down:
    ``unknown`` is never held against a mod.

    The full list must be ``bad`` and the list without mods ``good``, or the search stops
    there. The group is tried a second time at the end, then the full list without it.
    """
    order = tuple(dict.fromkeys(mods))
    known = set(order)
    needs = {m: [n for n in (requires or {}).get(m, ()) if n in known] for m in order}
    needed_by: dict[str, list[str]] = {m: [] for m in order}
    for mod, wanted in needs.items():
        for other in wanted:
            needed_by[other].append(mod)
    kept = _reach((m for m in keep if m in known), needs)
    results: dict[frozenset[str], Outcome] = {}
    current = frozenset(order)

    def run(group: Iterable[str], purpose: Purpose, again: bool = False) -> Outcome:
        key = frozenset(group)
        if again or key not in results:
            listed = tuple(m for m in order if m in key)
            results[key] = test(Trial(listed, purpose, len(current - kept)))
        return results[key]

    def without(group: Iterable[str]) -> frozenset[str]:
        return current - _reach(group, needed_by)

    first = run(current, "all")
    if first != "bad":
        return SearchResult("not-reproduced" if first == "good" else "unclear", stopped_by="all")
    empty = run(kept, "none")
    if empty != "good":
        return SearchResult("without-mods" if empty == "bad" else "unclear", stopped_by="none")

    parts = 2
    while True:
        suspects = [m for m in order if m in current and m not in kept]
        if len(suspects) < 2:
            break
        parts = min(parts, len(suspects))
        chunks = _split(suspects, parts)
        smaller = next(
            (
                group
                for group in (frozenset(kept | _reach(chunk, needs)) for chunk in chunks)
                if group < current and run(group, "search") == "bad"
            ),
            None,
        )
        if smaller is not None:
            current, parts = smaller, 2
            continue
        smaller = next(
            (group for group in map(without, chunks) if run(group, "search") == "bad"), None
        )
        if smaller is not None:
            current, parts = smaller, max(parts - 1, 2)
            continue
        if parts == len(suspects):
            break
        parts = min(parts * 2, len(suspects))

    found = tuple(m for m in order if m in current)
    suspects = [m for m in found if m not in kept]
    smallest = all(results.get(without([m])) == "good" for m in suspects)
    if run(current, "confirm", again=True) != "bad":
        return SearchResult("not-confirmed", found, smallest)
    # Leave the mods that the others only need: removing them would remove more mods.
    tops = [m for m in suspects if _reach([m], needed_by) & current <= _reach([m], needs)]
    rest = frozenset(order) - _reach(tops, needed_by)
    others = run(rest, "others") if rest - kept else None
    return SearchResult("found", found, smallest, others)
