"""Tests for the limits of an agent session and the cleaning of game text."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from puppetking.agent.policy import FORBIDDEN_COMMANDS, Policy, PolicyError
from puppetking.agent.text import Cleaner, to_json_data
from puppetking.paradox_text import parse


def make(tmp_path, **changes) -> Policy:
    return Policy(**{"output": tmp_path / "out", "saves": ("PK_*",), **changes})


@pytest.mark.parametrize(
    "command",
    ["effect add_gold = 100", "  observe ", "ai.enabled", "run puppetking_sample.txt", "play 7"],
)
def test_allowed_commands(tmp_path, command):
    assert make(tmp_path).check_command(command) == command.strip()


@pytest.mark.parametrize(
    "command",
    [
        "",
        "   ",
        "save MyRealCampaign",
        "SAVE MyRealCampaign",
        "pause_and_save_on 1070.1.1",
        "tick_day 5",
        "quit",
        "load_game MyRealCampaign",
        "help",
        "effect\tadd_gold = 1",
        "effect add_gold = 1\nsave x",
        "effect add_gold = 1\rsave x",
        "effect add_gold = 1\u2028save x",
        "effect add_gold = 1; save x",
        "effect;save x",
        "effect name\u200b = 1",
        "effect \U0001f600",
        "effect " + "x" * 600,
        "run",
        "run ../secret.txt",
        "run C:\\secret.txt",
        "run sub/file.txt",
        "run file.py",
        "run a.txt b.txt",
        "run ..txt",
    ],
)
def test_refused_commands(tmp_path, command):
    with pytest.raises(PolicyError):
        make(tmp_path).check_command(command)


def test_person_can_add_a_command_but_not_a_forbidden_one(tmp_path):
    policy = make(tmp_path, commands=("effect", "add_trait"))
    assert policy.check_command("Add_Trait brave") == "Add_Trait brave"
    with pytest.raises(PolicyError):
        policy.check_command("observe")
    for command in FORBIDDEN_COMMANDS:
        with pytest.raises(PolicyError, match="cannot be allowed"):
            make(tmp_path, commands=("effect", command.upper()))
    with pytest.raises(PolicyError, match="first word"):
        make(tmp_path, commands=("add_trait brave",))


@pytest.mark.parametrize(
    "changes",
    [
        {"saves": ()},
        {"saves": ("../MyRealCampaign",)},
        {"saves": ("C:\\x",)},
        {"saves": (" ",)},
        {"max_days": 0},
        {"max_saves": -1},
        {"max_session_minutes": float("inf")},
        {"idle_minutes": float("nan")},
        {"call_seconds": 0},
        {"wait_minutes": -1},
        {"wait_minutes": float("nan")},
    ],
)
def test_invalid_limits(tmp_path, changes):
    with pytest.raises(PolicyError):
        make(tmp_path, **changes)


@pytest.mark.parametrize(
    "name",
    ["", " ", "PK_/../Mine", "PK_\\..\\Mine", "PK_x/Mine", "PK_x:Mine", 'PK_"x', "PK_..", "PK_\n"],
)
@pytest.mark.parametrize("pattern", ["PK_*", "*"])
def test_a_starting_save_is_a_plain_name(tmp_path, pattern, name):
    policy = make(tmp_path, saves=(pattern,))
    assert policy.allows_save("PK_my test-1.0")
    assert not policy.allows_save(name)


def test_saves_days_and_mods(tmp_path):
    policy = make(tmp_path, max_days=30, mods=("mod/a.mod", "mod/b.mod"))
    assert policy.allows_save("pk_test") and not policy.allows_save("MyRealCampaign")
    assert policy.check_days(30) == 30
    for days in (0, 31):
        with pytest.raises(PolicyError):
            policy.check_days(days)
    assert policy.check_mods(None) == ("mod/a.mod", "mod/b.mod")
    assert policy.check_mods([]) == ()
    assert policy.check_mods(["mod/b.mod", "mod/b.mod"]) == ("mod/b.mod",)
    with pytest.raises(PolicyError):
        policy.check_mods(["mod/c.mod"])
    assert not policy.mouse_allowed and policy.output.is_absolute()


@pytest.mark.parametrize(
    "name", ["", "a b", "../x", "a.ck3", "x" * 65, "autosave", "Autosave_1", "last_save", "CON"]
)
def test_refused_save_names(tmp_path, name):
    with pytest.raises(PolicyError):
        make(tmp_path).check_save_name(name)


def test_cleaner_hides_folders_and_invisible_characters():
    clean = Cleaner(
        [
            (Path("/home/someone"), "<home>"),
            (Path("/home/someone/ck3"), "<ck3>"),
        ]
    )
    assert clean("in /home/someone/ck3/logs and /HOME/Someone/x") == "in <ck3>/logs and <home>/x"
    assert clean("in /home/someone\\ck3\\logs") == "in <ck3>\\logs"
    assert clean("/home/someone2/x") == "/home/someone2/x"
    assert clean("a\u200bb\u202ec\x1b[0m\U000e0041\tz\n") == "abc[0m z "
    assert clean("x" * 50, 10) == "x" * 10 + "… (40 more characters)"
    assert clean("x" * 10_000, 10).endswith("(9990 more characters)")


def test_cleaner_bounds_the_total_size_of_lines():
    kept, left_out = Cleaner().lines((f"line {n}" for n in range(1000)), max_chars=200)
    assert 0 < len(kept) < 30 and len(kept) + left_out == 1000


def test_save_values_become_bounded_json():
    block = parse(
        b"a=1 b={ x=1 x=2 x=3 } list={ 1 2 3 } color=rgb { 1 2 3 } date>=1066.1.1 mix={ 5 k=6 }"
    )
    data = to_json_data(block, Cleaner())
    assert data["b"] == {"x": [1, 2, 3]} and data["list"] == [1, 2, 3]
    assert data["color"] == {"rgb": [1, 2, 3]} and list(data["date"]) == [">="]
    assert data["mix"] == {"k": 6, "(values without a key)": [5]}

    big = parse(" ".join(f"k{n}={{ v={{ {'word ' * 30} }} }}" for n in range(3000)).encode())
    text = json.dumps(to_json_data(big, Cleaner()), ensure_ascii=False)
    assert len(text) <= 8000 and "more keys" in text


def test_the_console_key_must_exist(tmp_path):
    with pytest.raises(PolicyError, match="console_scancode"):
        Policy(output=tmp_path, saves=("A",), console_scancode=0x80)
