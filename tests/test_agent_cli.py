"""The ``mcp`` command of the main command line."""

import sys

import pytest

pytest.importorskip("mcp.server.mcpserver", reason="needs the mcp extra")
pytest.importorskip("winreg", reason="the main command line needs Windows")

from puppetking import __main__ as cli
from puppetking.agent import server


def test_mcp_command_passes_its_options_to_the_server(monkeypatch):
    calls = []
    monkeypatch.setattr(server, "main", lambda argv: calls.append(argv) or 0)
    assert cli.main(["mcp", "--save", "A"]) == 0
    assert calls == [["--save", "A"]]


def test_mcp_command_without_the_extra_says_what_to_install(monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "puppetking.agent.server", None)
    assert cli.main(["mcp"]) == 1
    assert capsys.readouterr().err.startswith("error: ")


def test_an_empty_user_folder_is_refused(capsys):
    with pytest.raises(SystemExit):
        cli.main(["mcp", "--save", "A", "--output", "x", "--user-dir", " "])
    assert "the folder is empty" in capsys.readouterr().err
