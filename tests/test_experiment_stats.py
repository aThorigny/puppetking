"""Tests for the summaries and comparisons of repeated measurements."""

# ruff: noqa: S311  random numbers for statistics, not for security
from __future__ import annotations

import random
from itertools import combinations
from statistics import fmean

import pytest

from puppetking import experiment_stats as stats


def test_summary_of_values() -> None:
    summary = stats.summarise([4.0, 1.0, 10.0, 1.0])
    assert summary == stats.Summary(count=4, mean=4.0, median=2.5, minimum=1.0, maximum=10.0)


def test_summary_of_nothing_invents_no_value() -> None:
    assert stats.summarise([]) == stats.Summary(0, None, None, None, None)


def test_large_shift_is_a_clear_difference() -> None:
    result = stats.compare_groups([10, 11, 12, 13, 14], [110, 111, 112, 113, 114])
    assert result.verdict == stats.CLEAR
    assert result.value == 100
    assert result.low is not None and result.high is not None
    assert 95 < result.low < 100 < result.high < 105


def test_a_drop_is_a_clear_difference_too() -> None:
    result = stats.compare_groups([110, 111, 112, 113, 114], [10, 11, 12, 13, 14])
    assert result.verdict == stats.CLEAR
    assert result.value == -100
    assert result.high is not None and result.high < 0


def test_overlapping_groups_show_no_visible_difference() -> None:
    result = stats.compare_groups([10, 20, 30, 40, 50], [12, 19, 33, 41, 48])
    assert result.verdict == stats.NOT_VISIBLE
    assert result.low is not None and result.high is not None
    assert result.low < 0 < result.high


@pytest.mark.parametrize(("first", "second"), [(4, 4), (4, 20), (20, 4), (1, 1)])
def test_fewer_than_five_values_gives_no_conclusion(first: int, second: int) -> None:
    result = stats.compare_groups([0.0] * first, [100.0] * second)
    assert result == stats.Difference(100.0, None, None, stats.NOT_ENOUGH)


def test_an_empty_group_gives_no_difference() -> None:
    assert stats.compare_groups([], [1, 2, 3, 4, 5]).value is None
    assert stats.compare_groups([1, 2, 3, 4, 5], []).verdict == stats.NOT_ENOUGH


def test_equal_constant_groups_show_no_difference_despite_rounding() -> None:
    result = stats.compare_groups([0.1] * 5, [0.1] * 7)
    assert result.verdict == stats.NOT_VISIBLE
    assert (result.low, result.high) == (0.0, 0.0)


@pytest.mark.parametrize(("first", "second"), [(5, 5), (5, 6)])
def test_interval_matches_a_direct_permutation_test(first: int, second: int) -> None:
    """Shifts just inside the interval are kept by the test, those just outside are not."""
    rng = random.Random(7)
    baseline = [rng.gauss(50, 10) for _ in range(first)]
    other = [rng.gauss(60, 10) for _ in range(second)]

    def rejected(shift: float) -> bool:
        pooled = [*baseline, *(v - shift for v in other)]
        observed = fmean(pooled[first:]) - fmean(pooled[:first])
        above = below = ways = 0
        for chosen in combinations(range(len(pooled)), second):
            rest = [pooled[i] for i in range(len(pooled)) if i not in chosen]
            value = fmean(pooled[i] for i in chosen) - fmean(rest)
            ways += 1
            above += value >= observed - 1e-9
            below += value <= observed + 1e-9
        return min(above, below) / ways <= 0.025

    result = stats.compare_groups(baseline, other)
    assert result.low is not None and result.high is not None
    assert not rejected(result.low + 1e-6)
    assert not rejected(result.high - 1e-6)
    assert rejected(result.low - 1e-6)
    assert rejected(result.high + 1e-6)


def test_large_groups_use_a_fixed_seed() -> None:
    rng = random.Random(3)
    baseline = [rng.gauss(0, 1) for _ in range(15)]
    other = [rng.gauss(3, 1) for _ in range(15)]
    first = stats.compare_groups(baseline, other)
    assert first == stats.compare_groups(baseline, other)
    assert first.verdict == stats.CLEAR


@pytest.mark.parametrize("kind", ["normal", "skewed"])
def test_identical_sources_rarely_look_different(kind: str) -> None:
    """About 5 % of comparisons of the same source are wrong, never many more."""
    rng = random.Random(42)

    def draw() -> float:
        return rng.gauss(100, 15) if kind == "normal" else rng.lognormvariate(0, 1.5)

    tries = 1000
    wrong = sum(
        stats.compare_groups([draw() for _ in range(5)], [draw() for _ in range(5)]).verdict
        == stats.CLEAR
        for _ in range(tries)
    )
    assert 0.02 < wrong / tries < 0.075
