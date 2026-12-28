"""The pytest plugin, run on small test suites with ``pytester`` and a fake game."""

from __future__ import annotations

import json
import re
import subprocess
import sys
import types
from contextlib import contextmanager
from pathlib import Path
from typing import ClassVar
from xml.etree import ElementTree

import pytest
from fake_tiger import remark

import puppetking.pytest_plugin as plugin
from puppetking import tiger as tiger_mod
from puppetking import trace
from puppetking.guardian import Report
from puppetking.measured_versions import describe_version

SRC = Path(__file__).resolve().parents[1] / "src"


class _FakeProcess:
    def __init__(self, returncode: int | None = None) -> None:
        self.returncode = returncode

    def poll(self) -> int | None:
        return self.returncode


class FakeImage:
    """The part of a Pillow image that Puppet King uses, saved as a few text bytes."""

    def __init__(self, content: str, width: int = 1920, height: int = 1080) -> None:
        self.content = content
        self.width = width
        self.height = height

    def resize(self, size: tuple[int, int]) -> FakeImage:
        return FakeImage(self.content, *size)

    def save(self, path, *, format: str, quality: int) -> None:
        Path(path).write_text(
            f"{format} {quality} {self.width}x{self.height} {self.content}", encoding="utf-8"
        )


class FakeScreen:
    """Stands for puppetking.screen.Screen: numbered synthetic images."""

    error: ClassVar[Exception | None] = None
    errors_left: ClassVar[int] = 0
    taken: ClassVar[int] = 0

    def __init__(self) -> None:
        self.captures: list = []

    def capture(self) -> FakeImage:
        FakeGame.order.append("capture")
        if FakeScreen.errors_left:
            FakeScreen.errors_left -= 1
            raise RuntimeError("no frame")
        if FakeScreen.error is not None:
            raise FakeScreen.error
        FakeScreen.taken += 1
        return FakeImage(f"image {FakeScreen.taken}")


class FakeGame:
    """Stands for puppetking.game.Game: records launches, steps, commands and closes."""

    calls: ClassVar[list[tuple]] = []
    launch_error: ClassVar[Exception | None] = None
    close_error: ClassVar[Exception | None] = None
    save_error: ClassVar[Exception | None] = None
    process_returncode: ClassVar[int | None] = None
    saves_dir: ClassVar[Path | None] = None
    user_dir: ClassVar[Path | None] = None
    error_lines: ClassVar[list[str]] = []
    close_error_lines: ClassVar[list[str]] = []
    reload_error: ClassVar[Exception | None] = None
    reload_error_lines: ClassVar[list[str]] = []
    series: ClassVar[object | None] = None
    cleanup: ClassVar[object | None] = None
    timing_records: ClassVar[list] = []
    timing_events: ClassVar[list[tuple]] = []
    order: ClassVar[list[str]] = []

    def __init__(self, output: Path):
        self.output = Path(output)
        self.date: str | None = "1066.9.15"
        self.report: Report | None = None
        self.history: list[types.SimpleNamespace] = []
        self._saves_written: list[Path] = []
        self.current_step: str | None = None
        self.current_step_path: tuple[str, ...] = ()
        self.screen = FakeScreen()
        self.debug_log = types.SimpleNamespace(lines=[], read=lambda: [])
        self._listeners: list = []
        self._shortcuts_sent = 0
        self.mouse = types.SimpleNamespace(loan_changes=0)
        self._depth = 0
        self.process = _FakeProcess(FakeGame.process_returncode)
        self.guardian = types.SimpleNamespace(
            saves_dir=FakeGame.saves_dir or (self.output / "_fake_saves"),
            user_dir=FakeGame.user_dir,
        )

    @classmethod
    def launch(
        cls, save, *, output, mods=(), options=(), series=None, cleanup=None, user_dir=None,
        console_scancode=0x29,
        wait=None,
    ):
        cls.calls.append(("launch", save, Path(output), tuple(mods), tuple(options)))
        cls.series = series
        cls.cleanup = cleanup
        cls.wanted_user_dir = user_dir
        cls.console_scancode = console_scancode
        cls.wanted_wait = wait
        cls.timing_events.append(("launch", getattr(series, "current_scenario", None)))
        if cls.launch_error is not None:
            raise cls.launch_error
        return cls(Path(output))

    @property
    def timings(self) -> tuple:
        return tuple(FakeGame.timing_records)

    def timed(self, kind: str, label: str, seconds: float, slow: bool = False) -> None:
        """Record a timed step the way Game does: tagged with the open scenario."""
        series = FakeGame.series
        FakeGame.timing_records.append(
            types.SimpleNamespace(
                kind=kind,
                label=label,
                seconds=seconds,
                slow=slow,
                scenario=getattr(series, "current_scenario", None),
            )
        )

    @contextmanager
    def _action(self, kind: str, label: str):
        """Tell the listeners about an action, the way Game._timed does."""
        extra: dict = {}
        if self._depth:
            yield extra
            return
        self._depth = 1
        for listener in self._listeners:
            listener.on_action_start(kind, label)
        error = None
        try:
            yield extra
        except BaseException as exc:
            error = exc
            raise
        finally:
            self._depth = 0
            record = types.SimpleNamespace(seconds=1.5, slow=None)
            for listener in self._listeners:
                listener.on_action_end(record, error, extra)

    @contextmanager
    def step(self, name: str):
        previous = self.current_step
        previous_path = self.current_step_path
        self.current_step = name
        self.current_step_path = (*previous_path, name)
        try:
            yield
        finally:
            self.current_step = previous
            self.current_step_path = previous_path

    def run(self, command: str) -> None:
        with self._action("run", command):
            self._run(command)

    def advance(self, days: int, error: Exception | None = None) -> None:
        with self._action("advance", f"advance {days}") as extra:
            extra["days"] = days
            self.run(f"tick_day {days}")
            if error is not None:
                self.date = None
                raise error
            self.date = f"1066.9.{15 + days}"

    def wait(self, days: int, error: Exception | None = None) -> None:
        with self._action("wait", "wait_until something") as extra:
            extra["days"] = days
            for _ in range(days):
                self.advance(1)
            if error is not None:
                raise error

    def _run(self, command: str) -> None:
        self.history.append(
            types.SimpleNamespace(
                time=0.0,
                command=command,
                step=self.current_step,
                step_path=self.current_step_path,
            )
        )
        self.debug_log.lines += [
            f"[00:00:01][C][console.cpp:1]: Running console command: {command}",
            f"[00:00:01][C][console.cpp:2]: console_success: did {command}",
        ]
        if command.startswith("err:"):
            FakeGame.error_lines.append(command.removeprefix("err:"))

    def errors(self) -> list[str]:
        return list(FakeGame.error_lines)

    def reload(self) -> None:
        FakeGame.calls.append(("reload", self.current_step_path))
        with self._action("reload", "reload s"):
            self.run("reload_probe")
            FakeGame.error_lines.extend(FakeGame.reload_error_lines)
            if FakeGame.reload_error is not None:
                raise FakeGame.reload_error

    def save(self, name: str, timeout: float = 300, *, check_date: bool = True) -> Path:
        FakeGame.calls.append(("save", name, timeout, check_date))
        FakeGame.order.append("save")
        with self._action("save", f"save {name}") as extra:
            self.run(f"save {name}")
            if FakeGame.save_error is not None:
                raise FakeGame.save_error
            self.output.mkdir(parents=True, exist_ok=True)
            path = self.output / f"{name}.ck3"
            path.write_bytes(b"fake save\n")
            self._saves_written.append(path)
            extra.update(save=name, size_bytes=10)
        return path

    def close(self):
        FakeGame.calls.append(("close",))
        if FakeGame.series is not None:
            FakeGame.timing_events.append(("close", FakeGame.series.current_scenario))
        if FakeGame.close_error_lines:
            FakeGame.error_lines.extend(FakeGame.close_error_lines)
        if FakeGame.close_error is not None:
            raise FakeGame.close_error
        self.report = Report()
        return self.report


@pytest.fixture
def fake_game(monkeypatch: pytest.MonkeyPatch) -> list[tuple]:
    FakeGame.calls = []
    FakeGame.launch_error = None
    FakeGame.close_error = None
    FakeGame.save_error = None
    FakeGame.process_returncode = None
    FakeGame.saves_dir = None
    FakeGame.user_dir = None
    FakeGame.error_lines = []
    FakeGame.close_error_lines = []
    FakeGame.reload_error = None
    FakeGame.reload_error_lines = []
    FakeGame.series = None
    FakeGame.timing_records = []
    FakeGame.timing_events = []
    FakeGame.order = []
    FakeScreen.error = None
    FakeScreen.taken = 0
    FakeScreen.errors_left = 0
    monkeypatch.setattr(trace, "SETTLE_SECONDS", dict.fromkeys(trace.SETTLE_SECONDS, 0))
    monkeypatch.setattr(plugin, "missing_screen_modules", list)
    module = types.ModuleType("puppetking.game")
    module.Game = FakeGame
    monkeypatch.setitem(sys.modules, "puppetking.game", module)
    monkeypatch.delenv(plugin.SAVE_ENV, raising=False)
    return FakeGame.calls


@pytest.fixture
def run(pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch):
    """Run pytest in-process with only this plugin loaded, whatever is installed."""
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.setenv("LOCALAPPDATA", str(pytester.path / "_localappdata"))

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
        ("launch", "test_save", pytester.path / "puppetking-results", ("a", "b"), ()),
        ("close",),
    ]


def test_output_folder_option(pytester, run, fake_game):
    pytester.makepyfile(TWO_GAME_TESTS)
    run("--run-game", "--ck3-save", "s", "--ck3-output", "out").assert_outcomes(passed=2)
    assert fake_game[0][2] == pytester.path / "out"


def test_ck3_options_passed_to_launch_in_order(pytester, run, fake_game):
    pytester.makepyfile(TWO_GAME_TESTS)
    result = run(
        "--run-game",
        "--ck3-save",
        "test_save",
        "--ck3-option=-userdir=C:/ck3-test/user/",
        "--ck3-option=-debug_mode",
    )
    result.assert_outcomes(passed=2)
    assert fake_game == [
        (
            "launch",
            "test_save",
            pytester.path / "puppetking-results",
            (),
            ("-userdir=C:/ck3-test/user/", "-debug_mode"),
        ),
        ("close",),
    ]


def test_ck3_options_defaults_to_empty_tuple(pytester, run, fake_game):
    pytester.makepyfile(TWO_GAME_TESTS)
    result = run("--run-game", "--ck3-save", "test_save")
    result.assert_outcomes(passed=2)
    assert fake_game[0][4] == ()


def test_ck3_options_fixture_returns_tuple(pytester, run, fake_game):
    pytester.makepyfile(
        """
def test_fixture_value(ck3_options):
    assert ck3_options == ("-userdir=C:/ck3-test/user/", "-debug_mode")
"""
    )
    result = run(
        "--ck3-option=-userdir=C:/ck3-test/user/",
        "--ck3-option=-debug_mode",
    )
    result.assert_outcomes(passed=1)
    assert fake_game == []


def test_console_scancode_option(pytester, run, fake_game):
    pytester.makepyfile(TWO_GAME_TESTS)
    for given, used in {"0x2B": 0x2B, "43": 43, "0x29": 0x29}.items():
        run("--run-game", "--ck3-save", "s", "--ck3-console-scancode", given)
        assert FakeGame.console_scancode == used
    fake_game.clear()
    for wrong in ("0x80", "0", "key"):
        result = run("--run-game", "--ck3-save", "s", "--ck3-console-scancode", wrong)
        assert result.ret == pytest.ExitCode.USAGE_ERROR
    assert fake_game == []


def test_wait_option(pytester, run, fake_game):
    pytester.makepyfile(TWO_GAME_TESTS)
    for options, used in (((), None), (("--ck3-wait", "1.5"), 90.0), (("--ck3-wait", "0"), 0.0)):
        run("--run-game", "--ck3-save", "s", *options)
        assert FakeGame.wanted_wait == used
    fake_game.clear()
    for wrong in ("-1", "soon", "nan", "inf"):
        result = run("--run-game", "--ck3-save", "s", f"--ck3-wait={wrong}")
        assert result.ret == pytest.ExitCode.USAGE_ERROR
    assert fake_game == []


def test_user_dir_option(pytester, run, fake_game):
    pytester.makepyfile(TWO_GAME_TESTS)
    run("--run-game", "--ck3-save", "s", "--ck3-user-dir", "user").assert_outcomes(passed=2)
    assert FakeGame.wanted_user_dir == pytester.path / "user"
    run("--run-game", "--ck3-save", "s").assert_outcomes(passed=2)
    assert FakeGame.wanted_user_dir is None
    result = run("--run-game", "--ck3-save", "s", "--ck3-user-dir=")
    assert result.ret == pytest.ExitCode.USAGE_ERROR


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
    assert [call[0] for call in fake_game] == ["launch", "save", "close"]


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
    done = subprocess.run(  # noqa: S603  fixed argument list, no shell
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


def test_failure_save_on_failed_test(pytester, run, fake_game):
    pytester.makepyfile(
        """
def test_boom(game):
    game.run("observe")
    assert False
"""
    )
    result = run("--run-game", "--ck3-save", "s")
    result.assert_outcomes(failed=1)

    save_calls = [call for call in fake_game if call[0] == "save"]
    assert len(save_calls) == 1
    save_name = save_calls[0][1]
    assert save_calls[0][2] == plugin.FAILURE_SAVE_TIMEOUT
    assert save_calls[0][3] is False
    assert save_name.startswith("failure_")
    assert save_name.endswith("_001")
    assert (pytester.path / "puppetking-results" / f"{save_name}.ck3").is_file()

    content = (pytester.path / "puppetking-results" / "report.md").read_text(encoding="utf-8")
    assert f"Failure save: [{save_name}.ck3](<{save_name}.ck3>)" in content
    assert f"- `save {save_name}`" in content.splitlines()


def test_no_failure_save_on_passing_test(pytester, run, fake_game):
    pytester.makepyfile(TWO_GAME_TESTS)
    result = run("--run-game", "--ck3-save", "s")
    result.assert_outcomes(passed=2)

    assert [call for call in fake_game if call[0] == "save"] == []
    content = (pytester.path / "puppetking-results" / "report.md").read_text(encoding="utf-8")
    assert "Failure save:" not in content
    assert "No failure save:" not in content


def test_two_failed_tests_get_distinct_failure_saves(pytester, run, fake_game):
    pytester.makepyfile(
        """
def test_first(game):
    assert False

def test_second(game):
    assert False
"""
    )
    result = run("--run-game", "--ck3-save", "s")
    result.assert_outcomes(failed=2)

    save_names = [call[1] for call in fake_game if call[0] == "save"]
    assert len(save_names) == 2
    assert save_names[0] != save_names[1]
    assert save_names[0].endswith("_001")
    assert save_names[1].endswith("_002")

    content = (pytester.path / "puppetking-results" / "report.md").read_text(encoding="utf-8")
    for name in save_names:
        assert f"Failure save: [{name}.ck3](<{name}.ck3>)" in content


def test_no_failure_save_when_game_process_exited(pytester, run, fake_game):
    pytester.makepyfile(
        """
def test_crashed(game):
    game.process.returncode = 1
    assert False
"""
    )
    result = run("--run-game", "--ck3-save", "s")
    result.assert_outcomes(failed=1)

    assert [call for call in fake_game if call[0] == "save"] == []
    content = (pytester.path / "puppetking-results" / "report.md").read_text(encoding="utf-8")
    assert (
        "No failure save: the game process had exited (code 1), so no save could be written"
        in content
    )


def test_failure_save_error_does_not_mask_test_failure(pytester, run, fake_game):
    FakeGame.save_error = RuntimeError("save timed out")
    pytester.makepyfile(
        """
def test_original_assertion(game):
    assert 1 == 2, "original test assertion message"
"""
    )
    result = run("--run-game", "--ck3-save", "s")
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(
        [
            "*original test assertion message*",
            "*Puppet King failure save*",
            "*saving failed: RuntimeError: save timed out*",
        ]
    )

    content = (pytester.path / "puppetking-results" / "report.md").read_text(encoding="utf-8")
    assert "No failure save: saving failed: RuntimeError: save timed out" in content
    assert "original test assertion message" in content


def test_no_failure_save_option_disables_saving(pytester, run, fake_game):
    pytester.makepyfile("def test_fails(game):\n    assert False\n")
    result = run("--run-game", "--ck3-save", "s", "--ck3-no-failure-save")
    result.assert_outcomes(failed=1)

    assert [call for call in fake_game if call[0] == "save"] == []
    content = (pytester.path / "puppetking-results" / "report.md").read_text(encoding="utf-8")
    assert "Failure save:" not in content
    assert "No failure save:" not in content


def test_failure_save_name_sanitizes_bounds_and_numbers():
    name = plugin._failure_save_name("tests/test_mod.py::test_param[a / b:c__d]", 1)
    assert name == "failure_tests_test_mod_py_test_param_a_b_c_d_001"
    assert re.fullmatch(r"[A-Za-z0-9_-]+", name)

    long_nodeid = "tests/" + "a" * 100 + "::test_very_long"
    bounded = plugin._failure_save_name(long_nodeid, 12)
    assert bounded.startswith("failure_")
    assert bounded.endswith("_012")
    middle = bounded.removeprefix("failure_").removesuffix("_012")
    assert len(middle) <= 60
    assert re.fullmatch(r"[A-Za-z0-9_-]+", bounded)

    fallback = plugin._failure_save_name(":::", 3)
    assert fallback == "failure_test_003"


def test_failure_save_skips_existing_names_in_output_and_saves_dir(pytester, run, fake_game):
    pytester.makepyfile(
        test_collision="""
def test_boom(game):
    assert False

def test_boom_two(game):
    assert False
"""
    )
    output_dir = pytester.path / "puppetking-results"
    output_dir.mkdir(parents=True, exist_ok=True)
    saves_dir = pytester.path / "ck3_saves"
    saves_dir.mkdir(parents=True, exist_ok=True)
    FakeGame.saves_dir = saves_dir

    nodeid = "test_collision.py::test_boom"
    existing_out = output_dir / f"{plugin._failure_save_name(nodeid, 1)}.ck3"
    existing_out.write_text("old output save\n", encoding="utf-8")
    existing_game = saves_dir / f"{plugin._failure_save_name(nodeid, 2)}.ck3"
    existing_game.write_text("old game save\n", encoding="utf-8")

    result = run("--run-game", "--ck3-save", "s")
    result.assert_outcomes(failed=2)

    save_names = [call[1] for call in fake_game if call[0] == "save"]
    assert save_names == [
        plugin._failure_save_name("test_collision.py::test_boom", 3),
        plugin._failure_save_name("test_collision.py::test_boom_two", 4),
    ]
    assert existing_out.read_text(encoding="utf-8") == "old output save\n"
    assert existing_game.read_text(encoding="utf-8") == "old game save\n"
    for name in save_names:
        assert (output_dir / f"{name}.ck3").is_file()


def test_failure_save_skipped_after_earlier_save_error(pytester, run, fake_game):
    FakeGame.save_error = RuntimeError("save timed out")
    pytester.makepyfile(
        """
def test_first(game):
    assert False

def test_second(game):
    assert False
"""
    )
    result = run("--run-game", "--ck3-save", "s")
    result.assert_outcomes(failed=2)

    save_calls = [call for call in fake_game if call[0] == "save"]
    assert len(save_calls) == 1
    assert save_calls[0][2] == plugin.FAILURE_SAVE_TIMEOUT
    assert save_calls[0][3] is False

    content = (pytester.path / "puppetking-results" / "report.md").read_text(encoding="utf-8")
    sections = content.split("\n### ")
    first_section = next(s for s in sections if "test_first" in s.splitlines()[0])
    second_section = next(s for s in sections if "test_second" in s.splitlines()[0])

    assert "No failure save: saving failed: RuntimeError: save timed out" in first_section
    assert "No failure save: skipped: an earlier failure save failed" in second_section


def test_xfail_and_strict_xpass_failure_save(pytester, run, fake_game):
    pytester.makepyfile(
        """
import pytest

@pytest.mark.xfail(reason="known bug")
def test_expected_fail(game):
    assert False

@pytest.mark.xfail(strict=True, reason="must fail")
def test_strict_xpass(game):
    assert True
"""
    )
    result = run("--run-game", "--ck3-save", "s")
    result.assert_outcomes(xfailed=1, failed=1)

    save_calls = [call for call in fake_game if call[0] == "save"]
    assert len(save_calls) == 1
    save_name = save_calls[0][1]
    assert "test_strict_xpas" in save_name  # node id is cut to 60 characters

    content = (pytester.path / "puppetking-results" / "report.md").read_text(encoding="utf-8")
    assert "- Results: 0 passed, 1 failed, 0 skipped, 0 error, 1 xfailed" in content
    sections = content.split("\n### ")
    xfail_section = next(s for s in sections if "test_expected_fail" in s.splitlines()[0])
    xpass_section = next(s for s in sections if "test_strict_xpass" in s.splitlines()[0])

    assert "Status: xfailed" in xfail_section
    assert "Failure save:" not in xfail_section
    assert "No failure save:" not in xfail_section

    assert "Status: failed" in xpass_section
    assert f"Failure save: [{save_name}.ck3](<{save_name}.ck3>)" in xpass_section


def test_game_errors_attributed_per_test_in_report(pytester, run, fake_game):
    pytester.makepyfile(
        """
def test_one(game):
    game.run("err:bad event in test_one")

def test_two(game):
    game.run("observe")
"""
    )
    result = run("--run-game", "--ck3-save", "s")
    result.assert_outcomes(passed=2)

    content = (pytester.path / "puppetking-results" / "report.md").read_text(encoding="utf-8")
    assert "## Game errors during loading" not in content

    sections = content.split("\n### ")
    one_section = next(s for s in sections if "test_one" in s.splitlines()[0])
    two_section = next(s for s in sections if "test_two" in s.splitlines()[0])

    assert "#### Game errors" in one_section
    assert "bad event in test_one" in one_section
    assert "#### Game errors" not in two_section
    assert "bad event in test_one" not in two_section


def test_loading_errors_reported_separately_and_not_attributed_to_tests(pytester, run, fake_game):
    FakeGame.error_lines = ["load err 1", "load err 2"]
    pytester.makepyfile(TWO_GAME_TESTS)

    result = run("--run-game", "--ck3-save", "s", "--ck3-fail-on-errors")
    result.assert_outcomes(passed=2)

    content = (pytester.path / "puppetking-results" / "report.md").read_text(encoding="utf-8")
    assert "## Game errors during loading" in content
    assert "2 new line(s) in error.log while the save was loading." in content
    assert "load err 1\nload err 2" in content

    sections = content.split("\n### ")
    one_section = next(s for s in sections if "test_one" in s.splitlines()[0])
    two_section = next(s for s in sections if "test_two" in s.splitlines()[0])
    assert "#### Game errors" not in one_section
    assert "#### Game errors" not in two_section


def test_fail_on_errors_fails_only_test_with_new_errors(pytester, run, fake_game):
    pytester.makepyfile(
        """
def test_noisy(game):
    game.run("err:script error 1")
    game.run("err:script error 2")

def test_clean(game):
    game.run("observe")
"""
    )
    result = run("--run-game", "--ck3-save", "s", "--ck3-fail-on-errors")
    result.assert_outcomes(passed=1, failed=1)
    result.stdout.fnmatch_lines(
        [
            "*2 new line(s) in the game's error.log during call*",
            "*script error 1*",
        ]
    )

    save_calls = [call for call in fake_game if call[0] == "save"]
    assert len(save_calls) == 1

    content = (pytester.path / "puppetking-results" / "report.md").read_text(encoding="utf-8")
    sections = content.split("\n### ")
    noisy_section = next(s for s in sections if "test_noisy" in s.splitlines()[0])
    clean_section = next(s for s in sections if "test_clean" in s.splitlines()[0])

    assert "Status: failed" in noisy_section
    assert "Failure save:" in noisy_section
    assert "#### Game errors" in noisy_section
    assert "script error 1\nscript error 2" in noisy_section

    assert "Status: passed" in clean_section
    assert "#### Game errors" not in clean_section


def test_fail_on_errors_preserves_original_failure_message(pytester, run, fake_game):
    pytester.makepyfile(
        """
def test_both(game):
    game.run("err:script error")
    assert False, "original assertion"
"""
    )
    result = run("--run-game", "--ck3-save", "s", "--ck3-fail-on-errors")
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(["*original assertion*"])

    content = (pytester.path / "puppetking-results" / "report.md").read_text(encoding="utf-8")
    assert "#### Game errors" in content
    assert "script error" in content
    assert "original assertion" in content
    assert "new line(s) in the game's error.log" not in content


def test_game_without_errors_method_does_not_crash(pytester, run, fake_game, monkeypatch):
    monkeypatch.delattr(FakeGame, "errors")
    pytester.makepyfile(TWO_GAME_TESTS)

    result = run("--run-game", "--ck3-save", "s", "--ck3-fail-on-errors")
    result.assert_outcomes(passed=2)

    content = (pytester.path / "puppetking-results" / "report.md").read_text(encoding="utf-8")
    assert "Game errors" not in content


def test_shutdown_errors_reported_separately_and_do_not_fail_tests(pytester, run, fake_game):
    FakeGame.close_error_lines = ["shutdown err 1"]
    pytester.makepyfile(TWO_GAME_TESTS)

    result = run("--run-game", "--ck3-save", "s", "--ck3-fail-on-errors")
    result.assert_outcomes(passed=2)

    content = (pytester.path / "puppetking-results" / "report.md").read_text(encoding="utf-8")
    assert "## Game errors during shutdown" in content
    assert "1 new line(s) in error.log while the game was closing." in content
    assert "shutdown err 1" in content

    sections = content.split("\n### ")
    one_section = next(s for s in sections if "test_one" in s.splitlines()[0])
    two_section = next(s for s in sections if "test_two" in s.splitlines()[0])
    assert "#### Game errors" not in one_section
    assert "#### Game errors" not in two_section
    assert "shutdown err 1" not in one_section
    assert "shutdown err 1" not in two_section


def test_fail_on_errors_fails_setup_when_fixture_logs_error(pytester, run, fake_game):
    pytester.makepyfile(
        """
import pytest

@pytest.fixture
def prepared(game):
    game.run("err:setup boom")
    return game

def test_with_noisy_setup(prepared):
    assert False, "test body should not run"
"""
    )

    result = run("--run-game", "--ck3-save", "s", "--ck3-fail-on-errors")
    result.assert_outcomes(errors=1)
    result.stdout.fnmatch_lines(
        [
            "*1 new line(s) in the game's error.log during setup*",
            "*setup boom*",
        ]
    )

    content = (pytester.path / "puppetking-results" / "report.md").read_text(encoding="utf-8")
    assert "Status: error" in content
    assert "#### Game errors" in content
    assert "setup boom" in content
    assert "test body should not run" not in content


def _setup_fake_mod(base: Path) -> Path:
    user_dir = base / "ck3_user"
    mod_root = user_dir / "mod" / "my_mod"
    script = mod_root / "common" / "scripted_effects" / "a.txt"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text("# effect\n", encoding="utf-8")
    descriptor = user_dir / "mod" / "my_mod.mod"
    descriptor.write_text('name="My Mod"\npath="mod/my_mod"\n', encoding="utf-8")
    return user_dir


def test_mod_loading_errors_ignored_without_option(pytester, run, fake_game):
    FakeGame.user_dir = _setup_fake_mod(pytester.path)
    FakeGame.error_lines = [
        'Error: "bad" in file: "common/scripted_effects/a.txt" near line: 2',
    ]
    pytester.makepyfile(TWO_GAME_TESTS)

    result = run("--run-game", "--ck3-save", "s", "--ck3-mods", "mod/my_mod.mod")
    assert result.ret == 0
    result.assert_outcomes(passed=2)

    content = (pytester.path / "puppetking-results" / "report.md").read_text(encoding="utf-8")
    assert "## Mod errors during loading" not in content


def test_fail_on_mod_loading_errors_fails_run_without_failing_tests(pytester, run, fake_game):
    FakeGame.user_dir = _setup_fake_mod(pytester.path)
    mod_line = 'Error: "bad" in file: "common/scripted_effects/a.txt" near line: 2'
    vanilla_line = 'Error: "base" in file: "common/other/vanilla.txt" near line: 9'
    FakeGame.error_lines = [vanilla_line, mod_line]
    pytester.makepyfile(TWO_GAME_TESTS)

    result = run(
        "--run-game",
        "--ck3-save",
        "s",
        "--ck3-mods",
        "mod/my_mod.mod",
        "--ck3-fail-on-mod-loading-errors",
    )
    assert result.ret == 1
    result.assert_outcomes(passed=2)
    result.stdout.fnmatch_lines(["*from the mod's own files*"])

    content = (pytester.path / "puppetking-results" / "report.md").read_text(encoding="utf-8")
    assert "## Mod errors during loading" in content
    assert "1 line(s) from the mod's own files while the save was loading." in content
    mod_section = content.split("## Mod errors during loading", 1)[1].split("\n## ", 1)[0]
    assert mod_line in mod_section
    assert vanilla_line not in mod_section


def test_fail_on_mod_loading_errors_passes_when_only_base_game_errors(pytester, run, fake_game):
    FakeGame.user_dir = _setup_fake_mod(pytester.path)
    FakeGame.error_lines = [
        'Error: "base" in file: "common/other/vanilla.txt" near line: 9',
    ]
    pytester.makepyfile(TWO_GAME_TESTS)

    result = run(
        "--run-game",
        "--ck3-save",
        "s",
        "--ck3-mods",
        "mod/my_mod.mod",
        "--ck3-fail-on-mod-loading-errors",
    )
    assert result.ret == 0
    result.assert_outcomes(passed=2)

    content = (pytester.path / "puppetking-results" / "report.md").read_text(encoding="utf-8")
    assert "## Mod errors during loading" not in content


def test_fail_on_mod_loading_errors_fails_on_unreadable_descriptor(pytester, run, fake_game):
    user_dir = pytester.path / "ck3_user"
    user_dir.mkdir()
    FakeGame.user_dir = user_dir
    FakeGame.error_lines = []
    pytester.makepyfile(TWO_GAME_TESTS)

    result = run(
        "--run-game",
        "--ck3-save",
        "s",
        "--ck3-mods",
        "mod/missing.mod",
        "--ck3-fail-on-mod-loading-errors",
    )
    assert result.ret == 1
    result.assert_outcomes(passed=2)
    result.stdout.fnmatch_lines(["*could not check the mod's files*"])

    content = (pytester.path / "puppetking-results" / "report.md").read_text(encoding="utf-8")
    assert "## Mod errors during loading" in content
    assert "Could not check" in content


def test_fail_on_mod_loading_errors_does_nothing_when_game_never_launched(
    pytester, run, fake_game
):
    pytester.makepyfile("def test_offline():\n    pass\n")

    result = run(
        "--run-game",
        "--ck3-save",
        "s",
        "--ck3-mods",
        "mod/missing.mod",
        "--ck3-fail-on-mod-loading-errors",
    )
    assert result.ret == 0
    result.assert_outcomes(passed=1)
    assert fake_game == []


def test_named_steps_inside_test_appear_in_report(pytester, run, fake_game):
    pytester.makepyfile(
        """
import types

def test_nested_steps(game):
    game.run("observe")
    with game.step("advance"):
        game.run("tick_day 1")
        with game.step("first day"):
            game.run("tick_day 2")
            cap = game.output / "captures" / "failure_nested.png"
            game.screen.captures.append(
                types.SimpleNamespace(
                    time=0.0,
                    path=cap,
                    step=game.current_step,
                    step_path=game.current_step_path,
                )
            )
"""
    )
    result = run("--run-game", "--ck3-save", "test_save")
    result.assert_outcomes(passed=1)

    content = (pytester.path / "puppetking-results" / "report.md").read_text(encoding="utf-8")
    lines = content.splitlines()
    assert "- `observe`" in lines
    assert "- `tick_day 1` (step: advance)" in lines
    assert "- `tick_day 2` (step: advance > first day)" in lines
    assert (
        "- [failure_nested.png](<captures/failure_nested.png>) (step: advance > first day)"
        in lines
    )


def test_fixture_commands_stay_under_the_test_in_report(pytester, run, fake_game):
    pytester.makepyfile(
        """
import pytest

@pytest.fixture
def prepared(game):
    game.run("setup cmd")
    with game.step("prep"):
        game.run("prep cmd")
    yield
    game.run("teardown cmd")

def test_launches_the_game(game):
    pass

def test_uses_fixture(game, prepared):
    game.run("body cmd")
"""
    )
    result = run("--run-game", "--ck3-save", "test_save")
    result.assert_outcomes(passed=2)

    # The game is launched during the first test's setup, so use the second test.
    lines = (pytester.path / "puppetking-results" / "report.md").read_text(
        encoding="utf-8"
    ).splitlines()
    commands = [line for line in lines if line.startswith("- `")]
    assert commands == [
        "- `setup cmd`",
        "- `prep cmd` (step: prep)",
        "- `body cmd`",
        "- `teardown cmd`",
    ]


def test_step_named_after_another_test_stays_with_its_own_test():
    nodeids = {"t.py::test_a", "t.py::test_b"}
    entry = types.SimpleNamespace(step="t.py::test_b", step_path=("t.py::test_a", "t.py::test_b"))
    assert plugin._steps_inside(entry, "t.py::test_a", nodeids) == ("t.py::test_b",)
    assert plugin._steps_inside(entry, "t.py::test_b", nodeids) is None
    legacy = types.SimpleNamespace(step="t.py::test_a")
    assert plugin._steps_inside(legacy, "t.py::test_a", nodeids) == ()
    assert plugin._steps_inside(types.SimpleNamespace(step=None), "t.py::test_a", nodeids) is None


def test_probe_commands_marked_in_report(pytester, run, fake_game):
    pytester.makepyfile(
        """
import types

def test_with_probes(game):
    game.run("AI.Enabled")
    game.history.append(
        types.SimpleNamespace(
            time=0.0,
            command="effect debug_log_date = yes",
            step=game.current_step,
            step_path=game.current_step_path,
            probe=True,
        )
    )
    with game.step("wait"):
        game.run("tick_day 30")
        game.history.append(
            types.SimpleNamespace(
                time=0.0,
                command="effect debug_log_date=yes",
                step=game.current_step,
                step_path=game.current_step_path,
                probe=True,
            )
        )
"""
    )
    result = run("--run-game", "--ck3-save", "test_save")
    result.assert_outcomes(passed=1)

    content = (pytester.path / "puppetking-results" / "report.md").read_text(encoding="utf-8")
    lines = content.splitlines()
    assert "- `AI.Enabled`" in lines
    assert "- `effect debug_log_date = yes` (probe)" in lines
    assert "- `tick_day 30` (step: wait)" in lines
    assert "- `effect debug_log_date=yes` (probe) (step: wait)" in lines


# --- fresh_save marker -------------------------------------------------------------


def _report(pytester: pytest.Pytester) -> str:
    return (pytester.path / "puppetking-results" / "report.md").read_text(encoding="utf-8")


def _section(content: str, name: str) -> str:
    return next(s for s in content.split("\n### ") if s.splitlines()[0].endswith(f"::{name}`"))


def _commands(game_calls: list[tuple]) -> list[tuple]:
    return [call for call in game_calls if call[0] == "reload"]


FRESH_TESTS = """
import pytest

def test_first(game):
    game.run("add_gold 100")

@pytest.mark.fresh_save
def test_fresh(game):
    game.run("observe")

def test_last(game):
    game.run("tick_day 1")
"""


def test_fresh_save_reloads_before_a_marked_test(pytester, run, fake_game):
    pytester.makepyfile(FRESH_TESTS)
    result = run("--run-game", "--ck3-save", "s", "--strict-markers")
    result.assert_outcomes(passed=3)
    assert fake_game == [
        ("launch", "s", pytester.path / "puppetking-results", (), ()),
        ("reload", ("test_fresh_save_reloads_before_a_marked_test.py::test_fresh", "reload")),
        ("close",),
    ]
    content = _report(pytester)
    fresh = _section(content, "test_fresh")
    assert "Fresh save: reloaded in 0.0 s" in fresh
    lines = fresh.splitlines()
    assert lines.index("- `reload_probe` (step: reload)") < lines.index("- `observe`")
    assert "Fresh save" not in _section(content, "test_first")
    assert "Fresh save" not in _section(content, "test_last")
    assert "reload_probe" not in _section(content, "test_first")


def test_fresh_save_on_a_class_and_a_module(pytester, run, fake_game):
    pytester.makepyfile(
        test_cls="""
import pytest

def test_before(game):
    game.run("a")

@pytest.mark.fresh_save
class TestFresh:
    def test_one(self, game):
        pass

    def test_two(self, game):
        pass
""",
        test_mod="""
import pytest

pytestmark = pytest.mark.fresh_save

def test_three(game):
    pass
""",
    )
    run("--run-game", "--ck3-save", "s", "test_cls.py", "test_mod.py").assert_outcomes(passed=4)
    reloaded = [call[1][0] for call in _commands(fake_game)]
    assert reloaded == [
        "test_cls.py::TestFresh::test_one",
        "test_cls.py::TestFresh::test_two",
        "test_mod.py::test_three",
    ]


def test_fresh_save_not_needed_for_the_test_that_launched_the_game(pytester, run, fake_game):
    pytester.makepyfile(
        """
import pytest

@pytest.mark.fresh_save
def test_first(game):
    game.run("a")

@pytest.mark.fresh_save
def test_second(game):
    pass
"""
    )
    run("--run-game", "--ck3-save", "s").assert_outcomes(passed=2)
    assert [call[1][0] for call in _commands(fake_game)] == [
        "test_fresh_save_not_needed_for_the_test_that_launched_the_game.py::test_second"
    ]
    content = _report(pytester)
    assert "Fresh save: not needed" in _section(content, "test_first")
    assert "Fresh save: reloaded" in _section(content, "test_second")


def test_fresh_save_reloads_after_wider_fixtures(pytester, run, fake_game):
    pytester.makepyfile(
        """
import pytest

@pytest.fixture(scope="module")
def prepared(game):
    game.run("module_setup")

@pytest.fixture
def per_test(game):
    game.run("function_setup")

def test_launch(game):
    pass

@pytest.mark.fresh_save
def test_first(prepared, per_test, game):
    game.run("body")
"""
    )
    run("--run-game", "--ck3-save", "s").assert_outcomes(passed=2)
    assert len(_commands(fake_game)) == 1
    content = _report(pytester)
    section = _section(content, "test_first")
    lines = section.splitlines()
    order = [
        line
        for line in lines
        if line.startswith("- `") and any(w in line for w in ("setup", "reload", "body"))
    ]
    assert order == [
        "- `module_setup`",
        "- `reload_probe` (step: reload)",
        "- `function_setup`",
        "- `body`",
    ]


def test_fresh_save_without_the_game_fixture_does_nothing(pytester, run, fake_game):
    pytester.makepyfile(
        """
import pytest

@pytest.mark.fresh_save
def test_offline():
    pass
"""
    )
    run("--run-game", "--ck3-save", "s", "--strict-markers").assert_outcomes(passed=1)
    assert fake_game == []


def test_fresh_save_tests_are_still_skipped_without_run_game(pytester, run, fake_game):
    pytester.makepyfile(FRESH_TESTS)
    run("--strict-markers").assert_outcomes(skipped=3)
    assert fake_game == []


def test_fresh_save_reload_errors_do_not_fail_the_test(pytester, run, fake_game):
    FakeGame.reload_error_lines = ["[reload] missing texture"]
    pytester.makepyfile(FRESH_TESTS)
    run("--run-game", "--ck3-save", "s", "--ck3-fail-on-errors").assert_outcomes(passed=3)
    fresh = _section(_report(pytester), "test_fresh")
    assert "#### Game errors during reload" in fresh
    assert "[reload] missing texture" in fresh
    assert "#### Game errors\n" not in fresh


def test_failed_reload_fails_the_remaining_game_tests(pytester, run, fake_game):
    FakeGame.reload_error = RuntimeError("Load button not found")
    pytester.makepyfile(
        FRESH_TESTS
        + """
def test_offline():
    pass
"""
    )
    result = run("--run-game", "--ck3-save", "s")
    result.assert_outcomes(passed=2, errors=2)
    result.stdout.fnmatch_lines(
        [
            "*fresh_save: reload failed: RuntimeError: Load button not found*",
            "*game not trusted after a failed reload in *::test_fresh*",
        ]
    )
    assert fake_game[-1] == ("close",)
    assert not any(call[0] == "save" for call in fake_game)
    content = _report(pytester)
    fresh = _section(content, "test_fresh")
    assert "Status: error" in fresh
    assert "Fresh save: reload failed after 0.0 s: RuntimeError: Load button not found" in fresh
    last = _section(content, "test_last")
    assert "Status: error" in last
    assert "`tick_day 1`" not in content


def test_no_fresh_save_marker_sends_nothing_more(pytester, run, fake_game):
    pytester.makepyfile(
        """
import pytest

@pytest.fixture(scope="session")
def history(game):
    return game.history

def test_one(game):
    game.run("a")

def test_two(game, history):
    game.run("b")
    assert [entry.command for entry in history] == ["a", "b"]
"""
    )
    run("--run-game", "--ck3-save", "s").assert_outcomes(passed=2)
    assert _commands(fake_game) == []


def test_fresh_save_needs_the_screen_extra(pytester, run, fake_game, monkeypatch):
    monkeypatch.setattr(plugin, "missing_screen_modules", lambda: ["pillow", "winocr"])
    pytester.makepyfile(FRESH_TESTS)
    result = run("--run-game", "--ck3-save", "s")
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(
        ["*test_fresh needs a fresh save*missing pillow, winocr*puppetking?screen?*"]
    )
    assert fake_game == []
    assert not (pytester.path / "puppetking-results" / "report.md").exists()


def test_screen_extra_not_checked_without_fresh_save(pytester, run, fake_game, monkeypatch):
    monkeypatch.setattr(plugin, "missing_screen_modules", lambda: ["pillow"])
    pytester.makepyfile(TWO_GAME_TESTS)
    run("--run-game", "--ck3-save", "s").assert_outcomes(passed=2)


# --- --ck3-isolation ---------------------------------------------------------------


def test_isolation_none_sends_no_reload(pytester, run, fake_game):
    pytester.makepyfile(TWO_GAME_TESTS)
    run("--run-game", "--ck3-save", "s", "--ck3-isolation=none").assert_outcomes(passed=2)
    assert _commands(fake_game) == []
    assert "- Isolation: none\n" in _report(pytester)


def test_isolation_reload_reloads_every_game_test_but_the_first(pytester, run, fake_game):
    pytester.makepyfile(
        """
def test_one(game):
    pass

def test_two(game):
    game.run("a")

def test_three(game):
    pass

def test_offline():
    pass
"""
    )
    name = "test_isolation_reload_reloads_every_game_test_but_the_first.py"
    result = run("--run-game", "--ck3-save", "s", "--ck3-isolation", "reload")
    result.assert_outcomes(passed=4)
    assert [call[1][0] for call in _commands(fake_game)] == [
        f"{name}::test_two",
        f"{name}::test_three",
    ]
    content = _report(pytester)
    assert "- Isolation: reload (2 tests reloaded, 0.0 s)" in content
    assert "Fresh save: not needed" in _section(content, "test_one")
    assert "Fresh save: reloaded" in _section(content, "test_three")
    assert "Fresh save" not in _section(content, "test_offline")


def test_isolation_none_still_honours_the_marker(pytester, run, fake_game):
    pytester.makepyfile(FRESH_TESTS)
    run("--run-game", "--ck3-save", "s", "--ck3-isolation=none").assert_outcomes(passed=3)
    assert len(_commands(fake_game)) == 1
    assert "- Isolation: none (1 test reloaded, 0.0 s)" in _report(pytester)


def test_isolation_refuses_an_unknown_mode(pytester, run, fake_game):
    pytester.makepyfile(TWO_GAME_TESTS)
    result = run("--run-game", "--ck3-save", "s", "--ck3-isolation=restart")
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(["*--ck3-isolation*invalid choice*'restart'*none*reload*"])
    assert fake_game == []


def test_isolation_reload_needs_the_screen_extra(pytester, run, fake_game, monkeypatch):
    monkeypatch.setattr(plugin, "missing_screen_modules", lambda: ["winocr"])
    pytester.makepyfile(TWO_GAME_TESTS)
    result = run("--run-game", "--ck3-save", "s", "--ck3-isolation=reload")
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(["*--ck3-isolation=reload*missing winocr*"])
    assert fake_game == []


# --- series timing (#130) -------------------------------------------------------

TIMED_TESTS = """
def test_one(game):
    game.timed("advance", "advance 30", 12.5)

def test_two(game):
    game.timed("save", "save x", 3.0, slow=True)

def test_offline():
    pass
"""


def _journal_records(path: Path) -> list:
    from puppetking.timing import Journal

    return Journal(path).read()


def test_session_is_a_series_and_tests_are_scenarios(pytester, run, fake_game):
    pytester.makepyfile(TIMED_TESTS)
    journal = pytester.path / "timings.jsonl"
    result = run(
        "--run-game", "--ck3-save", "s", "--ck3-series", "my-mod", "--ck3-journal", str(journal)
    )
    result.assert_outcomes(passed=3)
    records = _journal_records(journal)
    summaries = [(r.kind, r.series, r.scenario, r.outcome) for r in records if r.id == 0]
    assert summaries == [
        (
            "scenario",
            "my-mod",
            "test_session_is_a_series_and_tests_are_scenarios.py::test_one",
            "passed",
        ),
        (
            "scenario",
            "my-mod",
            "test_session_is_a_series_and_tests_are_scenarios.py::test_two",
            "passed",
        ),
        ("series", "my-mod", None, "passed"),
    ]
    assert FakeGame.timing_events == [("launch", None), ("close", None)]
    status = (pytester.path / "puppetking-results" / "status.json").read_text(encoding="utf-8")
    assert '"state": "finished"' in status
    assert '"done": 2' in status


def test_failed_test_is_a_failed_scenario(pytester, run, fake_game):
    pytester.makepyfile(
        """
def test_bad(game):
    assert False
"""
    )
    journal = pytester.path / "timings.jsonl"
    run("--run-game", "--ck3-save", "s", "--ck3-journal", str(journal)).assert_outcomes(failed=1)
    outcomes = [(r.kind, r.outcome) for r in _journal_records(journal) if r.id == 0]
    assert outcomes == [("scenario", "failed"), ("series", "passed")]


def test_series_name_defaults_to_root_folder(pytester, run, fake_game):
    pytester.makepyfile(TWO_GAME_TESTS)
    journal = pytester.path / "timings.jsonl"
    run("--run-game", "--ck3-save", "s", "--ck3-journal", "timings.jsonl")
    series = {r.series for r in _journal_records(journal)}
    assert series == {pytester.path.name}


def test_default_journal_is_the_per_user_one(pytester, run, fake_game):
    pytester.makepyfile(TWO_GAME_TESTS)
    run("--run-game", "--ck3-save", "s").assert_outcomes(passed=2)
    default = pytester.path / "_localappdata" / "puppetking" / "timings.jsonl"
    assert len([r for r in _journal_records(default) if r.kind == "scenario"]) == 2


@pytest.mark.parametrize(
    ("nodeid", "expected"),
    [
        ("tests/test_a.py::test_x", "tests/test_a.py::test_x"),
        ("/home/x/tests/test_a.py::test_x", "home/x/tests/test_a.py::test_x"),
        ("C:\\work\\test_a.py::test_x", "work\\test_a.py::test_x"),
        ("test_a.py::test[a\nb]", "test_a.py::test[a b]"),
        ("///", "test"),
    ],
)
def test_plain_name_never_refused(nodeid, expected):
    from puppetking.series import Series

    name = plugin._plain_name(nodeid, "test")
    assert name == expected
    Series("x", scenarios=[name])


def test_plugin_steps_are_untimed():
    calls = []

    class _Stub:
        @contextmanager
        def _step(self, name, *, timed=True):
            calls.append((name, timed))
            yield

    with plugin._plugin_step(_Stub(), "tests/test_a.py::test_x"):
        pass
    assert calls == [("tests/test_a.py::test_x", False)]


def test_bad_milestones_are_a_usage_error(pytester, run, fake_game):
    pytester.makepyfile(TWO_GAME_TESTS)
    result = run("--run-game", "--ck3-save", "s", "--ck3-milestones", "25,150")
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(["*--ck3-milestones takes whole percentages from 1 to 99*"])
    assert fake_game == []


def test_estimate_printed_after_collection_with_hint(pytester, run, fake_game):
    from puppetking.timing import Journal, StepRecord

    journal = Journal(pytester.path / "timings.jsonl")
    for run_id in ("r1", "r2", "r3"):
        journal.append(
            StepRecord(
                id=0,
                parent=None,
                at="2026-12-16T10:00:00+01:00",
                kind="scenario",
                label="x",
                seconds=600.0,
                ok=True,
                pk="0.2.0",
                series="bench",
                run=run_id,
                scenario="test_estimate_printed_after_collection_with_hint.py::test_one",
                outcome="passed",
            )
        )
    pytester.makepyfile(TWO_GAME_TESTS)
    args = (
        "--run-game",
        "--ck3-save",
        "s",
        "--ck3-series",
        "bench",
        "--ck3-journal",
        "timings.jsonl",
    )
    result = run(*args)
    result.stdout.fnmatch_lines(
        ["*[[]bench[]] estimated duration: at least 10 min. Progress milestones are off*"]
    )


def test_collect_only_prints_estimate_and_launches_nothing(pytester, run, fake_game):
    pytester.makepyfile(TWO_GAME_TESTS)
    result = run("--run-game", "--ck3-save", "s", "--ck3-series", "bench", "--collect-only")
    result.stdout.fnmatch_lines(
        ["*[[]bench[]] estimated duration: not known yet (needs a passed run)*"]
    )
    assert fake_game == []
    assert not (pytester.path / "puppetking-results").exists()


def test_collect_only_with_milestones_has_no_hint(pytester, run, fake_game):
    pytester.makepyfile(TWO_GAME_TESTS)
    result = run("--run-game", "--ck3-save", "s", "--collect-only", "--ck3-milestones", "50")
    assert "milestones are off" not in result.stdout.str()


def test_collect_only_still_needs_a_save(pytester, run, fake_game):
    pytester.makepyfile(TWO_GAME_TESTS)
    result = run("--run-game", "--collect-only")
    assert result.ret == pytest.ExitCode.USAGE_ERROR


def test_no_timing_without_run_game(pytester, run, fake_game):
    pytester.makepyfile(TWO_GAME_TESTS)
    result = run()
    result.assert_outcomes(skipped=2)
    assert "estimated duration" not in result.stdout.str()
    assert not (pytester.path / "_localappdata").exists()
    assert not list(pytester.path.rglob("status.json"))


def test_report_has_duration_and_step_timings(pytester, run, fake_game):
    pytester.makepyfile(TIMED_TESTS)
    run("--run-game", "--ck3-save", "s", "-q").assert_outcomes(passed=3)
    md = (pytester.path / "puppetking-results" / "report.md").read_text(encoding="utf-8")
    assert re.search(r"^- Duration: [0-9.]+ s, no estimate$", md, re.MULTILINE)
    assert "#### Step timings" in md
    assert "- `advance 30` (advance): 12 s" in md
    assert "- `save x` (save): 3.0 s **slow**" in md


def test_progress_lines_go_through_the_terminal_reporter(pytester, run, fake_game):
    pytester.makepyfile(
        """
def test_one(game):
    game.series_ref = __import__("sys").modules["puppetking.game"].Game.series
    game.series_ref.on_step_start("advance", "advance 10")
    game.series_ref.on_step_end(None)
"""
    )
    result = run("--run-game", "--ck3-save", "s", "-v")
    result.assert_outcomes(passed=1)
    result.stdout.fnmatch_lines(["*[[]1/1 *test_one[]] advance 10 days*", "*PASSED*"])


def test_ctrl_c_marks_the_scenario_and_series_interrupted(pytester, run, fake_game):
    pytester.makepyfile(
        """
def test_interrupted(game):
    raise KeyboardInterrupt

def test_never_run(game):
    pass
"""
    )
    journal = pytester.path / "timings.jsonl"
    run("--run-game", "--ck3-save", "s", "--ck3-journal", str(journal), ctrl_c=True)
    outcomes = [(r.kind, r.outcome) for r in _journal_records(journal) if r.id == 0]
    assert outcomes == [("scenario", "interrupted"), ("series", "interrupted")]
    status = (pytester.path / "puppetking-results" / "status.json").read_text(encoding="utf-8")
    assert '"state": "interrupted"' in status


def test_no_series_when_no_game_test_is_selected(pytester, run, fake_game):
    pytester.makepyfile(TWO_GAME_TESTS + "\ndef test_offline():\n    pass\n")
    journal = pytester.path / "timings.jsonl"
    result = run("--run-game", "--ck3-save", "s", "--ck3-journal", str(journal), "-k", "offline")
    result.assert_outcomes(passed=1, deselected=2)
    assert not journal.exists()
    assert "estimated duration" not in result.stdout.str()
    assert not (pytester.path / "puppetking-results" / "status.json").exists()


def test_no_series_on_collection_errors(pytester, run, fake_game):
    pytester.makepyfile(TWO_GAME_TESTS + "\nimport puppetking_no_such_module\n")
    journal = pytester.path / "timings.jsonl"
    run("--run-game", "--ck3-save", "s", "--ck3-journal", str(journal))
    assert not journal.exists()
    assert fake_game == []


def test_series_failed_when_the_game_does_not_start(pytester, run, fake_game):
    FakeGame.launch_error = RuntimeError("no game")
    pytester.makepyfile(TWO_GAME_TESTS)
    journal = pytester.path / "timings.jsonl"
    run("--run-game", "--ck3-save", "s", "--ck3-journal", str(journal)).assert_outcomes(errors=2)
    outcomes = [(r.kind, r.outcome) for r in _journal_records(journal) if r.id == 0]
    assert outcomes == [("series", "failed")]


# --- Run date, game version and disk space ------------------------------------


def test_report_has_date_series_version_and_disk_space(pytester, run, fake_game, monkeypatch):
    monkeypatch.setattr(FakeGame, "game_version", "1.21.1.1", raising=False)
    out = pytester.path / "puppetking-results"
    out.mkdir()
    (out / "from_an_earlier_run.ck3").write_bytes(b"x" * 5000)
    pytester.makepyfile(
        """
import types

def test_saves(game):
    game.save("kept").write_bytes(b"x" * 200_000)
    game.save("deleted").unlink()

def test_fails(game):
    cap = game.output / "captures" / "failure_1.png"
    cap.parent.mkdir()
    cap.write_bytes(b"x" * 300_000)
    for _ in range(2):  # the same file listed twice is counted once
        game.screen.captures.append(types.SimpleNamespace(path=cap, step=None))
    assert False
"""
    )
    run("--run-game", "--ck3-save", "s", "--ck3-series", "my series").assert_outcomes(
        passed=1, failed=1
    )
    content = _report(pytester)
    assert re.search(r"^- Date: \d{4}-\d\d-\d\d \d\d:\d\d:\d\d [+-]\d\d:\d\d$", content, re.M)
    assert "- Series: my series\n" in content
    assert "- Game version: 1.21.1.1\n" in content
    assert (
        "- Disk space: 0.5 MB: 1 save made by tests 0.2 MB, 1 failure save 10 bytes, "
        "captures 0.3 MB\n"  # the failure capture weighs only a few bytes here
    ) in content


def test_saves_moved_by_the_guardian_are_counted(tmp_path):
    moved = tmp_path / "autosave.ck3"
    moved.write_bytes(b"x" * 10)
    unfinished = tmp_path / "failure_test_001.ck3"
    unfinished.write_bytes(b"x" * 3)
    settings = tmp_path / "dlc_load.json"
    settings.write_bytes(b"{}")
    state = plugin._SessionState(guardian=Report(moved=[moved, moved, unfinished, settings]))
    state.failure_save_names.add(unfinished.name)
    usage = plugin._disk_usage(state)
    assert (usage.test_saves_count, usage.test_saves_bytes) == (1, 10)
    assert (usage.failure_saves_count, usage.failure_saves_bytes) == (1, 3)


def test_version_read_from_the_install_when_the_game_does_not_start(pytester, run, fake_game):
    FakeGame.launch_error = RuntimeError("no save")
    pytester.makepyfile("def test_one(game):\n    pass\n")
    run("--run-game", "--ck3-save", "s")
    assert "- Game version: unknown\n" in _report(pytester)

    sys.modules["puppetking.game"].installed_version = lambda: "1.21.1.1"
    run("--run-game", "--ck3-save", "s")
    assert "- Game version: 1.21.1.1\n" in _report(pytester)


@pytest.mark.parametrize("version", ["1.21.2", "99.1", None])
def test_the_head_of_a_game_run_names_the_version_once(pytester, run, fake_game, version):
    sys.modules["puppetking.game"].installed_version = lambda: version
    pytester.makepyfile("def test_one(game):\n    pass\n")
    lines = run("--run-game", "--ck3-save", "s").outlines
    assert lines.count(f"CK3 version: {describe_version(version)}") == 1
    assert sum("never measured with" in line for line in lines) == (version == "99.1")
    assert "CK3 version" not in run().stdout.str()


# --- Failure capture ----------------------------------------------------------

FAILING_TEST = """
def test_boom(game):
    assert False
"""


def _captures_dir(pytester) -> Path:
    return pytester.path / "puppetking-results" / "report-files" / "captures"


def test_failure_capture_before_the_failure_save(pytester, run, fake_game):
    pytester.makepyfile(test_a=FAILING_TEST)
    run("--run-game", "--ck3-save", "s").assert_outcomes(failed=1)
    assert FakeGame.order == ["capture", "save"]
    image = _captures_dir(pytester) / "test_a_test_boom_failure.webp"
    assert image.read_text(encoding="utf-8") == "WEBP 80 1920x1080 image 1"
    assert [p.name for p in _captures_dir(pytester).iterdir()] == [image.name]
    section = _section(_report(pytester), "test_boom")
    link = "report-files/captures/test_a_test_boom_failure.webp"
    assert f"Failure capture: [test_a_test_boom_failure.webp](<{link}>)" in section
    assert "#### Captures" not in section


def test_failure_capture_with_no_failure_save(pytester, run, fake_game):
    pytester.makepyfile(FAILING_TEST)
    run("--run-game", "--ck3-save", "s", "--ck3-no-failure-save").assert_outcomes(failed=1)
    assert FakeGame.order == ["capture"]
    assert "Failure capture: [" in _report(pytester)


def test_failure_capture_after_an_earlier_failure_save_failed(pytester, run, fake_game):
    FakeGame.save_error = RuntimeError("disk full")
    pytester.makepyfile("def test_a(game):\n    assert 0\n\ndef test_b(game):\n    assert 0\n")
    run("--run-game", "--ck3-save", "s").assert_outcomes(failed=2)
    assert FakeGame.order == ["capture", "save", "capture"]


def test_failure_capture_option_off(pytester, run, fake_game):
    pytester.makepyfile(FAILING_TEST)
    run("--run-game", "--ck3-save", "s", "--ck3-no-failure-capture").assert_outcomes(failed=1)
    assert FakeGame.order == ["save"]
    assert "No failure capture: turned off with --ck3-no-failure-capture" in _report(pytester)


@pytest.mark.parametrize("case", ["extra", "closed", "error", "no screen"])
def test_no_failure_capture_gives_the_reason(pytester, run, fake_game, monkeypatch, case):
    if case == "extra":
        monkeypatch.setattr(plugin, "missing_screen_modules", lambda: ["pillow"])
        reason = 'the screen extra is not installed (pip install "puppetking[screen]")'
    elif case == "closed":
        FakeGame.process_returncode = 3
        reason = "the game process had exited (code 3)"
    elif case == "error":
        FakeScreen.error = RuntimeError("no frame")
        reason = "capture failed: RuntimeError: no frame"
    else:
        reason = "the game window was not found"
    body = "    game.screen = None\n" if case == "no screen" else ""
    pytester.makepyfile(f"def test_boom(game):\n{body}    assert 1 == 2\n")
    run("--run-game", "--ck3-save", "s").assert_outcomes(failed=1)
    section = _section(_report(pytester), "test_boom")
    assert f"No failure capture: {reason}" in section
    assert "assert 1 == 2" in section
    if case != "closed":
        assert "Failure save: [" in section
    assert not _captures_dir(pytester).exists()


def test_failure_captures_of_look_alike_tests_have_their_own_file(pytester, run, fake_game):
    pytester.makepyfile(
        test_a="""
import pytest

@pytest.mark.parametrize("text", ["a b", "a/b", "A?b"])
def test_x(game, text):
    assert False
"""
    )
    run("--run-game", "--ck3-save", "s").assert_outcomes(failed=3)
    assert sorted(p.name for p in _captures_dir(pytester).iterdir()) == [
        "test_a_test_x_A_b_3_failure.webp",
        "test_a_test_x_a_b_2_failure.webp",
        "test_a_test_x_a_b_failure.webp",
    ]


def test_capture_left_by_a_text_wait_stays_under_captures(pytester, run, fake_game):
    pytester.makepyfile(
        """
import types

def test_waits(game):  # what expect_text leaves behind on a timeout
    path = game.output / "captures" / "failure_1.png"
    game.screen.captures.append(types.SimpleNamespace(path=path, step=game.current_step))
    raise AssertionError("text not found")
"""
    )
    run("--run-game", "--ck3-save", "s").assert_outcomes(failed=1)
    section = _section(_report(pytester), "test_waits")
    assert "Failure capture: [" in section
    captures = section.split("#### Captures")[1]
    assert "failure_1.png" in captures
    assert "webp" not in captures


def test_no_failure_capture_for_passed_setup_or_offline_failures(pytester, run, fake_game):
    pytester.makepyfile(
        """
import pytest

@pytest.fixture
def broken(game):
    raise RuntimeError("setup")

def test_passes(game):
    pass

def test_setup(broken):
    pass

def test_offline():
    assert False
"""
    )
    run("--run-game", "--ck3-save", "s").assert_outcomes(passed=1, failed=1, errors=1)
    assert FakeGame.order == []
    assert "ailure capture" not in _report(pytester)


# --- Steps of each test -------------------------------------------------------


@pytest.fixture
def reported(monkeypatch) -> dict:
    """Test records given to the report, by test name."""
    records: dict = {}
    write = plugin.write_report

    def _spy(path, run_info, tests):
        records.clear()
        records.update({t.nodeid.split("::")[-1]: t for t in tests})
        records["run"] = run_info
        return write(path, run_info, tests)

    monkeypatch.setattr(plugin, "write_report", _spy)
    return records


def test_steps_in_order_with_names_and_one_entry_per_action(pytester, run, fake_game, reported):
    pytester.makepyfile(
        """
def test_steps(game):
    game.run("observe")
    with game.step("outer"):
        with game.step("inner"):
            game.advance(3)
        game.wait(2)
    game.save("end")
"""
    )
    run("--run-game", "--ck3-save", "s").assert_outcomes(passed=1)
    record = reported["test_steps"]
    assert [(s.number, s.kind, s.steps, s.phase) for s in record.steps] == [
        (1, "run", (), "body"),
        (2, "advance", ("outer", "inner"), "body"),
        (3, "wait", ("outer",), "body"),
        (4, "save", (), "body"),
    ]
    advance, wait, save = record.steps[1:]
    assert (advance.date_before, advance.date_after, advance.days) == ("1066.9.15", "1066.9.18", 3)
    assert [c.text for c in wait.commands] == ["tick_day 1", "tick_day 1"]
    assert save.saved_file == pytester.path / "puppetking-results" / "end.ck3"
    assert save.saved_bytes == 10
    assert (record.failed_step, record.failed_in_step, record.failed_phase) == (None, False, None)


def test_failure_save_is_not_a_step(pytester, run, fake_game, reported):
    pytester.makepyfile("def test_a(game):\n    game.run('observe')\n    assert 0\n")
    run("--run-game", "--ck3-save", "s").assert_outcomes(failed=1)
    record = reported["test_a"]
    assert [s.kind for s in record.steps] == ["run"]
    assert (record.failed_step, record.failed_in_step, record.failed_phase) == (1, False, "body")


def test_where_a_test_failed(pytester, run, fake_game, reported):
    pytester.makepyfile(
        """
import pytest

@pytest.fixture
def cleaned(game):
    game.run("prepare")
    yield game
    game.run("clean up")

def test_in_step(cleaned):
    cleaned.wait(1, error=RuntimeError("not found"))

def test_wrapped(game):  # like expect_text: raise ... from None
    try:
        game.wait(1, error=RuntimeError("not found"))
    except RuntimeError:
        raise AssertionError("text not found") from None

def test_after_expected_error(cleaned):
    with pytest.raises(RuntimeError):
        cleaned.wait(1, error=RuntimeError("expected"))
    assert False

def test_before_any_step(game):
    assert False

def test_in_teardown(game, request):
    request.addfinalizer(lambda: game.wait(1, error=RuntimeError("late")))
    game.run("observe")
"""
    )
    run("--run-game", "--ck3-save", "s").assert_outcomes(passed=1, failed=4, errors=1)

    def where(name):
        r = reported[name]
        return (r.failed_step, r.failed_in_step, r.failed_phase)

    assert where("test_in_step") == (2, True, "body")
    assert [(s.kind, s.phase, s.ok) for s in reported["test_in_step"].steps] == [
        ("run", "setup", True),
        ("wait", "body", False),
        ("run", "teardown", True),
    ]
    assert reported["test_in_step"].steps[1].error == "RuntimeError: not found"
    assert where("test_wrapped") == (1, True, "body")
    assert where("test_after_expected_error") == (2, False, "body")
    assert where("test_before_any_step") == (None, False, "body")
    assert where("test_in_teardown") == (2, True, "teardown")


def test_failed_reload_is_the_step_that_failed(pytester, run, fake_game, reported):
    FakeGame.reload_error = RuntimeError("menu not found")
    pytester.makepyfile(FRESH_TESTS)
    run("--run-game", "--ck3-save", "s").assert_outcomes(passed=1, errors=2)
    fresh = reported["test_fresh"]
    assert (fresh.failed_step, fresh.failed_in_step, fresh.failed_phase) == (1, True, "setup")
    assert [(s.kind, s.steps, s.ok) for s in fresh.steps] == [("reload", (), False)]
    assert fresh.uses_game
    last = reported["test_last"]
    assert (last.failed_step, last.failed_phase, last.uses_game) == (None, "setup", False)
    assert last.steps == []


def test_steps_of_the_fixtures_that_follow_the_launch(pytester, run, fake_game, reported):
    pytester.makepyfile(
        """
import pytest

@pytest.fixture(scope="module")
def prepared(game):
    game.run("prepare")

def test_first(prepared, game):
    game.run("observe")
"""
    )
    run("--run-game", "--ck3-save", "s").assert_outcomes(passed=1)
    assert [(s.label, s.phase) for s in reported["test_first"].steps] == [
        ("prepare", "setup"),
        ("observe", "body"),
    ]


def test_previous_game_test_and_skip_reason(pytester, run, fake_game, reported):
    pytester.makepyfile(
        """
import pytest

def test_a(game):
    pass

def test_offline():
    pass

@pytest.mark.skip(reason="needs a count")
def test_skipped(game):
    pass

@pytest.mark.xfail(reason="known bug")
def test_expected(game):
    assert False

def test_b(game):
    pytest.skip("not today")
"""
    )
    run("--run-game", "--ck3-save", "s").assert_outcomes(passed=2, skipped=2, xfailed=1)
    nodeid = "test_previous_game_test_and_skip_reason.py::"
    assert {k: (r.uses_game, r.previous_test) for k, r in reported.items() if k != "run"} == {
        "test_a": (True, None),
        "test_offline": (False, None),
        "test_skipped": (False, None),
        "test_expected": (True, nodeid + "test_a"),
        "test_b": (True, nodeid + "test_expected"),
    }
    assert reported["test_skipped"].skip_reason == "needs a count"
    assert reported["test_expected"].skip_reason == "known bug"
    assert reported["test_expected"].failed_phase is None
    assert reported["test_b"].skip_reason == "not today"
    assert reported["test_a"].skip_reason is None


def test_game_errors_go_to_the_step_that_saw_them(pytester, run, fake_game, reported):
    pytester.makepyfile(
        """
def test_a(game):
    game.run("err:first")
    game.run("quiet")
    game.error_lines.append("after the last step")
    assert False

def test_b(game):
    game.error_lines.append("late")
    game.run("next")
"""
    )
    run("--run-game", "--ck3-save", "s").assert_outcomes(passed=1, failed=1)
    assert [s.game_errors for s in reported["test_a"].steps] == [["first"], []]
    assert reported["test_a"].game_errors == ["first", "after the last step"]
    assert [s.game_errors for s in reported["test_b"].steps] == [["late"]]


def test_error_while_collecting_steps_changes_no_result(
    pytester, run, fake_game, reported, monkeypatch
):
    def _broken(self, game):
        raise RuntimeError("collector")

    monkeypatch.setattr(plugin.StepCollector, "attach", _broken)
    pytester.makepyfile("def test_a(game):\n    game.run('observe')\n")
    run("--run-game", "--ck3-save", "s").assert_outcomes(passed=1)
    assert reported["test_a"].steps == []
    assert "- `observe`" in _report(pytester)


def test_console_replies_go_to_the_right_test_and_step(pytester, run, fake_game, reported):
    pytester.makepyfile(
        """
def test_a(game):
    game.run("same")
    game.debug_log.lines[-1:] = []  # its reply never came
    game.wait(2)

def test_b(game):
    game.run("same")
"""
    )
    run("--run-game", "--ck3-save", "s").assert_outcomes(passed=2)

    def replies(name):
        return [[(c.reply_status, c.reply) for c in s.commands] for s in reported[name].steps]

    assert replies("test_a") == [[("missing", None)], [("found", "did tick_day 1")] * 2]
    assert replies("test_b") == [[("found", "did same")]]
    assert reported["test_b"].steps[0].log == [
        "[00:00:01][C][console.cpp:2]: console_success: did same"
    ]


def test_error_while_reading_replies_changes_no_result(pytester, run, fake_game, reported):
    pytester.makepyfile(
        "def test_a(game):\n    game.run('observe')\n    game.debug_log.lines = 3\n"
    )
    run("--run-game", "--ck3-save", "s").assert_outcomes(passed=1)
    (command,) = reported["test_a"].steps[0].commands
    assert (command.reply_status, command.reply) == ("unknown", None)
    assert "- `observe`" in _report(pytester)


def test_report_says_from_which_step_debug_log_was_silent(pytester, run, fake_game):
    pytester.makepyfile(
        """
def test_a(game):
    game.run("one")
    kept = list(game.debug_log.lines)
    game.wait(3)
    game.debug_log.lines[:] = kept

def test_b(game):
    game.run("two")
    game.debug_log.lines.clear()
    game.debug_log.lines += [
        "[00:00:01][C][console.cpp:1]: Running console command: one",
        "[00:00:01][C][console.cpp:2]: console_success: did one",
    ]
"""
    )
    run("--run-game", "--ck3-save", "s").assert_outcomes(passed=2)
    (line,) = [x for x in _report(pytester).splitlines() if x.startswith("- debug.log: ")]
    assert "silent from step 2 of `" in line
    assert "::test_a` (`wait_until something`) to the end." in line
    page = (pytester.path / "puppetking-results" / "report.html").read_text(encoding="utf-8")
    assert "silent from step 2 of " in page


# --- Captures of the steps (--ck3-trace) --------------------------------------

TRACED = ("--run-game", "--ck3-save", "s", "--ck3-no-failure-capture", "--ck3-no-failure-save")


def _images(record) -> list[tuple[str | None, str | None]]:
    return [
        tuple(None if p is None else p.name for p in (s.image_before, s.image_after))
        for s in record.steps
    ]


def test_trace_is_off_by_default(pytester, run, fake_game, reported):
    pytester.makepyfile("def test_a(game):\n    game.run('observe')\n    assert 0\n")
    run(*TRACED).assert_outcomes(failed=1)
    assert FakeGame.order == []
    assert reported["run"].trace_mode == "off"
    assert reported["test_a"].images == "none"
    assert "Step captures" not in _report(pytester)


def test_trace_on_keeps_and_chains_the_images(pytester, run, fake_game, reported):
    pytester.makepyfile(
        test_t="""
import pytest

def test_a(game):
    game.run("observe")
    game.save("one")
    game.advance(30)
    with pytest.raises(RuntimeError):
        game.wait(1, error=RuntimeError("expected"))
    game.run("last")

def test_b(game):
    pass
"""
    )
    run(*TRACED, "--ck3-trace", "on").assert_outcomes(passed=2)
    first, second = reported["test_a"], reported["test_b"]
    assert _images(first) == [
        ("000_start.webp", "001_after.webp"),
        ("001_after.webp", "001_after.webp"),
        ("001_after.webp", "003_after.webp"),
        ("003_after.webp", "004_after.webp"),
        ("004_after.webp", "005_after.webp"),
    ]
    folder = _captures_dir(pytester) / "test_t_test_a"
    assert first.image_start == folder / "000_start.webp"
    assert first.images == "kept"
    assert len(list(folder.iterdir())) == 5
    assert (second.images, second.image_start.parent.name) == ("kept", "test_t_test_b")
    assert reported["run"].disk.captures_count == 6
    assert "- Step captures: on\n" in _report(pytester)


def test_trace_takes_a_new_image_before_when_the_screen_may_have_changed(
    pytester, run, fake_game, reported
):
    pytester.makepyfile(
        """
def test_a(game):
    game.run("observe")
    game._shortcuts_sent += 1  # game.shortcut(...)
    game.run("after a shortcut")
    game.mouse.loan_changes += 2  # with game.mouse.borrow(...)
    game.save("after_a_click")
    game.advance(10)
    game.save("after_a_short_advance")
    game.run("tick_day 40")
    game.run("after tick_day")
    game.advance(11)
    game.run("after a long advance")
"""
    )
    run(*TRACED, "--ck3-trace=on").assert_outcomes(passed=1)
    assert _images(reported["test_a"]) == [
        ("000_start.webp", "001_after.webp"),
        ("002_before.webp", "002_after.webp"),
        ("003_before.webp", "003_before.webp"),
        ("003_before.webp", "004_after.webp"),
        ("005_before.webp", "005_before.webp"),
        ("005_before.webp", "006_after.webp"),
        ("007_before.webp", "007_after.webp"),
        ("007_after.webp", "008_after.webp"),
        ("008_after.webp", "009_after.webp"),
    ]


def test_trace_on_failure_keeps_only_failed_tests(pytester, run, fake_game, reported):
    mine = pytester.path / "puppetking-results/report-files/captures/test_t_test_passes/mine.webp"
    mine.parent.mkdir(parents=True)
    mine.write_text("mine", encoding="utf-8")
    pytester.makepyfile(
        test_t="""
import pytest

@pytest.fixture
def cleaned(game):
    yield game
    game.run("clean up")

def test_passes(game):
    game.run("a")

def test_skips(game):
    game.run("a")
    pytest.skip("no")

@pytest.mark.xfail
def test_xfails(game):
    game.run("a")
    assert False

def test_fails(cleaned):
    cleaned.run("a")
    assert False

@pytest.mark.fresh_save
def test_error(game, request):
    request.addfinalizer(lambda: 1 / 0)
"""
    )
    result = run(*TRACED, "--ck3-trace=on-failure")
    result.assert_outcomes(passed=2, skipped=1, xfailed=1, failed=1, errors=1)
    for name in ("test_passes", "test_skips", "test_xfails"):
        record = reported[name]
        assert (record.images, record.image_start) == ("deleted", None)
        assert _images(record) == [(None, None)]
    assert _images(reported["test_fails"]) == [
        ("000_start.webp", "001_after.webp"),
        ("001_after.webp", "002_after.webp"),
    ]
    assert _images(reported["test_error"]) == [("000_start.webp", "001_after.webp")]
    folders = sorted(p.name for p in _captures_dir(pytester).iterdir())
    assert folders == ["test_t_test_error", "test_t_test_fails", "test_t_test_passes"]
    assert [p.name for p in mine.parent.iterdir()] == ["mine.webp"]
    assert reported["run"].disk.captures_count == 5


def test_trace_without_the_screen_extra_warns_once(
    pytester, run, fake_game, reported, monkeypatch
):
    monkeypatch.setattr(plugin, "missing_screen_modules", lambda: ["pillow"])
    pytester.makepyfile(TWO_GAME_TESTS)
    result = run(*TRACED, "--ck3-trace=on")
    result.assert_outcomes(passed=2)
    warning = "no capture of the steps, the screen extra is not installed"
    assert result.stdout.str().count(warning) == 1
    assert FakeGame.order == []
    assert 'installed (pip install "puppetking[screen]")' in reported["run"].trace_note


def test_trace_stops_after_three_errors_in_a_row(pytester, run, fake_game, reported):
    pytester.makepyfile(
        """
def test_a(game):
    type(game.screen).errors_left = 2
    game.run("a")
    game.run("b")

def test_b(game):
    type(game.screen).errors_left = 9
    game.run("a")
    game.run("b")
    game.run("c")
"""
    )
    run(*TRACED, "--ck3-trace=on").assert_outcomes(passed=2)
    assert _images(reported["test_a"]) == [("000_start.webp", None), (None, "002_after.webp")]
    assert _images(reported["test_b"])[1:] == [(None, None)] * 2
    assert FakeScreen.errors_left == 6
    note = "captures stopped after 3 errors in a row: RuntimeError: no frame"
    assert reported["run"].trace_note == note
    assert f"- Step captures: on ({note})" in _report(pytester)


def test_trace_does_not_capture_a_closed_game(pytester, run, fake_game, reported):
    pytester.makepyfile(
        """
def test_a(game):
    game.run("a")
    game.process.returncode = 1
    game.run("b")
"""
    )
    run(*TRACED, "--ck3-trace=on").assert_outcomes(passed=1)
    assert _images(reported["test_a"]) == [
        ("000_start.webp", "001_after.webp"),
        ("001_after.webp", None),
    ]
    assert reported["run"].trace_note is None


def test_trace_takes_nothing_after_a_failed_reload(pytester, run, fake_game, reported):
    FakeGame.reload_error = RuntimeError("menu not found")
    pytester.makepyfile(FRESH_TESTS)
    run(*TRACED, "--ck3-trace=on").assert_outcomes(passed=1, errors=2)
    assert _images(reported["test_fresh"]) == [("000_start.webp", "001_after.webp")]
    assert reported["test_last"].images == "none"


def test_steps_after_a_failed_reload_never_reuse_the_images_of_another_test(
    pytester, run, fake_game, reported
):
    FakeGame.reload_error = RuntimeError("menu not found")
    pytester.makepyfile(
        """
import pytest

@pytest.fixture(scope="module")
def prepared(game):
    yield
    game.run("clean up")  # runs in the teardown of test_last

def test_first(prepared, game):
    game.run("add_gold 100")

@pytest.mark.fresh_save
def test_fresh(game):
    game.run("observe")

def test_last(game):
    game.run("tick_day 1")
"""
    )
    run(*TRACED, "--ck3-trace=on").assert_outcomes(passed=1, errors=2)
    fresh = reported["test_fresh"]
    assert _images(fresh) == [("000_start.webp", "001_after.webp")]
    last = reported["test_last"]
    assert [(s.label, s.phase) for s in last.steps] == [("clean up", "teardown")]
    assert (_images(last), last.images) == ([(None, None)], "none")
    folder = fresh.steps[0].image_after.parent
    assert sorted(p.name for p in folder.iterdir()) == ["000_start.webp", "001_after.webp"]


def test_trace_on_failure_keeps_the_images_of_a_stopped_test(pytester, run, fake_game, reported):
    pytester.makepyfile(
        """
import pytest

def test_stopped(game):
    game.run("a")
    pytest.exit("stopped by hand")  # raised through pytest like a Ctrl+C
"""
    )
    run(*TRACED, "--ck3-trace=on-failure")
    assert reported["test_stopped"].images == "kept"
    assert _images(reported["test_stopped"]) == [("000_start.webp", "001_after.webp")]


def test_trace_says_when_the_game_window_is_missing(pytester, run, fake_game, reported):
    pytester.makepyfile("def test_a(game):\n    game.screen = None\n    game.run('a')\n")
    run(*TRACED, "--ck3-trace=on").assert_outcomes(passed=1)
    assert _images(reported["test_a"]) == [("000_start.webp", None)]
    assert reported["test_a"].images == "kept"


# --- JUnit XML ----------------------------------------------------------------


def _junit_properties(pytester) -> dict[str, str]:
    root = ElementTree.parse(pytester.path / "results.xml").getroot()  # noqa: S314  own file
    return {p.get("name"): p.get("value") for p in root.iterfind("testsuite/properties/property")}


def test_junit_xml_has_the_versions_and_the_save(pytester, run, fake_game, monkeypatch):
    monkeypatch.setattr(FakeGame, "game_version", "1.21.1.1", raising=False)
    pytester.makepyfile(TWO_GAME_TESTS)
    run("--run-game", "--ck3-save", "folder/my_save", "--junitxml=results.xml").assert_outcomes(
        passed=2
    )
    assert _junit_properties(pytester) == {
        "ck3_version": "1.21.1.1",
        "puppetking_version": plugin.__version__,
        "ck3_save": "my_save",
    }


def test_junit_xml_when_the_game_does_not_start(pytester, run, fake_game):
    FakeGame.launch_error = RuntimeError("no save")
    pytester.makepyfile(TWO_GAME_TESTS)
    run("--run-game", "--ck3-save", "s", "--junitxml=results.xml").assert_outcomes(errors=2)
    assert _junit_properties(pytester) == {
        "ck3_version": "unknown",
        "puppetking_version": plugin.__version__,
        "ck3_save": "s",
    }


def test_junit_xml_is_unchanged_without_run_game(pytester, run, fake_game):
    pytester.makepyfile(TWO_GAME_TESTS)
    run("--junitxml=results.xml").assert_outcomes(skipped=2)
    assert _junit_properties(pytester) == {}


@pytest.mark.parametrize("args", [(), ("-p", "no:junitxml")])
def test_run_without_junit_xml(pytester, run, fake_game, args):
    pytester.makepyfile(TWO_GAME_TESTS)
    run("--run-game", "--ck3-save", "s", *args).assert_outcomes(passed=2)
    assert not (pytester.path / "results.xml").exists()


# --- HTML report --------------------------------------------------------------


def _html_report(pytester) -> dict:
    page = (pytester.path / "puppetking-results" / "report.html").read_text(encoding="utf-8")
    start = page.index('id="report-data">') + len('id="report-data">')
    return json.loads(page[start : page.index("</script", start)])


def test_run_writes_both_reports_from_the_same_data(pytester, run, fake_game):
    pytester.makepyfile(
        """
def test_passes(game):
    game.run("observe")

def test_fails(game):
    game.run("tick_day 1")
    assert False, "</script><b>boom"
"""
    )
    result = run("--run-game", "--ck3-save", "s", "--ck3-series", "my-mod")
    result.assert_outcomes(passed=1, failed=1)
    result.stdout.fnmatch_lines(
        [
            "*Puppet King report: puppetking-results/report.md*",
            "*Puppet King HTML report: puppetking-results/report.html*",
        ]
    )

    data = _html_report(pytester)
    assert data["run"]["save"] == "s"
    assert data["run"]["series"] == "my-mod"
    passed, failed = data["tests"]
    assert (passed["name"], passed["outcome"]) == ("test_passes", "passed")
    assert passed["commands"] == ["observe"]
    assert (failed["name"], failed["outcome"]) == ("test_fails", "failed")
    assert "</script><b>boom" in failed["error"]
    assert failed["failure_save"].endswith(".ck3")


@pytest.mark.parametrize(
    ("writer", "label", "written"),
    [
        ("write_report", "report", "report.html"),
        ("write_html_report", "HTML report", "report.md"),
    ],
)
def test_one_report_failing_keeps_the_other(
    pytester, run, fake_game, monkeypatch, writer, label, written
):
    def _fail_write(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(plugin, writer, _fail_write)
    pytester.makepyfile("def test_ok(game):\n    pass\n")
    result = run("--run-game", "--ck3-save", "s")
    result.assert_outcomes(passed=1)

    result.stdout.fnmatch_lines([f"*Puppet King {label} failed: OSError: disk full*"])
    reports = {path.name for path in (pytester.path / "puppetking-results").glob("report.*")}
    assert reports == {written}


def test_html_report_when_the_game_does_not_start(pytester, run, fake_game, monkeypatch):
    monkeypatch.setattr(FakeGame, "launch_error", RuntimeError("Ironman save"))
    pytester.makepyfile("def test_needs_game(game):\n    pass\n\ndef test_offline():\n    pass\n")
    run("--run-game", "--ck3-save", "s").assert_outcomes(errors=1, passed=1)

    data = _html_report(pytester)
    assert data["run"]["launch_error"] == "RuntimeError: Ironman save"
    assert [test["outcome"] for test in data["tests"]] == ["error", "passed"]


def test_no_html_report_without_run_game(pytester, run, fake_game):
    pytester.makepyfile("def test_ok(game):\n    pass\n")
    run().assert_outcomes(skipped=1)

    assert not (pytester.path / "puppetking-results" / "report.html").exists()


# --- tests tried again (--ck3-retries) ---------------------------------------------------

FLAKY_TESTS = """
tries = []

def test_before(game):
    game.run("before")

def test_flaky(game):
    tries.append(1)
    print(f"output of try {len(tries)}")
    game.run(f"try {len(tries)}")
    assert len(tries) == 2, "not this time"

def test_after(game):
    game.run("after")
"""

RETRY = ("--run-game", "--ck3-save", "s", "--ck3-retries", "1")


def _counts(result) -> dict[str, int]:
    return {k: v for k, v in result.parseoutcomes().items() if k not in ("warnings", "warning")}


def test_retry_reloads_and_reports_a_flaky_test(pytester, run, fake_game):
    pytester.makepyfile(FLAKY_TESTS)
    result = run(*RETRY, "--ck3-journal", "j.jsonl")

    assert _counts(result) == {"passed": 2, "flaky": 1}
    assert result.ret == pytest.ExitCode.TESTS_FAILED
    result.stdout.fnmatch_lines(
        [
            "*test_flaky failed, trying again from the starting save (attempt 2 of 2)*",
            "*tests tried again*",
            "*::test_flaky: attempt 1 failed in call (flaky)",
            "*not this time*",
            "1 flaky test: the run fails; pass --ck3-allow-flaky*",
        ]
    )
    # one reload, and the game stays open until the last test
    assert [c[0] for c in fake_game] == ["launch", "save", "reload", "close"]

    content = _report(pytester)
    assert "- Results: 2 passed, 0 failed, 0 skipped, 0 error, 1 flaky" in content
    assert "- Retries: up to 1 per test (1 test tried again, 1 flaky, " in content
    assert "- Isolation: none\n" in content
    section = _section(content, "test_flaky")
    assert "Status: flaky (passed on attempt 2, after 1 failed attempt)" in section
    first, second = section.split("#### Attempt 2: passed")
    assert "- `try 1`" in first
    assert "`try 2`" not in first
    assert "Failure save: " in first
    assert "Failure capture: " in first
    assert "not this time" in first
    assert "Fresh save: reloaded" in second
    assert "- `reload_probe` (step: reload)" in second
    assert "- `try 2`" in second
    assert "`try 1`" not in second
    assert "#### Error" not in second

    outcomes = {
        r.scenario.split("::")[-1]: r.outcome
        for r in _journal_records(pytester.path / "j.jsonl")
        if r.kind == "scenario"
    }
    # its longer duration never feeds the estimates
    assert outcomes == {"test_before": "passed", "test_flaky": "failed", "test_after": "passed"}


def test_allow_flaky_only_changes_the_exit_code(pytester, run, fake_game):
    pytester.makepyfile(FLAKY_TESTS)
    result = run(*RETRY, "--ck3-allow-flaky")
    assert result.ret == pytest.ExitCode.OK
    assert _counts(result) == {"passed": 2, "flaky": 1}
    result.stdout.fnmatch_lines(["1 flaky test: accepted with --ck3-allow-flaky"])
    assert "Status: flaky" in _report(pytester)


def test_retry_of_the_last_test_does_not_close_the_game(pytester, run, fake_game):
    pytester.makepyfile(FLAKY_TESTS.split("def test_after")[0])
    result = run(*RETRY)
    assert _counts(result) == {"passed": 1, "flaky": 1}
    assert [c[0] for c in fake_game] == ["launch", "save", "reload", "close"]


def test_retry_that_fails_again_fails_once(pytester, run, fake_game):
    pytester.makepyfile("def test_boom(game):\n    game.run('x')\n    assert False, 'always'\n")
    result = run("--run-game", "--ck3-save", "s", "--ck3-retries", "2")
    assert _counts(result) == {"failed": 1}
    result.stdout.fnmatch_lines(["*attempt 1 failed in call (failed again)*"])
    section = _section(_report(pytester), "test_boom")
    assert "Status: failed (3 attempts)" in section
    assert [f"Attempt {n}: failed" in section for n in (1, 2, 3)] == [True] * 3
    # each attempt keeps its own image and its own save
    assert "test_boom_failure.webp" in section
    assert "test_boom_attempt_2_failure.webp" in section
    assert "test_boom_attempt_3_failure.webp" in section
    assert len({c[1] for c in fake_game if c[0] == "save"}) == 3


def test_retry_with_a_failing_function_fixture(pytester, run, fake_game):
    pytester.makepyfile(
        """
import pytest

tries = []

@pytest.fixture
def ready(game):
    tries.append("up")
    game.run("prepare")
    assert tries.count("up") == 2
    yield
    tries.append("down")

def test_it(ready, tmp_path):
    pass

def test_teardown_ran(game):
    assert tries == ["up", "up", "down"]
"""
    )
    result = run(*RETRY)
    assert _counts(result) == {"passed": 1, "flaky": 1}
    result.stdout.fnmatch_lines(["*attempt 1 failed in setup (flaky)*"])
    assert "#### Attempt 1: error" in _report(pytester)


@pytest.mark.parametrize("scope", ["module", "session"])
def test_no_retry_when_a_shared_fixture_failed(pytester, run, fake_game, scope):
    pytester.makepyfile(
        f"""
import pytest

@pytest.fixture(scope="{scope}")
def world(game):
    game.run("prepare")
    assert False, "broken world"

def test_it(world):
    pass
"""
    )
    result = run(*RETRY)
    assert _counts(result) == {"errors": 1}
    result.stdout.no_fnmatch_line("*trying again*")


def test_no_retry_when_the_game_is_gone(pytester, run, fake_game):
    pytester.makepyfile("def test_it(game):\n    game.process.returncode = 1\n    assert False\n")
    result = run(*RETRY)
    assert _counts(result) == {"failed": 1}
    result.stdout.no_fnmatch_line("*trying again*")


def test_failed_reload_of_a_retry_stops_the_game_tests(pytester, run, fake_game):
    FakeGame.reload_error = RuntimeError("no menu")
    pytester.makepyfile(FLAKY_TESTS)
    result = run(*RETRY)
    assert _counts(result) == {"passed": 1, "errors": 2}
    result.stdout.fnmatch_lines(["*attempt 1 failed in call (failed again)*", "*not this time*"])
    assert "Status: error (2 attempts)" in _report(pytester)
    assert [c[0] for c in fake_game].count("reload") == 1


def test_a_skip_on_the_second_attempt_does_not_hide_the_failure(pytester, run, fake_game):
    pytester.makepyfile(
        """
import pytest

tries = []

def test_it(game):
    tries.append(1)
    if len(tries) == 2:
        pytest.skip("not now")
    assert False
"""
    )
    result = run(*RETRY)
    assert result.ret == pytest.ExitCode.TESTS_FAILED
    assert _counts(result) == {"flaky": 1}
    assert "Status: flaky (skipped on attempt 2, after 1 failed attempt)" in _report(pytester)


def test_ctrl_c_during_a_retry_is_not_flaky(pytester, run, fake_game):
    pytester.makepyfile(
        """
tries = []

def test_it(game):
    tries.append(1)
    if len(tries) == 2:
        raise KeyboardInterrupt
    assert False
"""
    )
    result = run(*RETRY, ctrl_c=True)
    assert result.ret == pytest.ExitCode.INTERRUPTED
    content = _report(pytester)
    assert "Status: failed (2 attempts)" in content
    assert "#### Attempt 2: interrupted" in content
    assert fake_game[-1] == ("close",)


def test_maxfail_counts_a_test_once(pytester, run, fake_game):
    pytester.makepyfile(FLAKY_TESTS + "\ndef test_boom(game):\n    assert False\n")
    result = run(*RETRY, "-x")
    assert _counts(result) == {"passed": 2, "flaky": 1, "failed": 1}


def test_captured_output_of_the_attempt_before_is_dropped(pytester, run, fake_game):
    pytester.makepyfile(FLAKY_TESTS.replace("== 2,", "== 3,"))
    out = run(*RETRY).stdout.str()
    assert "output of try 2" in out
    assert "output of try 1" not in out


def test_retry_is_recorded_in_the_junit_file(pytester, run, fake_game):
    pytester.makepyfile(FLAKY_TESTS)
    run(*RETRY, "--junitxml=r.xml")
    suite = ElementTree.parse(pytester.path / "r.xml").getroot().find("testsuite")  # noqa: S314
    assert (suite.get("tests"), suite.get("failures")) == ("3", "0")
    case = next(c for c in suite.iter("testcase") if c.get("name") == "test_flaky")
    properties = {p.get("name"): p.get("value") for p in case.iter("property")}
    assert properties == {"ck3_attempts": "2", "ck3_flaky": "true"}
    # the failure of the first attempt is there, as Maven Surefire writes it
    (flaky,) = case.findall("flakyFailure")
    assert flaky.get("message").startswith("AssertionError: not this time")
    assert "not this time" in flaky.find("stackTrace").text
    assert case.find("failure") is None
    others = [c for c in suite.iter("testcase") if c.get("name") != "test_flaky"]
    assert all(not list(c) for c in others)


def test_junit_keeps_every_failed_attempt(pytester, run, fake_game):
    pytester.makepyfile(
        """
import pytest

tries = []

@pytest.fixture
def ready(game):
    tries.append(1)
    assert len(tries) != 1, "setup broke"

def test_boom(ready):
    assert False, f"try {len(tries)}"
"""
    )
    run("--run-game", "--ck3-save", "s", "--ck3-retries", "2", "--junitxml=r.xml")
    suite = ElementTree.parse(pytester.path / "r.xml").getroot().find("testsuite")  # noqa: S314
    assert (suite.get("tests"), suite.get("failures"), suite.get("errors")) == ("1", "1", "0")
    case = suite.find("testcase")
    assert [child.tag for child in case if child.tag != "properties"] == [
        "failure",
        "rerunError",
        "rerunFailure",
    ]
    assert "try 3" in case.find("failure").get("message")
    assert "setup broke" in case.find("rerunError").get("message")
    assert "try 2" in case.find("rerunFailure").get("message")


RERUNS_OPTION = """
def pytest_addoption(parser):
    parser.addoption("--reruns", type=int, default=0)  # as pytest-rerunfailures
"""


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        (("--ck3-retries", "1"), "*--reruns does not apply to tests that use the game*"),
        ((), "*--reruns runs a failed game test again without reloading the save*"),
    ],
)
def test_warning_with_pytest_rerunfailures(pytester, run, fake_game, args, expected):
    pytester.makeconftest(RERUNS_OPTION)
    pytester.makepyfile("def test_it(game):\n    pass\n")
    result = run("--run-game", "--ck3-save", "s", "--reruns", "2", *args)
    result.stdout.fnmatch_lines([expected])


def test_no_warning_without_reruns(pytester, run, fake_game):
    pytester.makeconftest(RERUNS_OPTION)
    pytester.makepyfile("def test_it(game):\n    pass\n")
    result = run("--run-game", "--ck3-save", "s", "--ck3-retries", "1")
    result.stdout.no_fnmatch_line("*--reruns*")


def test_trace_keeps_the_images_of_both_attempts(pytester, run, fake_game):
    pytester.makepyfile(FLAKY_TESTS)
    run(*RETRY, "--ck3-trace=on-failure")
    folders = [p for p in _captures_dir(pytester).iterdir() if p.is_dir()]
    assert len(folders) == 2
    assert all((folder / "000_start.webp").is_file() for folder in folders)


def test_retries_leave_other_tests_to_pytest(pytester, run, fake_game):
    pytester.makepyfile("def test_offline():\n    assert False\n")
    result = run(*RETRY)
    assert _counts(result) == {"failed": 1}
    assert fake_game == []


def test_retries_need_the_screen_extra(pytester, run, fake_game, monkeypatch):
    monkeypatch.setattr(plugin, "missing_screen_modules", lambda: ["winocr"])
    pytester.makepyfile(TWO_GAME_TESTS)
    result = run(*RETRY)
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(["*--ck3-retries, and Game.reload() needs the screen extra*"])
    assert fake_game == []


def test_negative_retries_are_refused(pytester, run, fake_game):
    result = run("--run-game", "--ck3-save", "s", "--ck3-retries=-1")
    assert result.ret == pytest.ExitCode.USAGE_ERROR


# --- game left open after a failure (--ck3-keep-open) -------------------------------------

KEEP = ("--run-game", "--ck3-save", "s", "--ck3-keep-open")

KEEP_TESTS = """
import pytest

@pytest.fixture
def world(game):
    yield game
    game.run("undo")

def test_good(game):
    pass

def test_bad(world):
    world.run("break")
    assert False, "broken"

def test_never_run(game):
    pass
"""


@pytest.fixture
def visit(fake_game, monkeypatch):
    """Replace the wait by a player who looks around; record what happens around it."""
    monkeypatch.delenv("CI", raising=False)
    events = fake_game
    seen = types.SimpleNamespace(guarded=True, act=lambda game: None)

    def wait(game, test, say):
        events.append(("wait", test, [entry.command for entry in game.history]))
        say("looking around")
        seen.act(game)
        return plugin.keep_open.KeptOpen(test, 75.0, "you pressed Enter")

    monkeypatch.setattr(plugin.keep_open, "is_watched", lambda game: seen.guarded)
    monkeypatch.setattr(plugin.keep_open, "wait", wait)
    return seen


def test_keep_open_waits_before_the_teardown_then_ends_the_run(pytester, run, fake_game, visit):
    visit.act = lambda game: FakeGame.error_lines.append("typed by the player")
    pytester.makepyfile(KEEP_TESTS)
    result = run(*KEEP, "--ck3-fail-on-errors", "--ck3-journal", "j.jsonl")

    assert _counts(result) == {"passed": 1, "failed": 1}
    assert result.ret == pytest.ExitCode.TESTS_FAILED
    result.stdout.fnmatch_lines(["looking around", "*the game was left open after a failure*"])
    names = [c[0] for c in fake_game]
    assert names == ["launch", "save", "wait", "close"]
    wait = fake_game[2]
    assert wait[1].endswith("::test_bad")
    assert "undo" not in wait[2]  # the fixtures of the test were still in place

    content = _report(pytester)
    assert "- Left open: 1 min 15 s after `" in content
    assert "failed, until you pressed Enter; the run stopped there" in content
    assert "typed by the player" not in content
    records = _journal_records(pytester.path / "j.jsonl")
    assert [r.outcome for r in records if r.kind == "series"] == ["failed"]


def test_keep_open_does_nothing_without_a_failure(pytester, run, fake_game, visit):
    pytester.makepyfile(TWO_GAME_TESTS)
    assert _counts(run(*KEEP)) == {"passed": 2}
    assert [c[0] for c in fake_game] == ["launch", "close"]
    assert "Left open" not in _report(pytester)


def test_keep_open_after_a_failed_setup(pytester, run, fake_game, visit):
    pytester.makepyfile(KEEP_TESTS.replace("    yield game", "    assert False\n    yield game"))
    assert _counts(run(*KEEP)) == {"passed": 1, "errors": 1}
    assert "wait" in [c[0] for c in fake_game]


def test_keep_open_needs_a_running_game(pytester, run, fake_game, visit):
    pytester.makepyfile(
        "def test_it(game):\n    game.process.returncode = 1\n    assert False\n\n"
        "def test_offline():\n    assert False\n"
    )
    assert _counts(run(*KEEP)) == {"failed": 2}
    assert [c[0] for c in fake_game] == ["launch", "close"]


def test_game_is_not_left_open_when_nothing_would_restore_the_files(
    pytester, run, fake_game, visit
):
    visit.guarded = False
    pytester.makepyfile(KEEP_TESTS)
    result = run(*KEEP)
    result.stdout.fnmatch_lines(["*the game is not left open*"])
    assert _counts(result) == {"passed": 2, "failed": 1}
    assert [c[0] for c in fake_game] == ["launch", "save", "close"]


def test_keep_open_error_still_closes_the_game(pytester, run, fake_game, visit):
    def boom(game):
        raise OSError("no terminal")

    visit.act = boom
    pytester.makepyfile(KEEP_TESTS)
    result = run(*KEEP)
    assert _counts(result) == {"passed": 1, "failed": 1}
    assert [c[0] for c in fake_game][-1] == "close"


def test_keep_open_only_after_the_last_attempt(pytester, run, fake_game, visit):
    pytester.makepyfile(FLAKY_TESTS + "\ndef test_boom(game):\n    assert False\n")
    result = run(*KEEP, "--ck3-retries", "1")
    assert _counts(result) == {"passed": 2, "flaky": 1, "failed": 1}
    names = [c[0] for c in fake_game]
    assert names.count("wait") == 1
    assert names.index("wait") > len(names) - 1 - names[::-1].index("reload")


def test_keep_open_is_refused_in_ci(pytester, run, fake_game, visit, monkeypatch):
    monkeypatch.setenv("CI", "true")
    pytester.makepyfile(TWO_GAME_TESTS)
    result = run(*KEEP)
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(["*--ck3-keep-open waits for a person*"])


# --- Cleanup options -----------------------------------------------------------


def test_no_cleanup_by_default(pytester, run, fake_game):
    pytester.makepyfile(TWO_GAME_TESTS)
    run("--run-game", "--ck3-save", "s").assert_outcomes(passed=2)
    assert FakeGame.cleanup is None


def test_cleanup_options_reach_the_launch(pytester, run, fake_game):
    from puppetking.cleanup import CleanupPolicy

    pytester.makepyfile(TWO_GAME_TESTS)
    options = ("--ck3-max-runs", "5", "--ck3-max-age-days", "30", "--ck3-max-size", "5GB")
    run("--run-game", "--ck3-save", "s", *options, "--ck3-compress").assert_outcomes(passed=2)
    assert FakeGame.cleanup == CleanupPolicy(
        max_runs=5, max_age_days=30, max_size="5GB", compress=True
    )


@pytest.mark.parametrize(
    "option",
    [
        ("--ck3-max-runs", "0"),
        ("--ck3-max-runs", "many"),
        ("--ck3-max-age-days", "nan"),
        ("--ck3-max-size", "big"),
    ],
)
def test_a_bad_cleanup_option_is_a_usage_error(pytester, run, fake_game, option):
    pytester.makepyfile(TWO_GAME_TESTS)
    result = run("--run-game", "--ck3-save", "s", *option)
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(["*--ck3-max-runs, --ck3-max-age-days or --ck3-max-size:*"])
    assert fake_game == []


# --- results.json -------------------------------------------------------------------------
MIXED_TESTS = """
import pytest

def test_ok(game):
    pass

def test_bad(game):
    assert 1 == 2, "wrong gold"

def test_said(game):
    pytest.fail("said so\\nmore", pytrace=False)

def test_offline():
    pass
"""


def _results(pytester, name="puppetking-results/results.json") -> dict:
    return json.loads((pytester.path / name).read_text(encoding="utf-8"))


def _by_test(results: dict) -> dict:
    return {
        item["test"].split("::")[-1]: (item["status"], item["flaky"], item["error"])
        for item in results["tests"]
    }


def test_results_are_written_next_to_the_report(pytester, run, fake_game):
    pytester.makepyfile(MIXED_TESTS)
    result = run("--run-game", "--ck3-save", "s", "--ck3-mods", "mod/a.mod")
    result.stdout.fnmatch_lines(["Puppet King results: puppetking-results/results.json"])
    results = _results(pytester)
    assert (results["save"], results["mods"], results["stopped"]) == ("s", ["mod/a.mod"], False)
    assert _by_test(results) == {
        "test_ok": ("passed", False, None),
        "test_bad": ("failed", False, "AssertionError: wrong gold"),
        "test_said": ("failed", False, "Failed: said so"),
        "test_offline": ("passed", False, None),
    }


def test_results_of_the_run_before_are_kept(pytester, run, fake_game):
    pytester.makepyfile(TWO_GAME_TESTS)
    run("--run-game", "--ck3-save", "one")
    result = run("--run-game", "--ck3-save", "two")
    result.stdout.fnmatch_lines(
        ["*results.json (run before: puppetking-results/results-????????-??????.json)"]
    )
    kept = list((pytester.path / "puppetking-results").glob("results-*.json"))
    assert len(kept) == 1
    assert json.loads(kept[0].read_text(encoding="utf-8"))["save"] == "one"
    assert _results(pytester)["save"] == "two"


def test_ck3_results_chooses_the_file(pytester, run, fake_game):
    pytester.makepyfile(TWO_GAME_TESTS)
    run("--run-game", "--ck3-save", "s", "--ck3-results", "runs/before.json")
    assert len(_results(pytester, "runs/before.json")["tests"]) == 2
    assert not (pytester.path / "puppetking-results" / "results.json").exists()


def test_ck3_results_refuses_a_folder(pytester, run, fake_game):
    pytester.makepyfile(TWO_GAME_TESTS)
    pytester.mkdir("runs")
    result = run("--run-game", "--ck3-save", "s", "--ck3-results", "runs")
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(["*--ck3-results takes a file*"])
    assert fake_game == []


def test_no_results_without_run_game(pytester, run, fake_game):
    pytester.makepyfile(TWO_GAME_TESTS)
    run("--ck3-results", "r.json")
    assert not (pytester.path / "r.json").exists()


def test_a_run_stopped_by_x_is_marked(pytester, run, fake_game):
    pytester.makepyfile(MIXED_TESTS)
    run("--run-game", "--ck3-save", "s", "-x")
    results = _results(pytester)
    assert results["stopped"] is True
    assert list(_by_test(results)) == ["test_ok", "test_bad"]


def test_x_on_the_last_test_does_not_stop_anything(pytester, run, fake_game):
    pytester.makepyfile("def test_ok(game):\n    pass\n\ndef test_bad(game):\n    assert 0\n")
    run("--run-game", "--ck3-save", "s", "-x")
    assert _results(pytester)["stopped"] is False


def test_ctrl_c_marks_the_run_and_leaves_the_cut_test_out(pytester, run, fake_game):
    pytester.makepyfile(
        "def test_ok(game):\n    pass\n\n"
        "def test_cut(game):\n    game.run('err:late')\n    raise KeyboardInterrupt\n"
    )
    run("--run-game", "--ck3-save", "s", ctrl_c=True)
    results = _results(pytester)
    assert results["stopped"] is True
    assert list(_by_test(results)) == ["test_ok"]


def test_a_collection_error_marks_the_run(pytester, run, fake_game):
    pytester.makepyfile(test_a=TWO_GAME_TESTS, test_b="import nothing_like_this")
    run("--run-game", "--ck3-save", "s")
    results = _results(pytester)
    assert (results["stopped"], results["tests"]) == (True, [])


def test_deselected_tests_do_not_mark_the_run(pytester, run, fake_game):
    pytester.makepyfile(TWO_GAME_TESTS)
    run("--run-game", "--ck3-save", "s", "-k", "one")
    results = _results(pytester)
    assert (results["stopped"], len(results["tests"])) == (False, 1)


def test_results_say_which_tests_are_flaky(pytester, run, fake_game):
    pytester.makepyfile(
        "tries = []\n\ndef test_shaky(game):\n    tries.append(1)\n"
        "    assert len(tries) > 1, 'first try'\n"
    )
    run(*RETRY)
    results = _results(pytester)
    assert results["stopped"] is False
    assert _by_test(results) == {
        "test_shaky": ("passed", True, "AssertionError: first try")
    }


def test_ctrl_c_during_a_retry_keeps_the_failure(pytester, run, fake_game):
    pytester.makepyfile(
        "tries = []\n\ndef test_shaky(game):\n    tries.append(1)\n"
        "    if len(tries) > 1:\n        raise KeyboardInterrupt\n"
        "    assert 0, 'first try'\n"
    )
    run(*RETRY, ctrl_c=True)
    results = _results(pytester)
    assert results["stopped"] is True
    assert _by_test(results)["test_shaky"][0] == "failed"
    assert "first try" in _by_test(results)["test_shaky"][2]


def test_results_that_cannot_be_written_do_not_hide_the_run(
    pytester, run, fake_game, monkeypatch
):
    def refuse(*_args):
        raise PermissionError("in use")

    monkeypatch.setattr(plugin, "write_results", refuse)
    pytester.makepyfile(TWO_GAME_TESTS)
    result = run("--run-game", "--ck3-save", "s")
    result.assert_outcomes(passed=2)
    result.stdout.fnmatch_lines(["Puppet King results failed: PermissionError: in use"])
    assert (pytester.path / "puppetking-results" / "report.md").is_file()


# --- The mod files, checked by ck3-tiger before the launch


@pytest.fixture
def modded(fake_game, tiger, pytester):
    """The fake game, with an installed copy, two mods and the fake ck3-tiger."""
    (pytester.path / "ck3" / "game").mkdir(parents=True)
    user_dir = pytester.path / "user"
    for name in ("my_mod", "other"):
        (user_dir / "mod" / name).mkdir(parents=True)
        (user_dir / "mod" / f"{name}.mod").write_text(f'path="mod/{name}"', encoding="utf-8")
    module = sys.modules["puppetking.game"]
    module.find_exe = lambda: pytester.path / "ck3" / "binaries" / "ck3.exe"
    module.installed_version = lambda exe=None: "1.21.2"
    module.launch_user_dir = lambda wanted, options: (wanted or user_dir, options)
    check = tiger_mod.TigerCheck(mods=(tiger_mod.ModCheck("mod/my_mod.mod", "x"),))
    tiger_mod.write_record(pytester.path / "record.json", check, created="today")
    pytester.makepyfile(TWO_GAME_TESTS)
    return fake_game


MODDED = ("--run-game", "--ck3-save", "s", "--ck3-mods", "mod/my_mod.mod")


def _written_report(pytester) -> str:
    return (pytester.path / "puppetking-results" / "report.md").read_text(encoding="utf-8")


def test_tiger_checks_once_before_the_launch(pytester, run, modded, tiger, monkeypatch):
    seen = []
    launch = FakeGame.launch.__func__

    def launch_after(cls, *args, **kwargs):
        seen.append(len(tiger.checks))
        return launch(cls, *args, **kwargs)

    monkeypatch.setattr(FakeGame, "launch", classmethod(launch_after))
    tiger.answers(remarks={"my_mod.mod": [remark()]})
    result = run(*MODDED)
    result.assert_outcomes(passed=2)
    assert seen == [1] and len(tiger.checks) == 1
    result.stdout.fnmatch_lines(
        ["Checking the mod files with ck3-tiger...", "*1 remark (error: 1)*", "*--save-baseline*"]
    )
    assert "add --ck3-tiger-baseline tiger-record.json" in result.stdout.str()
    report = _written_report(pytester)
    assert "## Mod files checked by ck3-tiger" in report and "] made-up: " in report


def test_tiger_missing_failed_or_not_wanted(pytester, run, modded, tiger, monkeypatch):
    result = run(*MODDED, "--ck3-no-tiger")
    result.assert_outcomes(passed=2)
    assert tiger.checks == [] and "ck3-tiger" not in _written_report(pytester)
    result = run("--run-game", "--ck3-save", "s")
    assert tiger.checks == [] and "Mod files not checked" not in result.stdout.str()
    tiger.answers(exit=1)
    result = run(*MODDED)
    result.assert_outcomes(passed=2)
    assert "not checked, ck3-tiger ended with exit code 1" in _written_report(pytester)
    monkeypatch.delenv("PUPPETKING_TIGER")
    result = run(*MODDED)
    result.assert_outcomes(passed=2)
    result.stdout.fnmatch_lines(["*Mod files not checked: ck3-tiger not found*amtep/tiger*"])
    assert "ck3-tiger" not in _written_report(pytester)


STOP = ("--ck3-tiger-stop", "--ck3-tiger-baseline", "record.json")


@pytest.mark.parametrize("extra", [(), ("--ck3-retries", "1")])
def test_tiger_stop_ends_the_session(pytester, run, modded, tiger, extra):
    tiger.answers(remarks={"my_mod.mod": [remark()]})
    result = run(*MODDED, *STOP, *extra)
    assert result.ret == 2
    assert modded == []
    text = result.stdout.str() + result.stderr.str()
    assert "mod/my_mod.mod has 1 new remark (error or fatal). The game was not launched." in text
    assert not re.search(r"\d (failed|error)", result.stdout.str())
    report = _written_report(pytester)
    assert "0 failed, 0 skipped, 0 error" in report
    assert "Launch error: stopped by --ck3-tiger-stop" in report


@pytest.mark.parametrize("reason", ["unknown mod", "failure", "missing"])
def test_tiger_stop_when_the_check_is_not_complete(run, modded, tiger, monkeypatch, reason):
    mod = "mod/other.mod" if reason == "unknown mod" else "mod/my_mod.mod"
    if reason == "failure":
        tiger.answers(raw="?")
    elif reason == "missing":
        monkeypatch.delenv("PUPPETKING_TIGER")
    assert run("--run-game", "--ck3-save", "s", "--ck3-mods", mod, *STOP).ret == 2
    assert modded == []


def test_tiger_stop_lets_a_clean_mod_through(run, modded, tiger):
    tiger.answers(remarks={"my_mod.mod": [remark(severity="warning")]})
    run(*MODDED, *STOP).assert_outcomes(passed=2)


@pytest.mark.parametrize(
    ("options", "message"),
    [
        (["--ck3-tiger-stop"], "*--ck3-tiger-stop needs --ck3-tiger-baseline*"),
        ([*STOP, "--ck3-no-tiger"], "*cannot be used together*"),
        (["--ck3-tiger-baseline", "none.json"], "*cannot read the record*none.json*"),
    ],
)
def test_refused_tiger_options(run, modded, tiger, options, message):
    result = run(*MODDED, *options)
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines([message])
    assert modded == [] and tiger.checks == []


def test_ctrl_c_during_the_tiger_check(run, modded, monkeypatch):
    def interrupted(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(tiger_mod, "_call", interrupted)
    result = run(*MODDED, ctrl_c=True)
    assert result.ret == pytest.ExitCode.INTERRUPTED
    assert modded == []
