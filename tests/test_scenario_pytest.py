"""Scenario files collected by the pytest plugin, with a fake game."""

from __future__ import annotations

import sys
import types
from pathlib import Path
from typing import ClassVar

import pytest
from scenario_fakes import FakeGame

import puppetking.pytest_plugin as plugin
import puppetking.scenario_pytest as scenario_pytest
from puppetking.guardian import Report

SCENARIO = """\
name = "Gold event"
save = "start"
[[step]]
save = "before"
[[step]]
run = "effect add_gold = 100"
[[step]]
save = "after"
expect = [{ character = "player", field = "gold", change_from = "before", equals = 100 }]
"""


class PluginGame(FakeGame):
    launched: ClassVar[list[PluginGame]] = []

    @classmethod
    def launch(cls, save, *, output, mods=(), options=(), series=None):
        game = cls(output)
        cls.launched.append(game)
        return game

    def close(self) -> Report:
        self.calls.append(("close",))
        self.report = Report()
        return self.report


@pytest.fixture
def games(monkeypatch) -> list[PluginGame]:
    PluginGame.launched = []
    module = types.ModuleType("puppetking.game")
    module.Game = PluginGame
    monkeypatch.setitem(sys.modules, "puppetking.game", module)
    monkeypatch.setattr(plugin, "missing_screen_modules", list)
    monkeypatch.setattr(scenario_pytest, "missing_screen_modules", list)
    monkeypatch.delenv(plugin.SAVE_ENV, raising=False)
    return PluginGame.launched


@pytest.fixture
def run(pytester, monkeypatch):
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.setenv("LOCALAPPDATA", str(pytester.path / "_localappdata"))

    def _run(*args: str):
        return pytester.runpytest_inprocess("-p", plugin.__name__, *args)

    return _run


GAME = ("--run-game", "--ck3-save", "start")


def _write(pytester, name: str, source: str) -> Path:
    file = pytester.path / f"{name}.ck3test.toml"
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(source, encoding="utf-8")
    return file


def test_skipped_without_run_game(pytester, run, games):
    _write(pytester, "gold", SCENARIO)
    result = run("-rs")
    result.assert_outcomes(skipped=1)
    result.stdout.fnmatch_lines(["*pass --run-game to run*"])
    assert games == []


def test_invalid_file_is_an_error_without_the_game(pytester, run, games):
    _write(pytester, "gold", '[[step]]\nadvance = "3"\n')
    pytester.makepyfile("def test_offline():\n    pass\n")
    result = run()
    assert result.ret == pytest.ExitCode.INTERRUPTED
    result.stdout.fnmatch_lines(
        ['*gold.ck3test.toml:2: "advance" must be a whole number*', "  fix: advance = 3"]
    )
    result.stdout.no_fnmatch_line("*Traceback*")


def test_other_toml_files_are_ignored(pytester, run, games):
    (pytester.path / "other.toml").write_text("not = [valid", encoding="utf-8")
    assert run().ret == pytest.ExitCode.NO_TESTS_COLLECTED


def test_scenarios_and_python_tests_share_the_game(pytester, run, games):
    _write(pytester, "a", SCENARIO)
    _write(pytester, "sub/a", SCENARIO)
    pytester.makepyfile("def test_python(game):\n    game.advance(1)\n")
    result = run(*GAME, "-v")
    result.assert_outcomes(passed=3)
    result.stdout.fnmatch_lines(["a.ck3test.toml::scenario PASSED*"])
    (game,) = games
    # The first test needs no reload; the scenario after another test does.
    names = [call[0] for call in game.calls]
    assert names.count("reload") == 1
    assert names[-1] == "close"
    saves = [call[1] for call in game.calls if call[0] == "save"]
    assert saves == ["a_before", "a_after", "sub_a_before", "sub_a_after"]


def test_fresh_save_can_be_turned_off(pytester, run, games):
    for name in "ab":
        _write(pytester, name, "fresh_save = false\n" + SCENARIO)
    run(*GAME).assert_outcomes(passed=2)
    assert "reload" not in [call[0] for call in games[0].calls]


def test_failure_is_short_and_in_the_report(pytester, run, games):
    _write(pytester, "gold", SCENARIO.replace("equals = 100", "equals = 50"))
    result = run(*GAME)
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(
        ["1 of 1 checks failed:", "*expected about 50, got 100.0 (gold.ck3test.toml:9)"]
    )
    result.stdout.no_fnmatch_line("*scenario_run.py*")
    assert games[0].calls[-2][1].startswith("failure_gold_ck3test_toml_scenario")
    report = (pytester.path / "puppetking-results" / "report.md").read_text(encoding="utf-8")
    assert "### `gold.ck3test.toml::scenario`" in report
    assert "- `effect add_gold = 100` (step: step 2: run effect" in report
    assert "expected about 50, got 100.0" in report


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (("start", "other"), "*pass --ck3-save other, or run this file alone*"),
        (('"start"\n', '"start"\nmods = ["mod/a b.mod"]\n'), '*pass --ck3-mods "mod/a b.mod"*'),
        (('"start"\n', '"start"\nai = true\n'), "*needs ai = true*"),
    ],
)
def test_a_scenario_for_another_game_does_not_launch(pytester, run, games, change, message):
    _write(pytester, "gold", SCENARIO.replace(*change))
    result = run(*GAME)
    result.assert_outcomes(errors=1)
    result.stdout.fnmatch_lines([message])
    assert games == []


def test_mods_of_the_run_are_enough(pytester, run, games):
    _write(pytester, "gold", 'mods = ["mod/a.mod"]\n' + SCENARIO)
    result = run(*GAME, "--ck3-mods", "mod/b.mod", "--ck3-mods", "mod/a.mod")
    result.assert_outcomes(passed=1)


def test_screen_extra_missing(pytester, run, games, monkeypatch):
    monkeypatch.setattr(scenario_pytest, "missing_screen_modules", lambda: ["winocr"])
    _write(pytester, "gold", "fresh_save = false\n[[step]]\nreload = true\n")
    result = run(*GAME)
    result.assert_outcomes(errors=1)
    result.stdout.fnmatch_lines(["*line 2 reads the screen*winocr*"])
    assert games == []


def test_other_exceptions_keep_their_traceback(pytester, run, games):
    _write(pytester, "gold", SCENARIO)
    pytester.makeconftest(
        "import pytest\n@pytest.fixture(autouse=True)\n"
        "def _break(game):\n    game.errors = lambda: 1 / 0\n"
    )
    result = run(*GAME)
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(["*ZeroDivisionError*"])


def test_module_fixtures_of_a_conftest_work(pytester, run, games):
    _write(pytester, "gold", SCENARIO)
    pytester.makeconftest(
        "import pytest\n"
        "@pytest.fixture(autouse=True, scope='module')\n"
        "def _module(request):\n    assert request.module is not None\n"
        "@pytest.fixture(autouse=True, scope='class')\n"
        "def _class():\n    pass\n"
    )
    run(*GAME).assert_outcomes(passed=1)


def test_refused_scenario_is_not_tried_again_and_does_not_leave_the_game_open(
    pytester, run, games, monkeypatch
):
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.setattr(plugin.keep_open, "is_watched", lambda game: pytest.fail("left open"))
    _write(pytester, "a", SCENARIO)
    _write(pytester, "b", SCENARIO.replace('save = "start"', 'save = "other"'))
    _write(pytester, "c", SCENARIO)
    result = run(*GAME, "--ck3-retries=1", "--ck3-keep-open")
    result.assert_outcomes(passed=2, errors=1)
    result.stdout.no_fnmatch_line("*trying again*")
    assert [call[0] for call in games[0].calls].count("reload") == 1  # before c


def test_failed_scenario_is_tried_again_from_the_starting_save(pytester, run, games):
    _write(pytester, "gold", SCENARIO.replace("equals = 100", "equals = 50"))
    result = run(*GAME, "--ck3-retries=1")
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(["*gold.ck3test.toml::scenario failed, trying again*"])
    names = [call[0] for call in games[0].calls]
    played = ["save", "run", "save", "save"]  # the last one is the failure save
    assert names == [*played, "reload", *played, "close"]
