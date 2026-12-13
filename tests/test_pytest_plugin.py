"""The pytest plugin, run on small test suites with ``pytester`` and a fake game."""

from __future__ import annotations

import subprocess
import sys
import types
from contextlib import contextmanager
from pathlib import Path
from typing import ClassVar

import pytest

import puppetking.pytest_plugin as plugin
from puppetking.guardian import Report

SRC = Path(__file__).resolve().parents[1] / "src"


class FakeGame:
    """Stands for puppetking.game.Game: records launches, steps, commands and closes."""

    calls: ClassVar[list[tuple]] = []
    launch_error: ClassVar[Exception | None] = None
    close_error: ClassVar[Exception | None] = None

    def __init__(self, output: Path):
        self.output = Path(output)
        self.date: str | None = "1066.9.15"
        self.report: Report | None = None
        self.history: list[types.SimpleNamespace] = []
        self.current_step: str | None = None
        self.screen = types.SimpleNamespace(captures=[])

    @classmethod
    def launch(cls, save, *, output, mods=()):
        cls.calls.append(("launch", save, Path(output), tuple(mods)))
        if cls.launch_error is not None:
            raise cls.launch_error
        return cls(Path(output))

    @contextmanager
    def step(self, name: str):
        previous = self.current_step
        self.current_step = name
        try:
            yield
        finally:
            self.current_step = previous

    def run(self, command: str) -> None:
        self.history.append(
            types.SimpleNamespace(time=0.0, command=command, step=self.current_step)
        )

    def close(self):
        FakeGame.calls.append(("close",))
        if FakeGame.close_error is not None:
            raise FakeGame.close_error
        self.report = Report()
        return self.report


@pytest.fixture
def fake_game(monkeypatch: pytest.MonkeyPatch) -> list[tuple]:
    FakeGame.calls = []
    FakeGame.launch_error = None
    FakeGame.close_error = None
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


def test_run_game_writes_markdown_report(pytester, run, fake_game):
    pytester.makepyfile(
        """
import types

def test_passes(game):
    game.run("observe")

def test_fails(game):
    game.run("tick_day 1")
    cap = game.output / "captures" / "failure_1.png"
    game.screen.captures.append(
        types.SimpleNamespace(time=0.0, path=cap, step=game.current_step)
    )
    assert False, f"boom in {game.output}"
"""
    )
    result = run("--run-game", "--ck3-save", "test_save")
    result.assert_outcomes(passed=1, failed=1)
    result.stdout.fnmatch_lines(["*Puppet King report: puppetking-results/report.md*"])

    report_path = pytester.path / "puppetking-results" / "report.md"
    assert report_path.is_file()
    content = report_path.read_text(encoding="utf-8")

    assert "- Save: test_save" in content
    assert "- Results: 1 passed, 1 failed, 0 skipped, 0 error" in content
    assert str(pytester.path) not in content
    assert pytester.path.as_posix() not in content

    sections = content.split("\n### ")
    passed_section = next(s for s in sections if "test_passes" in s.splitlines()[0])
    failed_section = next(s for s in sections if "test_fails" in s.splitlines()[0])

    assert "Status: passed" in passed_section
    assert "`observe`" in passed_section
    assert "`tick_day 1`" not in passed_section

    assert "Status: failed" in failed_section
    assert "`tick_day 1`" in failed_section
    assert "`observe`" not in failed_section
    assert "[failure_1.png](<captures/failure_1.png>)" in failed_section
    assert "AssertionError" in failed_section


def test_no_report_without_run_game(pytester, run, fake_game):
    pytester.makepyfile(TWO_GAME_TESTS + "\ndef test_offline():\n    pass\n")
    run().assert_outcomes(passed=1, skipped=2)
    assert not (pytester.path / "puppetking-results" / "report.md").exists()


def test_launch_failure_still_writes_report(pytester, run, fake_game):
    FakeGame.launch_error = RuntimeError("save file not found")
    pytester.makepyfile(TWO_GAME_TESTS)
    result = run("--run-game", "--ck3-save", "missing_save")
    result.assert_outcomes(errors=2)

    report_path = pytester.path / "puppetking-results" / "report.md"
    assert report_path.is_file()
    content = report_path.read_text(encoding="utf-8")
    assert "Launch error: RuntimeError: save file not found" in content
    assert "## Guardian\n\nthe game did not start" in content
    assert "Nothing to report." not in content
    assert str(pytester.path) not in content


def test_close_failure_writes_report_with_guardian_unavailable(pytester, run, fake_game):
    FakeGame.close_error = RuntimeError("window stuck")
    pytester.makepyfile("def test_ok(game):\n    pass\n")
    result = run("--run-game", "--ck3-save", "s")
    result.assert_outcomes(passed=1, errors=1)

    report_path = pytester.path / "puppetking-results" / "report.md"
    assert report_path.is_file()
    content = report_path.read_text(encoding="utf-8")
    assert "## Guardian\n\nthe game did not close cleanly: RuntimeError: window stuck" in content
    assert "Nothing to report." not in content


def test_report_write_error_does_not_mask_test_failure(pytester, run, fake_game, monkeypatch):
    def _fail_write(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(plugin, "write_report", _fail_write)
    pytester.makepyfile("def test_fails(game):\n    assert False\n")
    result = run("--run-game", "--ck3-save", "s")
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(["*Puppet King report failed: OSError: disk full*"])


def test_xfail_and_xpass_are_recorded_in_report(pytester, run, fake_game):
    pytester.makepyfile(
        """
import pytest

@pytest.mark.xfail(reason="known bug")
def test_expected_fail(game):
    assert False

@pytest.mark.xfail(reason="now passes")
def test_unexpected_pass(game):
    assert True
"""
    )
    result = run("--run-game", "--ck3-save", "s")
    result.assert_outcomes(xfailed=1, xpassed=1)

    content = (pytester.path / "puppetking-results" / "report.md").read_text(encoding="utf-8")
    assert "- Results: 0 passed, 0 failed, 0 skipped, 0 error, 1 xfailed, 1 xpassed" in content
    assert "Status: xfailed" in content
    assert "Status: xpassed" in content


def test_collect_only_does_not_write_report(pytester, run, fake_game):
    pytester.makepyfile(TWO_GAME_TESTS)
    result = run("--run-game", "--ck3-save", "s", "--collect-only")
    assert result.ret == pytest.ExitCode.OK
    assert not (pytester.path / "puppetking-results" / "report.md").exists()
