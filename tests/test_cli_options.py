"""The commands use the same option names, and pytest the same ones behind ``--ck3-``."""

from __future__ import annotations

import re

import pytest

pytest.importorskip("winreg", reason="the main command line needs Windows")

from puppetking import __main__ as cli

COMMANDS = [
    "run",
    "record",
    "selfcheck",
    "errors",
    "find-mod",
    "events",
    "try-events",
    "clean",
    "unpack",
    "mcp",
    "estimate",
    "timings",
    "compare-runs",
]
LAUNCHES = [["run", "a"], ["record", "a.py", "--save", "s"], ["selfcheck", "--save", "s"]]
LAUNCHES.append(["try-events", "--mod", "mod/m.mod", "--save", "s"])


def _help(capsys, *argv: str) -> str:
    with pytest.raises(SystemExit) as stop:
        cli.main([*argv, "--help"])
    assert stop.value.code == 0
    return capsys.readouterr().out


@pytest.mark.parametrize("command", COMMANDS)
def test_commands_do_not_use_the_pytest_prefix(command, capsys):
    if command == "mcp":
        pytest.importorskip("mcp.server.mcpserver", reason="needs the mcp extra")
    assert "--ck3-" not in _help(capsys, command)


def test_keep_only_means_files_to_leave_alone(capsys):
    assert "--keep" in _help(capsys, "clean")
    find_mod = _help(capsys, "find-mod")
    assert "--always-load" in find_mod
    assert not re.search(r"--keep\b", find_mod)


def test_main_help_says_where_to_start(capsys):
    text = _help(capsys)
    assert "Start with 'doctor'" in text
    assert all(re.search(rf"^    {command}\b", text, re.MULTILINE) for command in COMMANDS)


@pytest.mark.parametrize(
    "command", ["run", "record", "selfcheck", "mcp", "restore", "events", "try-events"]
)
def test_the_user_folder_has_one_option_name(command, capsys):
    if command == "mcp":
        pytest.importorskip("mcp.server.mcpserver", reason="needs the mcp extra")
    assert "--user-dir FOLDER" in _help(capsys, command)


@pytest.mark.parametrize("argv", LAUNCHES)
def test_an_empty_user_folder_is_refused(argv, capsys):
    with pytest.raises(SystemExit) as stop:
        cli.main([*argv, "--user-dir", ""])
    assert stop.value.code == 2
    assert "the folder is empty" in capsys.readouterr().err


@pytest.mark.parametrize("argv", LAUNCHES)
@pytest.mark.parametrize("value", ["", "x", "0", "0x80", "-1", "2B"])
def test_a_wrong_console_key_is_refused_before_the_launch(argv, value, capsys):
    with pytest.raises(SystemExit) as stop:
        cli.main([*argv, f"--console-scancode={value}"])
    assert stop.value.code == 2
    assert "is not a key code between" in capsys.readouterr().err


@pytest.mark.parametrize("command", ["run", "record", "selfcheck", "mcp"])
def test_the_console_key_has_one_option_name(command, capsys):
    if command == "mcp":
        pytest.importorskip("mcp.server.mcpserver", reason="needs the mcp extra")
    assert "--console-scancode CODE" in _help(capsys, command)
