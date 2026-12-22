"""Scenario files: what is accepted, and how each mistake is explained."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from puppetking.scenario import (
    ACTION_OPTIONS,
    FIELD_COMPARISONS,
    FIELDS,
    ScenarioFileError,
    check_setup,
    load_scenario,
    parse_scenario,
)

FULL = """\
name = "My event gives 100 gold"
description = "Fires the event and reads the save"
save = "MyMod_Test_1066_09_15"
mods = ["mod/my_mod.mod"]
ai = true
fresh_save = false

[[step]]
save = "before"

[[step]]
name = "Fire the event"
run = "run my_event.txt"
timeout = 20
expect = [
  { reply_contains = "Executed" },
]

[[step]]
wait_for_text = "My Event"
within_days = 10
every_days = 2

[[step]]
advance = 1

[[step]]
advance_to = "1066.12.1"

[[step]]
shortcut = "character_finder"
expect = [{ screen_contains = "Character Finder" }]

[[step]]
save = "after"
expect = [
  { character = "player", field = "gold", change_from = "before", about = 100, tolerance = 1 },
  { character = "player", field = "traits", contains = "brave", label = "brave trait" },
  { character = 123, field = "martial", between = [1, 20], in_save = "before" },
  { character = "player", path = ["alive_data", "stress"], exists = false },
  { path = ["landed_titles", "landed_titles", 4001, "holder"], equals = 123 },
  { no_new_errors = true },
  { no_mod_errors = true },
]

[[step]]
reload = true
"""


def _problems(source: str):
    with pytest.raises(ScenarioFileError) as caught:
        parse_scenario(source, "my.ck3test.toml")
    return caught.value.problems


def test_run_accepts_a_semicolon_in_the_text_of_an_effect():
    command = 'effect debug_log = "gold; stress"'
    assert parse_scenario(f"[[step]]\nrun = '{command}'").steps[0].value == command


def test_run_accepts_the_command_that_reads_game_files_again():
    assert parse_scenario('[[step]]\nrun = "reload gui"').steps[0].value == "reload gui"


def test_full_scenario():
    scenario = parse_scenario(FULL, "folder/gold.ck3test.toml")
    assert scenario.name == "My event gives 100 gold"
    assert scenario.save == "MyMod_Test_1066_09_15"
    assert scenario.mods == ("mod/my_mod.mod",)
    assert scenario.ai is True
    assert scenario.fresh_save is False
    assert [step.title for step in scenario.steps] == [
        "step 1: save before",
        "step 2: Fire the event",
        "step 3: wait for 'My Event'",
        "step 4: advance 1 day",
        "step 5: advance to 1066.12.1",
        "step 6: shortcut character_finder",
        "step 7: save after",
        "step 8: reload the starting save",
    ]
    assert (scenario.steps[2].within_days, scenario.steps[2].every_days) == (10, 2)
    assert scenario.steps[1].timeout == 20
    checks = scenario.steps[6].expect
    assert checks[0].label == "player gold (change from 'before')"
    assert (checks[0].in_save, checks[0].change_from) == ("after", "before")
    assert checks[1].label == "brave trait"
    assert checks[2].in_save == "before"
    assert checks[4].label == "landed_titles/landed_titles/4001/holder"
    assert FULL.splitlines()[checks[4].line - 1].startswith("  { path")
    assert scenario.screen_line == FULL.splitlines().index('wait_for_text = "My Event"')


def test_defaults():
    scenario = parse_scenario("[[step]]\nadvance = 2\n", "a/gold_event.ck3test.toml")
    assert scenario.name == "gold_event"
    assert scenario.save is None
    assert scenario.mods == ()
    assert scenario.ai is False
    assert scenario.fresh_save is True
    assert scenario.screen_line is None
    assert scenario.steps[0].title == "step 1: advance 2 days"


def test_checks_can_be_written_as_tables():
    scenario = parse_scenario(
        '[[step]]\nsave = "a"\n[[step.expect]]\ncharacter = "player"\nfield = "alive"\n'
        "equals = true\n"
    )
    assert scenario.steps[0].expect[0].expected is True


SAVED = '[[step]]\nsave = "after"\nexpect = [\n  { %s },\n]\n'
GOLD = 'character = "player", field = "gold", '

INVALID = [
    # syntax
    ("[[step]]\nrun = observe", 2, "needs quotes", 'run = "observe"'),
    ("[[step]]\nadvance_to = 1066.10.15", 2, "needs quotes", 'advance_to = "1066.10.15"'),
    ("ai = True\n[[step]]\nadvance = 1", 1, "lowercase", "ai = true"),
    ("[[step]]\nrun = “observe”", 2, "curly quotes", 'run = "observe"'),
    ('[[step]]\nrun = "a"\nrun = "b"', 3, "already set", "[[step]]"),
    ("[step]\nadvance = 1\n[step]\nadvance = 2", 3, "two brackets", "[[step]]"),
    ("[[step]\nadvance = 1", 1, "two brackets", "[[step]]"),
    ('[[step]]\nrun = "run my\\event.txt"', 2, "backslash", "use /"),
    ('[[step]]\nrun = "observe', 2, "quote is missing", "close the text"),
    ("[[step]]\nexpect = [\n  { a = 1,\n  b = 2 },\n]", 3, "fit on one line", "join"),
    ("[[step]]\nexpect = [\n  { a = 1 }\n\n", 3, "not closed", "missing ]"),
    ("[[step]]\n???", 2, "not valid TOML", None),
    # top of the file
    ("", 1, "no step", "[[step]]"),
    ("step = 3", 1, "not a value", "[[step]]"),
    ("step = []", 1, "no step", "[[step]]"),
    ("[step]\nadvance = 1", 1, "two brackets", "[[step]]"),
    ("[[steps]]\nadvance = 1", 1, 'unknown key "steps"', 'did you mean "step"?'),
    ("advance = 1\n[[step]]\nadvance = 1", 1, "unknown key", "[[step]] on the line above"),
    ('nmae = "x"\n[[step]]\nadvance = 1', 1, 'unknown key "nmae"', '"name"'),
    ("name = 3\n[[step]]\nadvance = 1", 1, "between quotes", 'name = "3"'),
    ('name = "C:/x"\n[[step]]\nadvance = 1', 1, "like a file path", None),
    ("description = 3\n[[step]]\nadvance = 1", 1, "between quotes", '"3"'),
    ('save = "a/b.ck3"\n[[step]]\nadvance = 1', 1, "without .ck3", 'save = "b"'),
    ('save = "../b"\n[[step]]\nadvance = 1', 1, "without a folder", 'save = "b"'),
    ('save = ".."\n[[step]]\nadvance = 1', 1, "without a folder", "MyMod_Test"),
    ('save = ""\n[[step]]\nadvance = 1', 1, "is empty", "MyMod_Test"),
    ('mods = "mod/a.mod"\n[[step]]\nadvance = 1', 1, "a list", 'mods = ["mod/a.mod"]'),
    ('mods = [\n"mod/a.mod",\n"My Mod"]\n[[step]]\nadvance = 1', 3, "descriptor", "mod/My Mod.mod"),
    ('mods = ["mod/../x.mod"]\n[[step]]\nadvance = 1', 1, "descriptor", '"mod/x.mod"'),
    ('ai = "yes"\n[[step]]\nadvance = 1', 1, "true or false", "ai = true"),
    ("fresh_save = 0\n[[step]]\nadvance = 1", 1, "true or false", "fresh_save = false"),
    # steps
    ("[[step]]\n[[step]]\nadvance = 1", 1, "is empty", "advance = 30"),
    ('[[step]]\nname = "x"', 1, "does nothing", "run"),
    ('[[step]]\ncommand = "observe"', 2, 'unknown key "command"', '"run"'),
    ("[[step]]\nadvanse = 1", 2, 'unknown key "advanse"', '"advance"'),
    ('[[step]]\nadvance = 1\nmods = ["mod/a.mod"]', 3, "in this step", "above the first"),
    ('[[step]]\nadvance = 1\nscreen_contains = "x"', 3, "in this step", "expect = ["),
    ('[[step]]\nadvance = 1\nzzzzzz = "x"', 3, "in this step", "use one of: run"),
    ('[[step]]\nadvance = 1\nsave = "a"', 3, 'already has "advance"', "new step"),
    ('[[step]]\nadvance = "30"', 2, "whole number", "advance = 30"),
    ("[[step]]\nadvance = 30.0", 2, "whole number", "advance = 30"),
    ("[[step]]\nadvance = inf", 2, "whole number", "advance = 30"),
    ("[[step]]\nadvance = 0", 2, "whole number", "advance = 30"),
    ("[[step]]\nadvance = true", 2, "whole number", "advance = 30"),
    ("[[step]]\nadvance_to = 1066-10-15", 2, "year.month.day", '"1066.10.15"'),
    ('[[step]]\nadvance_to = "1066/10/05"', 2, "year.month.day", '"1066.10.5"'),
    ('[[step]]\nadvance_to = "1068.2.29"', 2, "no 29 February", "advance_to"),
    ("[[step]]\nrun = 3", 2, "between quotes", 'run = "3"'),
    ('[[step]]\nrun = " "', 2, "is empty", "run my_event.txt"),
    ('[[step]]\nrun = "a\\nb"', 2, "single line", 'run = "a b"'),
    ('[[step]]\nrun = "tick_day 30"', 2, "does not wait", "advance = 30"),
    ('[[step]]\nrun = "TICK_DAY"', 2, "does not wait", "advance = 1"),
    ('[[step]]\nrun = "save my save"', 2, "cannot be checked", 'save = "my_save"'),
    ('[[step]]\nrun = "autosave"', 2, "chooses the file", 'save = "after"'),
    ('[[step]]\nrun = "Pause_and_save_on 1070.1.1"', 2, "chooses the file", 'save = "after"'),
    ('[[step]]\nrun = "load_game other"', 2, "only plays its starting save", "reload = true"),
    ('[[step]]\nrun = "quit"', 2, "close the game", "remove this step"),
    ('[[step]]\nrun = "observe; save x"', 2, "cannot be checked", 'save = "x"'),
    ('[[step]]\nrun = "observe;tick_day 5"', 2, "does not wait", "advance = 5"),
    ('[[step]]\nrun = "observe; run ../x.txt"', 2, "run folder", "run my_event.txt"),
    ('[[step]]\nrun = "observe\u200b"', 2, "invisible character", 'run = "observe"'),
    ('[[step]]\nrun = "SAVE"', 2, "cannot be checked", 'save = "after"'),
    ('[[step]]\nrun = "run ../../x.txt"', 2, "run folder", "run my_event.txt"),
    ('[[step]]\nrun = "run sub/../../x.txt"', 2, "run folder", "run my_event.txt"),
    ('[[step]]\nrun = "run C:/x.txt"', 2, "run folder", "run my_event.txt"),
    ('[[step]]\nrun = "run /x.txt"', 2, "run folder", "run my_event.txt"),
    ('[[step]]\nrun = "run"', 2, "run folder", "run my_event.txt"),
    ('[[step]]\nsave = "été.ck3"', 2, "without accents", 'save = "t"'),
    ('[[step]]\nsave = "a"\n[[step]]\nsave = "A"', 4, "another step", 'save = "A_2"'),
    ('[[step]]\nshortcut = "ctrl+G"', 2, "not a key", "character_finder"),
    ("[[step]]\nreload = false", 2, "only be true", "reload = true"),
    ('[[step]]\nwait_for_text = "x"', 2, "limit in game days", "within_days = 30"),
    ('[[step]]\nwait_for_text = "x"\nwithin_days = -1', 3, "whole number", "within_days = 30"),
    ("[[step]]\nadvance = 1\nwithin_days = 3", 3, "only goes with wait_for_text", "remove"),
    ("[[step]]\nadvance = 1\ntimeout = 0", 3, "real seconds", "timeout"),
    ("[[step]]\nadvance = 1\nname = 1", 3, "between quotes", 'name = "1"'),
    (
        '[[step]]\nadvance_to = "1067.1.1"\n[[step]]\nadvance = 40\n'
        '[[step]]\nadvance_to = "1067.2.1"',
        6,
        "already at 1067.2.10",
        "later date",
    ),
    # checks
    ("[[step]]\nadvance = 1\nexpect = []", 3, "must be a list", "expect = ["),
    ('[[step]]\nadvance = 1\nexpect = ["gold"]', 3, "between { and }", "{ character"),
    (SAVED % "", 4, "what to look at", "character"),
    (SAVED % "at_least = 3", 4, "what to look at", "character"),
    (SAVED % (GOLD + '">=" = 3'), 4, 'unknown key ">="', '"at_least"'),
    (SAVED % (GOLD + "at_least = 3, days = 3"), 4, 'unknown key "days"', "use one of"),
    (SAVED % (GOLD + "at_least = 3, advance = 3"), 4, "unknown key", "step of its own"),
    (SAVED % 'field = "gold", at_least = 3', 4, "needs a character", 'character = "player"'),
    (SAVED % 'character = "player", at_least = 3', 4, "what to read", "field"),
    (SAVED % 'character = "me", field = "gold", at_least = 3', 4, '"player"', '"player"'),
    (SAVED % 'character = "36884", field = "gold", at_least = 3', 4, "quotes", "= 36884"),
    (SAVED % 'character = "player", field = "glod", at_least = 3', 4, "field", '"gold"'),
    (SAVED % 'character = "player", field = "xyz", at_least = 3', 4, "field", "prestige"),
    (SAVED % (GOLD + 'path = ["a"], at_least = 3'), 4, "not both", "remove"),
    (SAVED % 'path = "a.b/4", at_least = 3', 4, "list of the keys", '["a", "b", 4]'),
    (SAVED % "path = [], at_least = 3", 4, "list of the keys", "landed_titles"),
    (SAVED % 'character = "player", field = "gold"', 4, "which value", "at_least"),
    (SAVED % (GOLD + "at_least = 3, at_most = 5"), 4, "compares once", "between"),
    (SAVED % (GOLD + 'at_least = "3"'), 4, "without quotes", "at_least = 3"),
    (SAVED % (GOLD + "at_least = nan"), 4, "must be a number", "at_least = 100"),
    (SAVED % (GOLD + 'contains = "x"'), 4, "does not work", "at_least"),
    (SAVED % (GOLD + "between = [3, 1]"), 4, "lowest first", "between"),
    (SAVED % (GOLD + "about = 3"), 4, "accepted difference", "tolerance = 1"),
    (SAVED % (GOLD + "about = 3, tolerance = -1"), 4, "0 or more", "tolerance"),
    (SAVED % (GOLD + "equals = 3, tolerance = 1"), 4, 'only goes with "about"', "about = 3"),
    (
        SAVED % 'character = "player", field = "alive", equals = "yes"',
        4,
        "true or false",
        "equals = true",
    ),
    (SAVED % 'character = "player", field = "traits", contains = 3', 4, "quotes", '"3"'),
    (SAVED % 'path = ["a"], equals = [1]', 4, "a text, a number", "equals"),
    (SAVED % 'path = ["a"], exists = 1', 4, "true or false", "exists = true"),
    (SAVED % (GOLD + 'at_least = 3, in_save = "aftr"'), 4, "no earlier step", '"after"'),
    (SAVED % (GOLD + 'at_least = 3, change_from = "zzz"'), 4, "no earlier step", "after"),
    (SAVED % (GOLD + 'at_least = 3, change_from = "after"'), 4, "with itself", "another save"),
    ('[[step]]\nadvance = 1\nexpect = [{ path = ["a"], equals = 1 }]', 3, "no step", "save"),
    (SAVED % 'reply_contains = "x"', 4, 'has no "run"', "run = "),
    (SAVED % 'screen_contains = "x", at_least = 3', 4, "cannot go with", "second check"),
    (SAVED % "no_new_errors = false", 4, "only be true", "no_new_errors = true"),
    (SAVED % "no_mod_errors = true", 4, "list of mods", "mods = ["),
    (SAVED % 'screen_contains = ""', 4, "is empty", "My Event"),
]


@pytest.mark.parametrize(("source", "line", "message", "fix"), INVALID)
def test_each_mistake_has_a_line_and_a_fix(source, line, message, fix):
    problems = _problems(source)
    assert len(problems) == 1, [p.message for p in problems]
    assert problems[0].line == line
    assert message in problems[0].message
    if fix is None:
        assert problems[0].fix is None
    else:
        assert fix in problems[0].fix


BEFORE_AFTER = '[[step]]\nsave = "before"\n[[step]]\nsave = "after"\nexpect = [{ %s }]\n'


@pytest.mark.parametrize(
    ("check", "message"),
    [
        ('character = "player", field = "traits", contains = "a"', "is not a number"),
        ('path = ["a"], contains = "a"', "cannot check a change"),
        ('path = ["a"], equals = "a"', "must be a number"),
    ],
)
def test_a_change_is_a_number(check, message):
    (problem,) = _problems(BEFORE_AFTER % (check + ', change_from = "before"'))
    assert message in problem.message
    assert problem.line == 5


def test_all_problems_are_listed_with_their_line():
    source = 'nmae = "x"\n[[step]]\nadvance = "3"\n[[step]]\nrunn = "observe"\n'
    with pytest.raises(ScenarioFileError) as caught:
        parse_scenario(source, "my.ck3test.toml")
    assert str(caught.value) == (
        'my.ck3test.toml:1: unknown key "nmae" at the top of the file\n'
        '    nmae = "x"\n'
        '  fix: did you mean "name"?\n'
        'my.ck3test.toml:3: "advance" must be a whole number, 1 or more, without quotes\n'
        '    advance = "3"\n'
        "  fix: advance = 3\n"
        'my.ck3test.toml:5: unknown key "runn" in this step\n'
        '    runn = "observe"\n'
        '  fix: did you mean "run"?'
    )


def test_a_long_list_of_problems_is_cut():
    source = "[[step]]\nadvance = 0\n" * 25
    with pytest.raises(ScenarioFileError, match=r"and 5 more problem\(s\)"):
        parse_scenario(source)


def test_a_date_is_free_again_after_a_reload():
    parse_scenario(
        '[[step]]\nadvance_to = "1067.1.1"\n[[step]]\nreload = true\n'
        '[[step]]\nadvance_to = "1066.12.1"\n'
    )


def test_deeply_nested_file():
    with pytest.raises(ScenarioFileError):
        parse_scenario("a = " + "[" * 100_000)


@pytest.mark.parametrize("action", ["run", "advance", "advance_to", "save", "reload"])
def test_timeout_goes_with_the_actions_that_wait(action):
    assert action in ACTION_OPTIONS["timeout"]


def test_every_field_has_comparisons():
    assert set(FIELDS.values()) == set(FIELD_COMPARISONS)


# --- reading the file ----------------------------------------------------------
def test_load_accepts_a_bom_and_windows_line_ends(tmp_path):
    file = tmp_path / "a.ck3test.toml"
    file.write_bytes(b'\xef\xbb\xbfname = "\xc3\xa9t\xc3\xa9"\r\n[[step]]\r\nadvance = 1\r\n')
    scenario = load_scenario(file)
    assert scenario.name == "été"
    assert scenario.steps[0].line == 2


def test_load_refuses_another_encoding(tmp_path):
    file = tmp_path / "a.ck3test.toml"
    file.write_bytes(b'[[step]]\nrun = "\xe9t\xe9"\n')
    with pytest.raises(ScenarioFileError, match="not saved as UTF-8") as caught:
        load_scenario(file)
    assert caught.value.problems[0].line == 2


def test_load_missing_file(tmp_path):
    with pytest.raises(ScenarioFileError, match="file not found"):
        load_scenario(tmp_path / "no.ck3test.toml")


def test_import_loads_no_windows_module():
    code = (
        # Python itself may load winreg at startup on Windows
        "import sys; sys.modules.pop('winreg', None); import puppetking.scenario\n"
        "assert not {'puppetking.game', 'puppetking.keys', 'winreg'} & set(sys.modules)"
    )
    src = Path(__file__).resolve().parents[1] / "src"
    env = {**os.environ, "PYTHONPATH": str(src)}
    subprocess.run(  # noqa: S603  fixed Python executable and code
        [sys.executable, "-c", code], check=True, env=env
    )


# --- checks on the player's computer ---------------------------------------------
@pytest.fixture
def user_dir(tmp_path) -> Path:
    for folder in ("save games", "mod", "run"):
        (tmp_path / folder).mkdir()
    fixture = Path(__file__).parent / "fixtures" / "saves" / "plain_1066_save.txt"
    data = fixture.read_bytes().replace(b"\r\n", b"\n")
    (tmp_path / "save games" / "MyMod_Test_1066_09_15.ck3").write_bytes(data)
    (tmp_path / "mod" / "my_mod.mod").write_text('path="x"', encoding="utf-8")
    (tmp_path / "run" / "my_event.txt").write_text("", encoding="utf-8")
    return tmp_path


def _setup_problems(source: str, user_dir: Path, **kwargs):
    with pytest.raises(ScenarioFileError) as caught:
        check_setup(parse_scenario(source), user_dir, **kwargs)
    return [(p.line, p.message, p.fix) for p in caught.value.problems]


def test_setup_is_complete(user_dir):
    check_setup(parse_scenario(FULL), user_dir)


def test_setup_names_the_closest_files(user_dir):
    source = (
        'save = "MyMod_Test_1066_09_16"\n'
        'mods = ["mod/mymod.mod"]\n'
        '[[step]]\nrun = "run my_evnt.txt"\n'
        '[[step]]\nrun = "run other/zzz.txt"\n'
    )
    problems = _setup_problems(source, user_dir)
    assert [line for line, _, _ in problems] == [1, 2, 4, 6]
    assert problems[0][2] == 'did you mean "MyMod_Test_1066_09_15.ck3"?'
    assert problems[1][2] == 'did you mean "my_mod.mod"?'
    assert problems[2][2] == 'did you mean "my_event.txt"?'
    assert problems[3][2].startswith("check the name in ")


def test_setup_needs_a_starting_save(user_dir):
    source = "[[step]]\nadvance = 1\n"
    ((line, message, fix),) = _setup_problems(source, user_dir)
    assert line == 1
    assert "which save" in message
    assert "--save" in fix
    check_setup(parse_scenario(source), user_dir, save="MyMod_Test_1066_09_15")


def test_setup_compares_dates_with_the_starting_save(user_dir):
    source = 'save = "MyMod_Test_1066_09_15"\n[[step]]\nadvance_to = "1066.9.1"\n'
    ((line, message, _),) = _setup_problems(source, user_dir)
    assert line == 3
    assert "already at 1066.9.15" in message


def test_setup_accepts_a_save_only_the_game_can_read(user_dir):
    (user_dir / "save games" / "binary.ck3").write_bytes(b"SAV0101234567800000010\n" + b"\0" * 99)
    check_setup(parse_scenario('save = "binary"\n[[step]]\nadvance_to = "900.1.1"\n'), user_dir)


def test_setup_needs_the_screen_extra(user_dir):
    ((line, message, fix),) = _setup_problems(FULL, user_dir, missing_screen=["winocr"])
    assert FULL.splitlines()[line - 1] == "[[step]]"
    assert "winocr" in message
    assert "puppetking[screen]" in fix
