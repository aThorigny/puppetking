"""Running a scenario with a fake game and small hand-written saves."""

from __future__ import annotations

import inspect

import pytest
from scenario_fakes import FakeGame

from puppetking.debug_log import LogSilent
from puppetking.scenario import parse_scenario
from puppetking.scenario_run import ScenarioFailed, run_scenario

CHECK = '[[step]]\nsave = "after"\nexpect = [\n  { %s },\n]\n'


@pytest.fixture
def game(tmp_path) -> FakeGame:
    return FakeGame(tmp_path / "out", user_dir=tmp_path / "user")


def _run(game, source, **kwargs):
    return run_scenario(game, parse_scenario(source, "tests/gold.v2.ck3test.toml"), **kwargs)


def test_every_action_calls_the_game(game):
    result = _run(
        game,
        """
[[step]]
run = "observe"
timeout = 20
[[step]]
advance = 30
[[step]]
advance_to = "1067.1.1"
timeout = 500
[[step]]
wait_for_text = "My Event"
within_days = 10
every_days = 2
[[step]]
save = "after"
[[step]]
shortcut = "character_finder"
[[step]]
reload = true
""",
    )
    assert result.ok
    result.raise_if_failed()
    assert game.calls == [
        ("run", "observe", {"timeout": 20}),
        ("advance", 30, {}),
        ("advance_to", "1067.1.1", {"timeout": 500}),
        ("expect_text", "My Event", 10, 2),
        ("save", "gold_after", {}),
        ("shortcut", "character_finder"),
        ("reload", {}),
    ]
    assert [step.status for step in result.steps] == ["passed"] * 7
    assert result.saves == {"after": game.output / "gold_after.ck3"}


def test_save_prefix(game):
    result = _run(game, '[[step]]\nsave = "after"\n', save_prefix="x_")
    assert result.saves["after"].name == "x_after.ck3"


def test_change_between_two_saves(game):
    result = _run(
        game,
        """
[[step]]
save = "before"
[[step]]
run = "effect add_gold = 100.1"
[[step]]
save = "after"
expect = [
  { character = "player", field = "gold", change_from = "before", equals = 100.1 },
  { character = "player", field = "gold", change_from = "before", about = 100, tolerance = 1 },
  { character = "player", field = "gold", in_save = "before", equals = 115.5 },
  { character = "player", field = "stress", change_from = "before", equals = 0 },
]
""",
    )
    assert result.failure is None
    assert result.checks == 4


@pytest.mark.parametrize(
    "check",
    [
        'character = 50001, field = "gold", at_least = 115',
        'character = "player", field = "gold", between = [100, 200]',
        'character = "player", field = "gold", not_equals = 0',
        'character = "player", field = "gold", at_most = 115.5',
        'character = "player", field = "martial", equals = 11',
        'character = "player", field = "traits", contains = "brave"',
        'character = "player", field = "traits", not_contains = "deceitful"',
        'character = "player", field = "alive", equals = true',
        'character = "player", field = "first_name", equals = "Berengar"',
        'character = "player", field = "birth", equals = "1032.3.14"',
        'character = "player", path = ["alive_data", "gold", "value"], equals = 115.5',
        'character = "player", path = ["skill", 1], equals = 11',
        'character = "player", path = ["alive_data", "nothing"], exists = false',
        'path = ["living", 50002, "female"], equals = true',
        'path = ["living", 50002], exists = true',
        'path = ["playthrough_id"], contains = "1111"',
    ],
)
def test_checks_that_pass(game, check):
    result = _run(game, CHECK % check)
    assert result.failure is None
    assert result.checks == 1


@pytest.mark.parametrize(
    ("check", "expected"),
    [
        (
            'character = "player", field = "gold", at_least = 200',
            "player gold: expected at least 200, got 115.5",
        ),
        (
            'character = "player", field = "gold", equals = 1, label = "tax"',
            "tax: expected about 1, got 115.5",
        ),
        (
            'character = "player", path = ["a"], exists = true',
            "player a exists: expected True, got False",
        ),
        ('character = 99, field = "gold", equals = 1', "character 99 does not exist"),
        ('path = ["livin"], equals = 1', "living"),
        ('character = 50003, field = "martial", equals = 1', "has no skills"),
        ('path = ["playthrough_id"], at_least = 1', "TypeError"),
    ],
)
def test_checks_that_fail_name_the_line_of_the_file(game, check, expected):
    result = _run(game, CHECK % check)
    assert expected in result.failure
    assert result.failure.startswith("1 of 1 checks failed:\n  1. ")
    assert result.failure.endswith("(gold.v2.ck3test.toml:4)")
    assert result.steps[0].status == "failed"
    with pytest.raises(ScenarioFailed, match="1 of 1 checks failed"):
        result.raise_if_failed()


@pytest.mark.parametrize(
    ("check", "expected"),
    [
        ('character = 50002, field = "health", not_equals = 0', "has no health"),
        ('path = ["living", 50002, "female"], equals = 1', "true or false here"),
        ('path = ["living", 50002, "female"], not_equals = 1', "true or false here"),
        ('path = ["living", 50002], not_equals = 1', "not a number"),
        ('path = ["living", 50002], not_contains = "x"', "not a list or a text"),
        ('path = ["playthrough_id"], not_equals = 1', "holds a text"),
    ],
)
def test_a_value_that_cannot_be_compared_is_not_a_pass(game, check, expected):
    result = _run(game, CHECK % check)
    assert result.failure is not None
    assert expected in result.failure


def test_untracked_error_log_is_not_a_pass(game):
    game.error_log = None
    result = _run(game, '[[step]]\nadvance = 1\nexpect = [{ no_new_errors = true }]\n')
    assert "error.log is not followed" in result.failure


def test_observe_mode_has_no_player(game):
    game.player = 4294967295
    result = _run(game, CHECK % 'character = "player", field = "gold", at_least = 1')
    assert "no played character in this save (observe mode?)" in result.failure


def test_change_of_a_value_that_is_not_a_number(game):
    source = (
        '[[step]]\nsave = "a"\n[[step]]\nsave = "b"\nexpect = [{ path = ["playthrough_id"], '
        'change_from = "a", at_least = 1 }]\n'
    )
    assert "only numbers can be compared" in _run(game, source).failure


def test_a_failed_check_does_not_stop_the_scenario(game):
    wrong = 'expect = [{ character = "player", field = "gold", equals = 0 }]\n'
    result = _run(
        game, f'[[step]]\nsave = "a"\n{wrong}[[step]]\nadvance = 1\n[[step]]\nsave = "b"\n{wrong}'
    )
    assert [step.status for step in result.steps] == ["failed", "passed", "failed"]
    assert result.failure.startswith("2 of 2 checks failed:")
    assert result.steps[2].message.startswith("2. player gold")


def test_a_failed_step_stops_the_scenario(game):
    game.fail_on["advance"] = RuntimeError("the date stayed at 1066.9.15")
    result = _run(
        game,
        '[[step]]\nsave = "a"\nexpect = [{ character = "player", field = "gold", equals = 0 }]\n'
        "[[step]]\nadvance = 30\n[[step]]\nadvance = 1\n",
    )
    assert [step.status for step in result.steps] == ["failed", "error", "skipped"]
    assert result.failure.splitlines()[0] == (
        "step 2: advance 30 days failed (gold.v2.ck3test.toml:4): the date stayed at 1066.9.15"
    )
    assert "1 of 1 checks failed" in result.failure
    assert result.failure.endswith("1 step(s) not run")
    assert len(game.calls) == 2


def test_ctrl_c_is_not_swallowed(game):
    game.fail_on["advance"] = KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):
        _run(game, "[[step]]\nadvance = 30\n")


REPLY = (
    '[[step]]\nrun = "tick"\nexpect = [\n  { reply_contains = "ticked" },\n'
    '  { reply_equals = "Game ticked" },\n]\n'
)


def test_reply_is_read_once(game):
    game.replies["tick"] = "Game ticked"
    assert _run(game, REPLY).ok
    assert game.calls.count(("response", "tick")) == 1


def test_reply_missing(game):
    game.fail_on["response"] = TimeoutError("nothing in debug.log")
    result = _run(game, REPLY)
    assert result.checks == 2
    assert "no reply (nothing in debug.log)" in result.failure


def test_reply_of_a_silent_log_could_not_be_checked(game):
    game.fail_on["response"] = LogSilent("debug.log is silent: no line")
    result = _run(game, REPLY + "[[step]]\nadvance = 1\n")
    lines = [line for line in result.failure.splitlines() if "reply to 'tick'" in line]
    assert len(lines) == 2
    for line in lines:
        assert "could not be checked: debug.log is silent, got no reply; launch the game" in line
    assert [step.status for step in result.steps] == ["failed", "passed"]


def test_screen(game):
    source = '[[step]]\nadvance = 1\nexpect = [{ screen_contains = "My Event" }]\n'
    assert _run(game, source).ok
    game.screen.text = "map"
    assert "text not found after 10 s" in _run(game, source).failure
    game.screen = None
    assert "screen is not available" in _run(game, source).failure


def test_new_errors_start_with_the_scenario(game):
    source = '[[step]]\nrun = "%s"\nexpect = [{ no_new_errors = true }]\n'
    game.log = ["old error"]
    assert _run(game, source % "observe").ok
    result = _run(game, source % "effect log bad effect")
    assert "expected none, got 1 line(s) in error.log: bad effect" in result.failure


def test_errors_of_the_mods_only(game, tmp_path):
    user_dir = tmp_path / "user"
    mod_folder = tmp_path / "my_mod"
    (mod_folder / "events").mkdir(parents=True)
    (mod_folder / "events" / "a.txt").write_text("", encoding="utf-8")
    source = (
        'mods = ["mod/my_mod.mod"]\n[[step]]\nadvance = 1\nexpect = [{ no_mod_errors = true }]\n'
    )
    assert "cannot read mod descriptor" in _run(game, source).failure
    (user_dir / "mod").mkdir(parents=True)
    (user_dir / "mod" / "my_mod.mod").write_text(
        f'path="{mod_folder.as_posix()}"\n', encoding="utf-8"
    )
    game.log = ['Unknown effect in file: "events/game.txt" near line: 2']
    assert _run(game, source).ok
    game.log.append('Unknown effect in file: "events/a.txt" near line: 2')
    assert "1 error(s) in error.log: Unknown effect" in _run(game, source).failure


def _first_test(tmp_path) -> str:
    """The two checks of the file written by ``init``, for a mod with one file."""
    mod_folder = tmp_path / "user" / "mod" / "my_mod"
    (mod_folder / "events").mkdir(parents=True)
    (mod_folder / "events" / "a.txt").write_text("", encoding="utf-8")
    (mod_folder.parent / "my_mod.mod").write_text('path="mod/my_mod"\n', encoding="utf-8")
    check = "expect = [{ no_mod_errors = true }]\n"
    return f'mods = ["mod/my_mod.mod"]\n[[step]]\n{check}[[step]]\nrun = "%s"\n{check}'


LOADING = '[12:00:00][E][a.cpp:1]: Unknown effect "bad" in file: "events/a.txt" near line: 2'


def test_loading_error_of_a_mod_counts_once(game, tmp_path):
    source = _first_test(tmp_path) % "observe"
    game.log = [LOADING]
    result = _run(game, source)
    assert result.failure.startswith("1 of 2 checks failed:")
    assert result.failure.count("Unknown effect") == 1
    assert [step.status for step in result.steps] == ["failed", "passed"]
    # Another scenario in the same game says it again: each result stands on its own.
    assert _run(game, source).failure == result.failure


@pytest.mark.parametrize(
    "later",
    [LOADING, LOADING.replace("12:00:00", "12:05:00"), LOADING.replace("bad", "worse")],
    ids=["same line", "same mistake later", "other mistake"],
)
def test_new_error_of_a_mod_is_never_hidden(game, tmp_path, later):
    game.log = [LOADING]
    run = game.run
    game.run = lambda command, **options: (run(command, **options), game.log.append(later))
    result = _run(game, _first_test(tmp_path) % "observe")
    assert result.failure.startswith("2 of 2 checks failed:")
    assert [step.status for step in result.steps] == ["failed", "failed"]
    assert "1 error(s) in error.log" in result.steps[1].message
    assert later in result.steps[1].message


def test_each_error_of_a_mod_is_reported_by_one_step(game, tmp_path):
    source = _first_test(tmp_path) % "observe"
    source += "[[step]]\nadvance = 30\nexpect = [{ no_mod_errors = true }]\n"
    game.log = [LOADING]
    run = game.run
    game.run = lambda command, **options: (run(command, **options), game.log.append(LOADING))
    result = _run(game, source)
    assert [step.status for step in result.steps] == ["failed", "failed", "passed"]
    assert not result.ok


def test_new_error_is_shown_when_the_first_step_had_none(game, tmp_path):
    game.log = []
    run = game.run
    game.run = lambda command, **options: (run(command, **options), game.log.append(LOADING))
    result = _run(game, _first_test(tmp_path) % "observe")
    assert [step.status for step in result.steps] == ["passed", "failed"]


def test_errors_are_shown_again_when_the_list_changed(game, tmp_path):
    other = LOADING.replace("bad", "older")
    game.log = [LOADING]
    run = game.run
    game.run = lambda command, **options: (run(command, **options), game.log.insert(0, other))
    result = _run(game, _first_test(tmp_path) % "observe")
    assert "older" in result.steps[1].message


def test_errors_of_the_mods_while_a_script_runs(game, tmp_path, monkeypatch):
    mod_folder = tmp_path / "user" / "mod" / "my_mod"
    (mod_folder / "events").mkdir(parents=True)
    (mod_folder / "events" / "a.txt").write_text("", encoding="utf-8")
    (mod_folder.parent / "my_mod.mod").write_text('path="mod/my_mod"\n', encoding="utf-8")
    source = (
        'mods = ["mod/my_mod.mod"]\n[[step]]\nadvance = 1\nexpect = [{ no_mod_errors = true }]\n'
    )
    game.log = [
        "[12:00:00][E][jomini_script_system.cpp:307]: Script system error!",
        "  Error: add_gold effect [ Wrong scope ]",
        "  Script location: file: events/a.txt line: 12 (a.1:option)",
        "",
    ]
    failure = _run(game, source).failure
    assert "1 error(s) in error.log: [12:00:00]" in failure
    assert "Wrong scope ] Script location: file: events/a.txt line: 12" in failure

    # The mod replaces a file of the game, and the error was only made further down.
    game.log[2:] = [
        "  Script location: file: common/b.txt line: 1 (b)",
        "    file: events/a.txt line: 12 (a.1:option)",
    ]
    assert not _run(game, source).ok
    exe = tmp_path / "CK3" / "binaries" / "ck3.exe"
    (tmp_path / "CK3" / "game" / "events").mkdir(parents=True)
    (tmp_path / "CK3" / "game" / "events" / "a.txt").write_text("", encoding="utf-8")
    monkeypatch.setenv("CK3_EXE", str(exe))
    assert _run(game, source).ok


def test_the_real_game_accepts_the_same_calls():
    game_module = pytest.importorskip("puppetking.game")
    real = game_module.Game
    for name, args, kwargs in [
        ("run", ("observe",), {"timeout": 1}),
        ("advance", (1,), {"timeout": 1}),
        ("advance_to", ("1067.1.1",), {"timeout": 1}),
        ("expect_text", ("x",), {"within_days": 1, "step_days": 1}),
        ("save", ("x",), {"timeout": 1}),
        ("shortcut", ("x",), {}),
        ("reload", (), {"timeout": 1}),
        ("response", ("x",), {}),
        ("errors", (), {}),
        ("step", ("x",), {}),
    ]:
        inspect.signature(getattr(real, name)).bind(None, *args, **kwargs)


@pytest.mark.parametrize(
    ("saved", "expected", "ok"),
    [
        (50331700, "50331700", True),
        (50331700, "50331701", False),  # the next character id
        (50331700, "50331700.4", False),
        (1000000.5, "1000000.5", True),
        (1000000.5, "1000001", False),
        (115.60001, "115.6", False),  # the game writes 5 decimals
    ],
)
def test_equals_is_exact_on_large_numbers(game, saved, expected, ok):
    game.gold = saved
    check = 'character = "player", field = "gold", equals = '
    assert _run(game, CHECK % (check + expected)).ok is ok


def test_equals_accepts_the_noise_of_a_change_between_large_numbers(game):
    game.gold = 1000000.1
    source = """
[[step]]
save = "before"
[[step]]
run = "effect add_gold = 0.2"
[[step]]
save = "after"
expect = [ { character = "player", field = "gold", change_from = "before", equals = 0.2 } ]
"""
    assert _run(game, source).ok
