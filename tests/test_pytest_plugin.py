"""The pytest plugin, run on small test suites with ``pytester`` and a fake game."""

from __future__ import annotations

import subprocess
import sys
import types
from pathlib import Path
from typing import ClassVar

import pytest

import puppetking.pytest_plugin as plugin

SRC = Path(__file__).resolve().parents[1] / "src"


class FakeGame:
    """Stands for puppetking.game.Game: records launches and closes."""

    calls: ClassVar[list[tuple]] = []

    @classmethod
    def launch(cls, save, *, output, mods=()):
        cls.calls.append(("launch", save, Path(output), tuple(mods)))
        return cls()

    def close(self):
        FakeGame.calls.append(("close",))


@pytest.fixture
def fake_game(monkeypatch: pytest.MonkeyPatch) -> list[tuple]:
    FakeGame.calls = []
    module = types.ModuleType("puppetking.game")
    module.Game = FakeGame
    monkeypatch.setitem(sys.modules, "puppetking.game", module)
    monkeypatch.delenv(plugin.SAVE_ENV, raising=False)
    return FakeGame.calls


@pytest.fixture
def run(pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch):
    """Run pytest in-process with only this plugin loaded, whatever is installed."""
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")

    def _run(*args: str, ctrl_c: bool = False):
        if ctrl_c:
            return pytester.inline_run("-p", plugin.__name__, *args, no_reraise_ctrlc=True)
        return pytester.runpytest_inprocess("-p", plugin.__name__, *args)

    return _run


TWO_GAME_TESTS = """
def test_one(game):
    assert game is not None

def test_two(game):
    assert game is not None
"""


def test_game_tests_are_skipped_without_run_game(pytester, run, fake_game):
    pytester.makepyfile(
        TWO_GAME_TESTS
        + """
import pytest

@pytest.mark.game
def test_marked():
    pass

def test_offline():
    pass
"""
    )
    result = run("-rs")
    result.assert_outcomes(passed=1, skipped=3)
    result.stdout.fnmatch_lines(["*pass --run-game to run*"])
    assert fake_game == []


def test_run_game_without_save_is_a_usage_error(pytester, run, fake_game):
    pytester.makepyfile(TWO_GAME_TESTS)
    result = run("--run-game")
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(["*--run-game needs a throwaway save*--ck3-save*"])
    assert fake_game == []


def test_save_can_come_from_the_environment(pytester, run, fake_game, monkeypatch):
    monkeypatch.setenv(plugin.SAVE_ENV, "env_save")
    pytester.makepyfile(TWO_GAME_TESTS)
    run("--run-game").assert_outcomes(passed=2)
    assert fake_game[0][1] == "env_save"


def test_one_launch_for_many_tests(pytester, run, fake_game):
    pytester.makepyfile(TWO_GAME_TESTS)
    result = run("--run-game", "--ck3-save", "test_save", "--ck3-mods", "a", "--ck3-mods", "b")
    result.assert_outcomes(passed=2)
    assert fake_game == [
        ("launch", "test_save", pytester.path / "puppetking-results", ("a", "b")),
        ("close",),
    ]


def test_output_folder_option(pytester, run, fake_game):
    pytester.makepyfile(TWO_GAME_TESTS)
    run("--run-game", "--ck3-save", "s", "--ck3-output", "out").assert_outcomes(passed=2)
    assert fake_game[0][2] == pytester.path / "out"


def test_game_is_closed_after_a_failure(pytester, run, fake_game):
    pytester.makepyfile(
        """
def test_fails(game):
    assert False

def test_after(game):
    pass
"""
    )
    run("--run-game", "--ck3-save", "s").assert_outcomes(passed=1, failed=1)
    assert [call[0] for call in fake_game] == ["launch", "close"]


def test_game_is_closed_after_ctrl_c(pytester, run, fake_game):
    pytester.makepyfile(
        """
def test_interrupted(game):
    raise KeyboardInterrupt

def test_never_run(game):
    pass
"""
    )
    result = run("--run-game", "--ck3-save", "s", ctrl_c=True)
    assert result.ret == pytest.ExitCode.INTERRUPTED
    assert [call[0] for call in fake_game] == ["launch", "close"]


def test_tests_using_the_fixture_get_the_game_marker(pytester, run, fake_game):
    pytester.makepyfile(TWO_GAME_TESTS + "\ndef test_offline():\n    pass\n")
    run("-m", "not game").assert_outcomes(passed=1, deselected=2)


OWN_GAME_FIXTURE = """
import pytest

@pytest.fixture
def game():
    return "my own game"
"""


def test_own_game_fixture_runs_without_run_game(pytester, run, fake_game):
    pytester.makeconftest(OWN_GAME_FIXTURE)
    pytester.makepyfile("def test_mine(game):\n    assert game == 'my own game'\n")
    run().assert_outcomes(passed=1)
    run("-m", "not game").assert_outcomes(passed=1)
    run("-m", "game").assert_outcomes(deselected=1)
    assert fake_game == []


PLUGIN_FIXTURE_TESTS = """
import pytest

@pytest.fixture
def world(game):
    return game

def test_direct(game):
    pass

def test_through_fixture(world):
    pass

def test_offline():
    pass
"""


def test_plugin_fixture_directly_or_through_a_fixture_is_marked(pytester, run, fake_game):
    pytester.makepyfile(PLUGIN_FIXTURE_TESTS)
    run().assert_outcomes(passed=1, skipped=2)
    run("-m", "not game").assert_outcomes(passed=1, deselected=2)
    assert fake_game == []


def test_conftest_game_requesting_the_plugin_one_is_marked(pytester, run, fake_game):
    pytester.makeconftest(
        """
import pytest

@pytest.fixture
def game(game):
    return game
"""
    )
    pytester.makepyfile("def test_wrapped(game):\n    pass\n\ndef test_offline():\n    pass\n")
    run().assert_outcomes(passed=1, skipped=1)
    run("-m", "not game").assert_outcomes(passed=1, deselected=1)
    assert fake_game == []


def test_explicit_marker_is_still_skipped(pytester, run, fake_game):
    pytester.makeconftest(OWN_GAME_FIXTURE)
    pytester.makepyfile(
        """
import pytest

@pytest.mark.game
def test_marked():
    pass

@pytest.mark.game
def test_marked_with_own_fixture(game):
    pass
"""
    )
    run().assert_outcomes(skipped=2)
    run("-m", "not game").assert_outcomes(deselected=2)
    assert fake_game == []


def test_loading_the_plugin_imports_no_windows_module():
    code = (
        "import sys; sys.path.insert(0, sys.argv[1]); "
        "import puppetking.pytest_plugin; "
        "loaded = [m for m in ('puppetking.game', 'puppetking.keys', 'puppetking.mouse', "
        "'puppetking.screen') if m in sys.modules]; "
        "print(loaded); sys.exit(1 if loaded else 0)"
    )
    done = subprocess.run(
        [sys.executable, "-c", code, str(SRC)], capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stdout + done.stderr


def test_package_names_are_still_importable():
    import puppetking

    assert puppetking.Game.__name__ == "Game"
    assert set(puppetking.__all__) == set(puppetking._EXPORTS) | {"__version__"}
    assert set(puppetking.__all__) <= set(dir(puppetking))
    with pytest.raises(AttributeError):
        puppetking.not_a_name  # noqa: B018
