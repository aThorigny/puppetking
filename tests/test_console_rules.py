"""Tests for the shared list of console commands that Puppet King must not send."""

from __future__ import annotations

import pytest

from puppetking.agent.policy import FORBIDDEN_COMMANDS
from puppetking.console_rules import (
    EXIT_COMMANDS,
    LOAD_COMMANDS,
    SAVE_COMMANDS,
    command_word,
    split_commands,
)
from puppetking.guardian import Guardian
from puppetking.scenario import ScenarioFileError, parse_scenario


@pytest.mark.parametrize(
    ("command", "parts"),
    [
        (" observe ", ["observe"]),
        ("observe; save x", ["observe", "save x"]),
        ('effect debug_log = "a; b"', ['effect debug_log = "a', "b"]),
        (" ; ;", []),
    ],
)
def test_split_commands(command, parts):
    assert split_commands(command) == parts


def test_command_word():
    assert command_word("  SAVE\u00a0x") == "save"
    assert command_word(" ") == ""
    assert command_word('"Save x"') == command_word("save=x") == "save"
    assert command_word("AI.Enabled") == "ai.enabled"
    assert command_word("save_all") == "save_all"


@pytest.mark.parametrize("command", SAVE_COMMANDS)
def test_the_guardian_refuses_every_command_that_writes_a_save(tmp_path, command):
    assert Guardian(tmp_path / "ck3", tmp_path / "backups").why_not_save(command)


@pytest.mark.parametrize("command", [*SAVE_COMMANDS, *LOAD_COMMANDS, *EXIT_COMMANDS])
def test_scenarios_and_agents_refuse_the_whole_list(command):
    assert command in FORBIDDEN_COMMANDS
    for typed in (command, f"observe; {command}"):
        with pytest.raises(ScenarioFileError):
            parse_scenario(f'[[step]]\nrun = "{typed}"')
