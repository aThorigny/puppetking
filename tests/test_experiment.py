"""Tests for repeated runs from one save (fake game, no CK3)."""

from __future__ import annotations

import csv
import json
import random
import subprocess
import sys
from pathlib import Path

import pytest
from experiment_game import START, FakeGame, Refused, give, read_gold

from puppetking import experiment as exp
from puppetking.experiment_stats import CLEAR, NOT_ENOUGH, NOT_VISIBLE


@pytest.fixture
def lines() -> list[str]:
    return []


@pytest.fixture
def run(tmp_path: Path, lines: list[str]):
    def _run(game: FakeGame, arms=None, measure=read_gold, **options):
        options = {"days": 30, "repeat": 6, "path": tmp_path / "e.jsonl", **options}
        arms = {"control": None, "gift": give(500)} if arms is None else arms
        return exp.compare(game, arms, measure, printer=lines.append, **options)

    return _run


def test_a_strong_effect_is_a_clear_difference(tmp_path, run) -> None:
    result = run(FakeGame(tmp_path))
    (comparison,) = result.comparisons()
    assert (comparison.measure, comparison.arm, comparison.baseline) == ("gold", "gift", "control")
    assert comparison.verdict == CLEAR
    assert comparison.difference.value == pytest.approx(500, abs=20)
    assert result.summary("control", "gold").count == 6
    assert result.stopped is None


def test_no_effect_shows_no_visible_difference(tmp_path, run) -> None:
    result = run(FakeGame(tmp_path), {"control": None, "same": give(0)}, repeat=8)
    assert result.comparisons()[0].verdict == NOT_VISIBLE
    assert "does not mean" in str(result)


def test_few_runs_give_no_conclusion(tmp_path, run) -> None:
    result = run(FakeGame(tmp_path), repeat=1)
    assert result.comparisons()[0].verdict == NOT_ENOUGH
    assert "not enough runs" in str(result)


def test_every_run_starts_with_a_reload_and_arms_take_turns(tmp_path, run) -> None:
    game = FakeGame(tmp_path)
    result = run(game, {"A": None, "B": None}, repeat=4)
    assert "".join(r.arm for r in result.runs) == "ABBABAAB"
    assert game.calls == ["reload", "advance 30"] * 8
    assert game.steps[:2] == ["A, round 1", "B, round 1"]


def test_three_arms_use_every_position_equally() -> None:
    orders = [exp._order(["A", "B", "C"], r) for r in range(6)]
    assert all(sorted(order) == ["A", "B", "C"] for order in orders)
    for position in range(3):
        assert sorted(order[position] for order in orders) == ["A", "A", "B", "B", "C", "C"]


@pytest.mark.parametrize(
    ("days", "call"), [(10, "wait 10"), (1, "wait 1"), (11, "advance 11"), (0, None)]
)
def test_short_advances_are_checked_too(tmp_path, run, days, call) -> None:
    game = FakeGame(tmp_path)
    result = run(game, {"only": None}, repeat=1, days=days)
    assert game.calls == ["reload", *([call] if call else [])]
    assert result.runs[0].ok


def test_a_single_arm_is_described_without_comparison(tmp_path, run) -> None:
    result = run(FakeGame(tmp_path), {"only": None})
    assert result.comparisons() == []
    assert "Differences" not in str(result)


def test_a_failed_run_is_kept_counted_and_shown(tmp_path, run) -> None:
    game = FakeGame(tmp_path)
    game.fail_on_reload[3] = RuntimeError(f"no menu, see {tmp_path / 'captures'}\nsecond line")
    result = run(game)
    assert len(result.runs) == 12
    (failed,) = result.failed
    assert (failed.arm, failed.round) == ("gift", 1)
    assert str(tmp_path) not in failed.error and "\n" not in failed.error
    assert result.summary("gift", "gold").count == 5
    text = str(result)
    assert "12 of 12 runs, 1 failed" in text
    assert "- gift, round 2: RuntimeError: no menu" in text
    assert "may be biased" in text


def test_three_failures_in_a_row_stop_the_experiment(tmp_path, run, lines) -> None:
    game = FakeGame(tmp_path)
    game.fail_on_reload = {n: RuntimeError("menu") for n in (2, 4, 5, 6)}
    result = run(game)
    assert game.reloads == 6
    assert "3 failed runs in a row" in result.stopped
    assert "Stopped early" in str(result)
    assert lines[-1].startswith("Stopped:")


def test_the_experiment_stops_when_the_game_has_exited(tmp_path, run) -> None:
    game = FakeGame(tmp_path)

    def crash(g: FakeGame) -> None:
        g.exited = True
        raise RuntimeError("the game has exited")

    result = run(game, {"control": None, "crash": crash})
    assert game.reloads == 2
    assert result.stopped == "the game has exited"


def test_an_interrupted_experiment_continues_where_it_stopped(tmp_path, run, lines) -> None:
    first = FakeGame(tmp_path)
    first.fail_on_reload = {2: RuntimeError("menu"), 5: KeyboardInterrupt()}
    with pytest.raises(KeyboardInterrupt):
        run(first)
    assert "continue later" in lines[-1]
    path = tmp_path / "e.jsonl"
    assert len(exp.read_experiment(path).runs) == 4

    second = FakeGame(tmp_path, seed=2)
    result = run(second)
    assert second.reloads == 8, "the failed run is kept, not made again"
    assert len(result.runs) == 12
    assert len(result.failed) == 1
    assert "4 runs already in this file are kept." in lines

    third = FakeGame(tmp_path)
    assert str(run(third)) == str(result)
    assert third.calls == [], "nothing left to do"


def test_a_line_cut_short_by_a_crash_is_ignored(tmp_path, run) -> None:
    path = tmp_path / "e.jsonl"
    run(FakeGame(tmp_path), repeat=1)
    with path.open("a", encoding="utf-8") as stream:
        stream.write('{"type":"run","round":1,"ar')
    assert len(run(FakeGame(tmp_path), repeat=2).runs) == 4
    assert len(exp.read_experiment(path).runs) == 4


@pytest.mark.parametrize(
    "change",
    [{"days": 31}, {"arms": {"control": None, "other": None}}],
)
def test_a_file_of_another_experiment_is_refused(tmp_path, run, change) -> None:
    run(FakeGame(tmp_path), repeat=1)
    before = (tmp_path / "e.jsonl").read_bytes()
    game = FakeGame(tmp_path)
    with pytest.raises(ValueError, match="another experiment"):
        run(game, **change)
    assert game.calls == []
    assert (tmp_path / "e.jsonl").read_bytes() == before


@pytest.mark.parametrize("what", ["ai", "mods", "save"])
def test_another_launch_setup_is_refused(tmp_path, run, what) -> None:
    run(FakeGame(tmp_path), repeat=1)
    game = FakeGame(tmp_path)
    if what == "ai":
        game.process.args = ["ck3.exe"]
    elif what == "mods":
        game._mods_hash = "abc"
    else:
        game.save_name = "Other"
    with pytest.raises(ValueError, match=f"{what} was"):
        run(game)


def test_missing_values_are_counted_and_reported(tmp_path, run) -> None:
    def measure(game: FakeGame) -> dict[str, object]:
        return {"alive": game.reloads != 1, "stress": None if game.reloads < 3 else 5}

    result = run(FakeGame(tmp_path), measure=measure)
    assert result.values("control", "alive") == [0.0, 1.0, 1.0, 1.0, 1.0, 1.0]
    assert result.missing("control", "stress") == 1
    assert result.summary("control", "stress").count == 5
    assert "`stress` had no value in some runs (1 in `control`, 1 in `gift`)" in str(result)


@pytest.mark.parametrize("bad", [None, {}, {"gold": "12"}, {"gold": float("nan")}, {"": 1}])
def test_unusable_measures_are_failed_runs(tmp_path, run, bad) -> None:
    result = run(FakeGame(tmp_path), measure=lambda game: bad)
    assert len(result.failed) == 3
    assert result.stopped is not None
    assert result.measures == ()
    assert "Failed runs" in str(result)


def test_an_arm_that_moves_the_date_fails(tmp_path, run) -> None:
    result = run(FakeGame(tmp_path), {"control": None, "late": lambda g: g.advance(1)}, repeat=2)
    assert {r.arm for r in result.failed} == {"late"}
    assert "moved the date" in result.failed[0].error


def test_a_wrong_final_date_fails(tmp_path, run) -> None:
    game = FakeGame(tmp_path)
    game.advance = lambda days: game._pass(days + 1)
    result = run(game, repeat=1)
    assert "1066.10.16 instead of 1066.10.15" in result.failed[0].error


@pytest.mark.parametrize(
    "options",
    [
        {"arms": {}},
        {"arms": ["a", "b"]},
        {"arms": {"a\nb": None}},
        {"arms": {"a": 3}},
        {"days": -1},
        {"days": True},
        {"repeat": 0},
        {"repeat": 2.5},
        {"vary_start": -1},
        {"mouse_wait": -1},
        {"mouse_wait": True},
        {"mouse_wait": float("nan")},
        {"mouse_wait": "30"},
    ],
)
def test_bad_arguments_are_refused_before_anything_is_sent(tmp_path, run, options) -> None:
    game = FakeGame(tmp_path)
    with pytest.raises((ValueError, TypeError)):
        run(game, **options)
    assert game.calls == []
    assert not (tmp_path / "e.jsonl").exists()


def test_a_game_without_starting_save_is_refused(tmp_path, run) -> None:
    game = FakeGame(tmp_path)
    game.save_name = None
    with pytest.raises(ValueError, match="starting save unknown"):
        run(game)


def test_the_cost_is_announced_first_and_the_time_left_after_each_run(
    tmp_path, run, lines, monkeypatch
) -> None:
    now = iter(range(0, 10_000, 60))
    monkeypatch.setattr(exp.timing, "_clock", lambda: next(now))
    run(FakeGame(tmp_path), repeat=10)
    assert lines[0].startswith("20 runs to do.")
    assert "12 min to 24 min in total" in lines[0]
    assert lines[3].startswith("[1/20] control, round 1: gold=")
    assert lines[3].endswith(" - about 19 min left")
    assert "left" not in lines[-1]


def test_without_a_path_each_experiment_gets_its_own_file(tmp_path, run) -> None:
    first = run(FakeGame(tmp_path), repeat=1, path=None)
    second = run(FakeGame(tmp_path), repeat=1, path=None)
    assert first.path != second.path
    assert first.path.parent == tmp_path


def test_csv_has_one_line_per_run(tmp_path, run) -> None:
    game = FakeGame(tmp_path)
    game.fail_on_reload[2] = RuntimeError("menu")
    target = run(game, repeat=2).to_csv(tmp_path / "out" / "gold.csv")
    assert target.read_bytes().startswith(b"\xef\xbb\xbf")
    with target.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 4
    assert rows[0]["arm"] == "control" and float(rows[0]["gold"]) > 0
    assert rows[1]["error"] == "RuntimeError: menu" and rows[1]["gold"] == ""


def test_many_comparisons_come_with_a_warning(tmp_path, run) -> None:
    result = run(FakeGame(tmp_path), {"control": None, "a": None, "b": None})
    assert "2 comparisons were made" in str(result)
    assert "so about 10 in 100 that at least one does" in str(result)


def test_arms_spread_very_differently_come_with_a_warning(tmp_path, run) -> None:
    def measure(game: FakeGame) -> dict[str, object]:
        return {"gold": game.gold if game.gold > 300 else 0}

    result = run(FakeGame(tmp_path), measure=measure)
    assert result.comparisons()[0].verdict == CLEAR
    assert "`gold`: `gift` and `control` are spread very differently" in str(result)
    assert "spread very differently" not in str(run(FakeGame(tmp_path), path=tmp_path / "b"))


def test_table_cells_cannot_break_the_table(tmp_path, run) -> None:
    assert "| a\\|b |" in str(run(FakeGame(tmp_path), {"a|b": None}))


def test_unknown_arm_is_refused(tmp_path, run) -> None:
    with pytest.raises(ValueError, match="unknown arm"):
        run(FakeGame(tmp_path)).values("typo", "gold")


@pytest.mark.parametrize("content", ["", "hello\n", '{"type":"other","v":1}\n', "[1]\n"])
def test_other_files_are_not_experiments(tmp_path, content) -> None:
    path = tmp_path / "x.jsonl"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(ValueError, match="not an experiment"):
        exp.read_experiment(path)


def test_the_file_is_plain_json_lines(tmp_path, run) -> None:
    run(FakeGame(tmp_path), {"témoin": None}, repeat=1)
    header, record = map(json.loads, (tmp_path / "e.jsonl").read_text("utf-8").splitlines())
    assert header["setup"]["arms"] == ["témoin"]
    assert header["setup"]["date"] == START
    assert record["round"] == 0 and record["ok"] is True


# --- mouse in use ------------------------------------------------------------
def test_a_refused_run_waits_and_is_made_again(tmp_path, run, lines) -> None:
    game = FakeGame(tmp_path)
    game.fail_on_reload = {n: Refused("in use") for n in (2, 3, 4, 5)}
    game.mouse.waits = [True] * 4
    result = run(game)
    assert (len(result.runs), result.failed, result.stopped) == (12, (), None)
    assert game.reloads == 16
    assert "".join(r.arm[0] for r in result.runs[:4]) == "cggc", "same order"
    assert sum("the mouse is in use" in line for line in lines) == 1, "said once"
    assert len(exp.read_experiment(tmp_path / "e.jsonl").runs) == 12
    assert all(idle == exp.MOUSE_REST for _, idle in game.mouse.asked)


def test_the_time_spent_waiting_is_not_part_of_the_run(tmp_path, run, monkeypatch) -> None:
    now = [0.0]
    monkeypatch.setattr(exp.timing, "_clock", lambda: now[0])
    game = FakeGame(tmp_path)
    game.fail_on_reload[1] = Refused("in use")

    def wait(timeout, idle, *, stop=None):
        now[0] += 600
        return True

    game.mouse.wait_until_free = wait
    assert run(game, repeat=1).runs[0].seconds == 0


def test_a_mouse_in_use_for_too_long_stops_the_experiment(tmp_path, run, lines) -> None:
    game = FakeGame(tmp_path)
    game.fail_on_reload[3] = Refused("in use")
    game.mouse.waits = [False]
    result = run(game)
    assert len(result.runs) == 2 and not result.failed
    assert "not free long enough within 30 min" in result.stopped
    assert "same path to continue" in result.stopped
    assert lines[-1] == f"Stopped: {result.stopped}"
    assert game.mouse.asked[0][0] == pytest.approx(1800, abs=5)

    again = FakeGame(tmp_path)
    result = run(again)
    assert (len(result.runs), again.reloads, result.stopped) == (12, 10, None)


def test_the_limit_covers_the_waits_and_the_tries(tmp_path, run, monkeypatch) -> None:
    now = [0.0]
    monkeypatch.setattr(exp.timing, "_clock", lambda: now[0])
    game = FakeGame(tmp_path)
    game.mouse.waits = [True] * 50

    def reload():
        game.reloads += 1
        now[0] += 40
        raise Refused("in use")

    game.reload = reload
    result = run(game, mouse_wait=100)
    assert "within 2 min" in result.stopped
    assert [timeout for timeout, _ in game.mouse.asked] == [100, 60, 20]
    assert game.reloads == 4
    assert result.runs == []


def test_no_wait_at_all(tmp_path, run) -> None:
    game = FakeGame(tmp_path)
    game.fail_on_reload[1] = Refused("in use")
    result = run(game, mouse_wait=0)
    assert result.stopped and result.runs == [] and game.mouse.asked == []


def test_the_experiment_stops_when_the_game_exits_during_the_wait(tmp_path, run) -> None:
    game = FakeGame(tmp_path)
    game.fail_on_reload[1] = Refused("in use")

    def wait(timeout, idle, *, stop):
        assert not stop()
        game.exited = True
        assert stop()
        return False

    game.mouse.wait_until_free = wait
    result = run(game)
    assert (result.stopped, result.runs) == ("the game has exited", [])


@pytest.mark.parametrize("during_the_wait", [True, False])
def test_pause_stops_the_experiment_at_once(tmp_path, run, lines, during_the_wait) -> None:
    game = FakeGame(tmp_path)
    game.fail_on_reload[2] = Refused("in use" if during_the_wait else "pause")
    game.mouse.waits = [Refused("pause")]
    result = run(game)
    assert game.reloads == 2
    assert len(result.runs) == 1 and not result.failed
    assert result.stopped.startswith("Pause was pressed")
    assert lines[-1] == f"Stopped: {result.stopped}"
    assert len(game.mouse.asked) == during_the_wait

    result = run(FakeGame(tmp_path))
    assert (len(result.runs), result.stopped) == (12, None)


def _menus_left_open(refusal: str) -> RuntimeError:
    error = RuntimeError("the pause or load menu may still be open")
    error.__cause__ = Refused(refusal)
    return error


def test_menus_left_open_after_a_refusal_are_a_failed_run(tmp_path, run) -> None:
    game = FakeGame(tmp_path)
    game.fail_on_reload[2] = _menus_left_open("in use")
    result = run(game)
    assert (len(result.runs), len(result.failed), result.stopped) == (12, 1, None)
    assert game.mouse.asked == []


def test_menus_left_open_after_pause_also_stop_the_experiment(tmp_path, run) -> None:
    game = FakeGame(tmp_path)
    game.fail_on_reload[2] = _menus_left_open("pause")
    result = run(game)
    assert (len(result.runs), len(result.failed)) == (2, 1)
    assert result.stopped.startswith("Pause was pressed")


def test_a_wait_does_not_hide_real_failures(tmp_path, run) -> None:
    game = FakeGame(tmp_path)
    menu = RuntimeError("menu")
    game.fail_on_reload = {1: menu, 2: menu, 3: Refused("in use"), 4: menu}
    game.mouse.waits = [True]
    result = run(game)
    assert "3 failed runs in a row" in result.stopped
    assert game.reloads == 4


def test_ctrl_c_during_the_wait_keeps_the_finished_runs(tmp_path, run, lines) -> None:
    game = FakeGame(tmp_path)
    game.fail_on_reload[2] = Refused("in use")
    game.mouse.waits = [KeyboardInterrupt()]
    with pytest.raises(KeyboardInterrupt):
        run(game)
    assert "continue later" in lines[-1]
    assert len(exp.read_experiment(tmp_path / "e.jsonl").runs) == 1


def test_a_game_that_never_lends_the_mouse_is_refused_first(tmp_path, run) -> None:
    game = FakeGame(tmp_path)
    game.mouse.policy = "keyboard_only"
    with pytest.raises(ValueError, match="keyboard_only"):
        run(game)
    assert game.calls == [] and not (tmp_path / "e.jsonl").exists()


# --- same chance after a reload ----------------------------------------------
def test_identical_runs_are_not_presented_as_separate_measurements(tmp_path, run, lines) -> None:
    result = run(FakeGame(tmp_path, replay=True), repeat=10)
    assert result.replayed is True
    (comparison,) = result.comparisons()
    assert comparison.verdict == exp.REPLAYED
    assert comparison.difference.value == pytest.approx(500)
    assert (comparison.difference.low, comparison.difference.high) == (None, None)
    text = str(result)
    assert CLEAR not in text
    assert "count as one measurement per arm" in text
    assert "The AI was off" in text
    assert [i for i, line in enumerate(lines) if "repeat=2 is enough" in line] == [1]
    warnings = [i for i, line in enumerate(lines) if line.startswith("WARNING")]
    assert warnings == [7], "once, as soon as both arms were repeated"


def test_identical_runs_with_the_ai_on_are_not_explained_by_the_ai(tmp_path, run, lines) -> None:
    game = FakeGame(tmp_path, replay=True)
    game.process.args.remove("-disable_ai")
    text = str(run(game))
    assert "The AI was off" not in text
    assert "To tell the two cases apart" in text
    assert not any("The AI is off" in line or "the AI is off" in line for line in lines)


def test_no_note_about_the_ai_for_two_runs(tmp_path, run, lines) -> None:
    run(FakeGame(tmp_path, replay=True), repeat=2)
    assert not any("the AI is off" in line for line in lines)


def test_varied_runs_are_not_reported_as_replayed(tmp_path, run, lines) -> None:
    result = run(FakeGame(tmp_path))
    assert result.replayed is False
    assert not any("WARNING" in line for line in lines)
    assert "same chance" not in str(result)


def test_one_run_per_arm_says_nothing_about_replays(tmp_path, run) -> None:
    assert run(FakeGame(tmp_path, replay=True), repeat=1).replayed is None


def test_one_steady_arm_is_not_a_replay_but_is_reported(tmp_path, run) -> None:
    def measure(game: FakeGame) -> dict[str, object]:
        return {"gold": round(game.gold) if game.gold > 300 else 0}

    result = run(FakeGame(tmp_path), measure=measure)
    assert result.replayed is False
    assert "`control`: only 1 different result in 6 runs" in str(result)
    assert "`gift`: only" not in str(result)


def test_vary_start_moves_each_round_and_adds_a_check_run(tmp_path, run) -> None:
    game = FakeGame(tmp_path)
    result = run(game, repeat=6, vary_start=2)
    assert game.calls[:4] == ["reload", "advance 30", "reload", "advance 30"]
    assert result.runs[1].check and result.runs[1].arm == "control"
    assert [r.start_day for r in result.runs if not r.check and r.arm == "gift"] == list(
        range(0, 12, 2)
    )
    assert [r.date for r in result.runs[:5]] == [
        "1066.10.15",
        "1066.10.15",
        "1066.10.15",
        "1066.10.17",
        "1066.10.17",
    ]
    assert result.replayed is False
    assert result.summary("control", "gold").count == 6, "the check run is left out"
    assert result.comparisons()[0].verdict == CLEAR
    assert "13 of 13 runs" in str(result)


def test_starting_later_does_not_turn_a_replay_into_measurements(tmp_path, run) -> None:
    result = run(FakeGame(tmp_path, replay=True), repeat=6, vary_start=1)
    assert len(set(result.values("control", "gold"))) == 6, "values differ from day to day"
    assert result.replayed is True
    assert result.comparisons()[0].verdict == exp.REPLAYED
    assert list(result.by_start_day("gift", "gold")) == [0, 1, 2, 3, 4, 5]
    assert "`gold`, `gift`: the difference goes from +500 to +500 over 6 start days" in str(result)


def test_a_failed_check_run_leaves_the_question_open(tmp_path, run) -> None:
    game = FakeGame(tmp_path)
    game.fail_on_reload[2] = RuntimeError("menu")
    result = run(game, vary_start=1)
    assert result.failed[0].check
    assert result.replayed is None
    (comparison,) = result.comparisons()
    assert comparison.verdict == exp.UNCHECKED
    assert (comparison.difference.low, comparison.difference.high) == (None, None)
    assert "could not be checked, so no conclusion is given" in str(result)


class SometimesReplayed(FakeGame):
    """Every other reload brings back the same chance; the others draw new events."""

    def reload(self) -> None:
        super().reload()
        if self.reloads % 2:
            self._chance = random.Random(0)  # noqa: S311  test chance, not security


def test_some_copies_among_varied_runs_give_no_conclusion(tmp_path, run, lines) -> None:
    result = run(SometimesReplayed(tmp_path), arms={"control": None, "same": None}, repeat=10)
    assert result.replayed is False
    assert set(result.copies) == {"control", "same"}
    (comparison,) = result.comparisons()
    assert comparison.verdict == exp.COPIES
    assert (comparison.difference.low, comparison.difference.high) == (None, None)
    assert "These runs are probably copies" in str(result)
    assert sum(line.startswith("WARNING: a run gave exactly") for line in lines) == 1


def test_repeated_whole_numbers_are_not_taken_for_copies(tmp_path, run) -> None:
    def measure(game: FakeGame) -> dict[str, object]:
        return {"wars": round(game.gold) % 3}

    result = run(FakeGame(tmp_path), measure=measure, repeat=10)
    assert result.copies == ()
    assert result.comparisons()[0].verdict != exp.COPIES


def test_a_varied_experiment_continues_with_its_check_run_done(tmp_path, run) -> None:
    run(FakeGame(tmp_path), repeat=2, vary_start=1)
    game = FakeGame(tmp_path, seed=2)
    result = run(game, repeat=3, vary_start=1)
    assert game.reloads == 2
    assert sum(r.check for r in result.runs) == 1


def test_public_names_do_not_load_windows_modules() -> None:
    code = (
        "import sys, puppetking\n"
        "puppetking.compare, puppetking.compare_launches, puppetking.read_experiment\n"
        "puppetking.Experiment, puppetking.measure_speed, puppetking.Speed\n"
        "assert 'puppetking.game' not in sys.modules\n"
    )
    subprocess.run([sys.executable, "-c", code], check=True)  # noqa: S603  fixed command
