"""Summaries and comparisons of repeated measurements (standard library only).

The difference between two groups is the difference of their means. Its interval
comes from a permutation test: when the groups do not differ, every way of
sharing out the measurements between them is equally likely. The interval keeps
the differences that such a test does not reject. Unlike a percentile bootstrap,
which is too narrow with 5 to 10 measurements per group, it keeps its error rate
with small groups: two groups drawn from the same source give a "clear
difference" at most about 5 times in 100. With many ties (values such as 0 and 1)
it gives fewer, sometimes under 1 in 100, and misses more real differences.

Two groups with the same mean but very different spreads exceed 5 in 100.
Simulations with one group 4 to 100 times more spread, or one group that never
changes, gave 6 to 7 in 100 with 10 values per group, 8 to 12 in 100 with 5,
and 10 to 18 in 100 when one group had fewer values than the other (10 against 8
to 5).

This only holds when the measurements are independent. Copies of one measurement
are not: see :mod:`puppetking.experiment`.
"""

from __future__ import annotations

import math
import random
import statistics
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from itertools import combinations

CONFIDENCE = 0.95
"""Share of the experiments whose interval should contain the real difference."""

MIN_RUNS = 5
"""Below this many measurements in either group, no conclusion is given."""

MAX_EXACT = 20_000
"""Up to this many ways to share out the measurements, all of them are tried."""

DRAWS = 10_000
"""Number of random draws used above ``MAX_EXACT``."""

SEED = 1066
"""Fixed seed of those draws: the same measurements always give the same result."""

CLEAR = "clear difference"
NOT_VISIBLE = "no visible difference"
NOT_ENOUGH = "not enough runs"


@dataclass(frozen=True)
class Summary:
    """Description of one group of measurements. Every value is ``None`` without any."""

    count: int
    mean: float | None
    median: float | None
    minimum: float | None
    maximum: float | None


@dataclass(frozen=True)
class Difference:
    """Mean of a group minus mean of the baseline group.

    ``low`` and ``high`` are ``None`` when no interval can be given.
    """

    value: float | None
    low: float | None
    high: float | None
    verdict: str


def summarise(values: Sequence[float]) -> Summary:
    """Count, mean, median, minimum and maximum of ``values``."""
    if not values:
        return Summary(0, None, None, None, None)
    return Summary(
        count=len(values),
        mean=statistics.fmean(values),
        median=float(statistics.median(values)),
        minimum=float(min(values)),
        maximum=float(max(values)),
    )


def compare_groups(baseline: Sequence[float], other: Sequence[float]) -> Difference:
    """Compare two groups of independent measurements.

    The verdict is ``CLEAR`` when the interval leaves out zero, ``NOT_VISIBLE``
    when it contains zero (a smaller difference may still exist), and
    ``NOT_ENOUGH`` below ``MIN_RUNS`` measurements in either group.
    """
    if not baseline or not other:
        return Difference(None, None, None, NOT_ENOUGH)
    value = statistics.fmean(other) - statistics.fmean(baseline)
    if min(len(baseline), len(other)) < MIN_RUNS:
        return Difference(value, None, None, NOT_ENOUGH)
    low, high = _interval(baseline, other)
    # Rounding errors must not turn an exact zero into a difference.
    tiny = 1e-9 * max(abs(v) for v in (*baseline, *other))
    low = 0.0 if abs(low) <= tiny else low
    high = 0.0 if abs(high) <= tiny else high
    verdict = CLEAR if low > 0 or high < 0 else NOT_VISIBLE
    return Difference(value, low, high, verdict)


def _interval(baseline: Sequence[float], other: Sequence[float]) -> tuple[float, float]:
    """Interval of the shift between two groups, by inverting a permutation test.

    Swapping some measurements between the groups gives a difference of means at
    least as large as the observed one exactly when the shift is at least
    ``mean(measurements that left other) - mean(those that replaced them)``.
    The limits are therefore read directly from the sorted list of these values.
    """
    shifts = sorted(_shifts(baseline, other))
    ways = len(shifts) + 1  # plus the observed way, which always counts as "as large"
    tail = math.floor((1 - CONFIDENCE) / 2 * ways + 1e-9)
    return shifts[tail - 1], shifts[len(shifts) - tail]


def _shifts(baseline: Sequence[float], other: Sequence[float]) -> Iterator[float]:
    pooled = [*baseline, *other]
    first = len(baseline)
    size = len(other)
    total = math.fsum(other)
    for chosen in _ways(len(pooled), size):
        moved = size - sum(1 for i in chosen if i >= first)
        if moved:
            yield (total - math.fsum(pooled[i] for i in chosen)) / moved


def _ways(length: int, size: int) -> Iterator[Sequence[int]]:
    if math.comb(length, size) <= MAX_EXACT:
        yield from combinations(range(length), size)
        return
    rng = random.Random(SEED)  # noqa: S311  statistics, not security
    for _ in range(DRAWS):
        yield rng.sample(range(length), size)


__all__ = [
    "CLEAR",
    "CONFIDENCE",
    "DRAWS",
    "MAX_EXACT",
    "MIN_RUNS",
    "NOT_ENOUGH",
    "NOT_VISIBLE",
    "SEED",
    "Difference",
    "Summary",
    "compare_groups",
    "summarise",
]
