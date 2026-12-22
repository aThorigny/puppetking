"""Offline unit tests for the search of the smallest group of mods."""

from __future__ import annotations

import random

import pytest

from puppetking.mod_search import SearchResult, Trial, find_smallest_group

MODS = [f"m{i}" for i in range(20)]


class Game:
    """Answers trials: ``bad`` when every mod of one of the ``causes`` is loaded."""

    def __init__(self, *causes, unknown=lambda mods: False):
        self.causes = [set(cause) for cause in causes]
        self.unknown = unknown
        self.trials: list[Trial] = []

    def __call__(self, trial: Trial) -> str:
        self.trials.append(trial)
        if self.unknown(set(trial.mods)):
            return "unknown"
        return "bad" if any(cause <= set(trial.mods) for cause in self.causes) else "good"

    @property
    def purposes(self):
        return [trial.purpose for trial in self.trials]


@pytest.mark.parametrize("cause", [["m0"], ["m13"], ["m3", "m17"], ["m1", "m9", "m10"], MODS])
def test_finds_the_cause(cause):
    game = Game(cause)
    result = find_smallest_group(MODS, game)
    others = None if cause == MODS else "good"
    assert result == SearchResult("found", tuple(cause), smallest=True, others=others)
    assert game.purposes[:2] == ["all", "none"]
    assert "confirm" in game.purposes


def test_two_separate_causes_leave_a_problem_in_the_others():
    result = find_smallest_group(MODS, Game(["m2"], ["m15"]))
    assert result.mods == ("m2",)
    assert result.others == "bad"


def test_every_trial_keeps_the_load_order():
    game = Game(["m3", "m17"])
    find_smallest_group(MODS, game)
    assert all(list(t.mods) == sorted(t.mods, key=MODS.index) for t in game.trials)


def test_no_list_is_loaded_twice_except_the_confirmation():
    game = Game(["m3", "m17"])
    find_smallest_group(MODS, game)
    lists = [t.mods for t in game.trials if t.purpose != "confirm"]
    assert len(lists) == len(set(lists))


@pytest.mark.parametrize(
    ("game", "status", "stopped_by", "launches"),
    [
        (Game(), "not-reproduced", "all", 1),
        (Game([]), "without-mods", "none", 2),
        (Game(["m1"], unknown=lambda mods: len(mods) == 20), "unclear", "all", 1),
        (Game(["m1"], unknown=lambda mods: not mods), "unclear", "none", 2),
    ],
)
def test_stops_when_the_search_makes_no_sense(game, status, stopped_by, launches):
    assert find_smallest_group(MODS, game) == SearchResult(status, stopped_by=stopped_by)
    assert len(game.trials) == launches


def test_empty_list_and_only_kept_mods():
    assert find_smallest_group([], Game()).status == "not-reproduced"
    assert find_smallest_group(["a"], Game(["a"]), keep=["a"]).status == "without-mods"


def test_single_mod_needs_three_launches():
    game = Game(["a"])
    assert find_smallest_group(["a"], game) == SearchResult("found", ("a",), smallest=True)
    assert game.purposes == ["all", "none", "confirm"]


def test_unknown_is_never_held_against_a_mod():
    game = Game(["m4"], unknown=lambda mods: "m4" in mods and len(mods) < 5)
    result = find_smallest_group(MODS, game)
    assert result.status == "found"
    assert "m4" in result.mods
    assert len(result.mods) >= 5
    assert result.smallest is False


def test_problem_that_does_not_come_back():
    class Moody(Game):
        def __call__(self, trial):
            outcome = super().__call__(trial)
            return "good" if trial.purpose == "confirm" else outcome

    game = Moody(["m4"])
    result = find_smallest_group(MODS, game)
    assert (result.status, result.mods) == ("not-confirmed", ("m4",))
    assert "others" not in game.purposes


def _closed(mods, requires):
    return all(n in mods for m in mods for n in requires.get(m, ()) if n in MODS)


def test_a_mod_is_never_tried_without_what_it_needs():
    requires = {"m5": ["m1", "gone"], "m1": ["m19"], "m7": ["m8"], "m8": ["m7"]}
    game = Game(["m5"])
    result = find_smallest_group(MODS, game, requires=requires)
    assert result.mods == ("m1", "m5", "m19")
    assert result.others == "good"
    assert all(_closed(t.mods, requires) for t in game.trials)
    others = next(t for t in game.trials if t.purpose == "others")
    assert set(MODS) - set(others.mods) == {"m5"}  # the library itself is not accused


def test_mods_that_need_each_other_are_found_together():
    requires = {"m7": ["m8"], "m8": ["m7"]}
    result = find_smallest_group(MODS, Game(["m7"]), requires=requires)
    assert result == SearchResult("found", ("m7", "m8"), smallest=True, others="good")


def test_kept_mods_are_in_every_trial():
    game = Game(["m2", "m6"])
    result = find_smallest_group(MODS, game, keep=["m2"], requires={"m2": ["m3"]})
    assert result.mods == ("m2", "m3", "m6")
    assert all({"m2", "m3"} <= set(t.mods) for t in game.trials)


def test_random_problems_give_the_smallest_group():
    rng = random.Random(20261222)  # noqa: S311  not used for security
    for _ in range(400):
        size = rng.randint(1, 25)
        mods = [f"m{i}" for i in range(size)]
        causes = [
            rng.sample(mods, rng.randint(1, min(4, size))) for _ in range(rng.randint(1, 3))
        ]
        requires = {
            mod: rng.sample(mods, rng.randint(1, min(2, size)))
            for mod in rng.sample(mods, rng.randint(0, size // 3))
        }
        game = Game(*causes)
        result = find_smallest_group(mods, game, requires=requires)

        assert result.status == "found"
        assert result.smallest
        assert _closed(result.mods, requires)
        assert any(set(cause) <= set(result.mods) for cause in causes)
        for removed in result.mods:
            left, size_before = set(result.mods) - {removed}, None
            while size_before != len(left):  # drop the mods that miss something
                size_before = len(left)
                left = {m for m in left if set(requires.get(m, ())) <= left}
            assert not any(set(cause) <= left for cause in causes)


@pytest.mark.parametrize(("size", "limit"), [(20, 11), (40, 13), (80, 15)])
def test_number_of_launches_for_one_mod(size, limit):
    mods = [f"m{i}" for i in range(size)]
    counts = []
    for mod in mods:
        game = Game([mod])
        find_smallest_group(mods, game)
        counts.append(len(game.trials))
    assert max(counts) <= limit + size.bit_length()
