"""Offline unit tests for puppetking.soft_check."""

from __future__ import annotations

import inspect
import sys
import types
from contextlib import contextmanager
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

import puppetking
import puppetking.pytest_plugin as plugin
from puppetking import SoftCheck, SoftCheckError, soft_checks
from puppetking.guardian import Report
from puppetking.soft_check import Failure


class _Unrepr:
    def __repr__(self) -> str:
        raise RuntimeError("bad repr")


class _Unbool:
    def __bool__(self) -> bool:
        raise RuntimeError


class _FakeGame:
    """Minimal stand-in for puppetking.game.Game for pytester report tests."""

    def __init__(self, output: Path) -> None:
        self.output = Path(output)
        self.date: str | None = "1066.9.15"
        self.report: Report | None = None
        self.history: list[object] = []
        self.current_step: str | None = None
        self.current_step_path: tuple[str, ...] = ()
        self.screen = types.SimpleNamespace(captures=[])
        self.timings: tuple[object, ...] = ()
        self.process = types.SimpleNamespace(poll=lambda: None)
        self.guardian = types.SimpleNamespace(
            saves_dir=self.output / "_fake_saves",
            user_dir=None,
        )

    @classmethod
    def launch(cls, save, *, output, mods=(), options=(), series=None):
        del save, mods, options, series
        return cls(Path(output))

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

    def errors(self) -> list[str]:
        return []

    def close(self) -> Report:
        self.report = Report()
        return self.report


def test_public_exports() -> None:
    assert puppetking.SoftCheck is SoftCheck
    assert puppetking.SoftCheckError is SoftCheckError
    assert puppetking.soft_checks is soft_checks
    assert isinstance(soft_checks(), SoftCheck)
    assert issubclass(SoftCheckError, AssertionError)


def test_all_methods_pass_and_return_true() -> None:
    with soft_checks() as check:
        assert check.true(True, "true literal") is True
        assert check.true([1]) is True
        assert check.false(False, "false literal") is True
        assert check.false(0) is True
        assert check.equal(162, 162, "culture id") is True
        assert check.not_equal(1, 2, "different") is True
        assert check.at_least(100, 100, "exact min") is True
        assert check.at_least(150, 100) is True
        assert check.at_most(5, 5, "exact max") is True
        assert check.at_most(3, 5) is True
        assert check.between(1, 1, 3, "low bound") is True
        assert check.between(2, 1, 3, "middle") is True
        assert check.between(3, 1, 3, "high bound") is True
        assert check.approx(1.5, 1.5 + 1e-7, "close float") is True
        assert check.contains(["brave", "just"], "brave", "has trait") is True
        assert check.not_contains(["brave", "just"], "craven", "no craven") is True
        assert check.total == 16
        assert check.passed == 16
        assert check.failures == []

    assert check.total == 16
    assert check.passed == 16
    assert check.failures == []


def test_empty_block_does_not_raise() -> None:
    with soft_checks() as check:
        pass
    assert check.total == 0
    assert check.passed == 0
    assert check.failures == []


def test_all_methods_fail_with_default_labels_and_expected_texts() -> None:
    check = soft_checks()
    assert check.true(False) is False
    assert check.false(1) is False
    assert check.equal(37, 162) is False
    assert check.not_equal(5, 5) is False
    assert check.at_least(28.5, 100) is False
    assert check.at_most(8, 5) is False
    assert check.between(4, 1, 3) is False
    assert check.between(0, 1, 3) is False
    assert check.approx(2.0, 1.5) is False
    assert check.contains(["a"], "x") is False
    assert check.not_contains(["x"], "x") is False

    assert check.total == 11
    assert check.passed == 0
    failures = check.failures
    assert len(failures) == 11
    assert all(isinstance(f, Failure) for f in failures)
    assert [(f.index, f.label, f.expected, f.actual) for f in failures] == [
        (1, "true", "expected true", "False"),
        (2, "false", "expected false", "1"),
        (3, "equal", "expected 162", "37"),
        (4, "not_equal", "expected not 5", "5"),
        (5, "at_least", "expected at least 100", "28.5"),
        (6, "at_most", "expected at most 5", "8"),
        (7, "between", "expected between 1 and 3", "4"),
        (8, "between", "expected between 1 and 3", "0"),
        (9, "approx", "expected about 1.5", "2.0"),
        (10, "contains", "expected to contain 'x'", "['a']"),
        (11, "not_contains", "expected not to contain 'x'", "['x']"),
    ]
    assert all(f.file == "test_soft_check.py" and f.line > 0 for f in failures)

    with pytest.raises(FrozenInstanceError):
        failures[0].label = "mutated"  # type: ignore[misc]

    failures.clear()
    assert len(check.failures) == 11


def test_message_format_and_line_numbers() -> None:
    frame = inspect.currentframe()
    assert frame is not None
    with pytest.raises(SoftCheckError) as exc_info:
        with soft_checks() as check:
            check.equal(162, 162, "passing one")
            line_culture = frame.f_lineno + 1
            check.equal(37, 162, "culture id")
            line_gold = frame.f_lineno + 1
            check.at_least(28.51557, 100, "gold after the event")
            check.true(True, "passing two")
            line_trait = frame.f_lineno + 1
            check.true(False, "brave trait")

    expected_message = "\n".join(
        [
            "3 of 5 checks failed:",
            f"  1. culture id: expected 162, got 37 (test_soft_check.py:{line_culture})",
            "  2. gold after the event: expected at least 100, got 28.51557 "
            f"(test_soft_check.py:{line_gold})",
            f"  3. brave trait: expected true, got False (test_soft_check.py:{line_trait})",
        ]
    )
    assert str(exc_info.value) == expected_message
    assert check.total == 5
    assert check.passed == 2
    assert len(check.failures) == 3


def test_single_failure_header_format() -> None:
    with pytest.raises(SoftCheckError) as exc_info:
        with soft_checks() as check:
            check.equal(1, 2)
    lines = str(exc_info.value).splitlines()
    assert lines[0] == "1 of 1 checks failed:"
    assert lines[1].startswith("  1. equal: expected 2, got 1 (test_soft_check.py:")


def test_caught_by_except_assertion_error() -> None:
    with pytest.raises(AssertionError) as exc_info:
        with soft_checks() as check:
            check.equal(1, 2, "one")
    assert isinstance(exc_info.value, SoftCheckError)
    assert "1 of 1 checks failed:" in str(exc_info.value)


def test_failure_list_capped_at_fifteen() -> None:
    with pytest.raises(SoftCheckError) as exc_info:
        with soft_checks() as check:
            check.true(True, "ok 1")
            check.true(True, "ok 2")
            for idx in range(1, 19):
                check.equal(idx, 0, f"item {idx}")

    assert check.total == 20
    assert check.passed == 2
    assert len(check.failures) == 18

    lines = str(exc_info.value).splitlines()
    assert len(lines) == 17
    assert lines[0] == "18 of 20 checks failed:"
    assert lines[1].startswith("  1. item 1: expected 0, got 1 ")
    assert lines[15].startswith("  15. item 15: expected 0, got 15 ")
    assert lines[16] == "  … and 3 more"
    assert "item 16" not in str(exc_info.value)


def test_fifteen_failures_has_no_more_line() -> None:
    with pytest.raises(SoftCheckError) as exc_info:
        with soft_checks() as check:
            for idx in range(1, 16):
                check.equal(idx, 0, f"item {idx}")

    lines = str(exc_info.value).splitlines()
    assert len(lines) == 16
    assert lines[0] == "15 of 15 checks failed:"
    assert lines[15].startswith("  15. item 15: ")
    assert "… and" not in str(exc_info.value)


def test_repr_truncated_to_200_characters() -> None:
    long_actual = "a" * 300
    long_expected = "b" * 300
    exact_200 = "c" * 198  # repr adds 2 quote characters -> length 200

    check = soft_checks()
    check.equal(long_actual, long_expected, "long values")
    check.equal(exact_200, "x", "exact limit")
    check.equal(_Unrepr(), 1, "broken repr")

    long_fail, exact_fail, broken_fail = check.failures
    assert len(long_fail.actual) == 200
    assert long_fail.actual.endswith("…")
    expected_repr = long_fail.expected.removeprefix("expected ")
    assert len(expected_repr) == 200
    assert expected_repr.endswith("…")

    assert len(exact_fail.actual) == 200
    assert not exact_fail.actual.endswith("…")

    assert broken_fail.actual == "<repr failed: RuntimeError: bad repr>"


def test_exception_in_block_propagates_with_note() -> None:
    with pytest.raises(ValueError, match="boom") as exc_info:
        with soft_checks() as check:
            check.equal(1, 1, "ok")
            check.equal(37, 162, "culture id")
            check.at_least(10, 100, "gold")
            raise ValueError("boom")

    notes = exc_info.value.__notes__
    assert len(notes) == 1
    assert notes[0].startswith("2 of 3 checks failed:\n")
    assert "culture id: expected 162, got 37" in notes[0]
    assert "gold: expected at least 100, got 10" in notes[0]


def test_exception_in_block_without_failures_adds_no_note() -> None:
    with pytest.raises(ValueError, match="boom") as exc_info:
        with soft_checks() as check:
            check.equal(1, 1, "ok")
            raise ValueError("boom")

    assert getattr(exc_info.value, "__notes__", []) == []


def test_comparison_raising_records_failure_and_continues() -> None:
    with pytest.raises(SoftCheckError) as exc_info:
        with soft_checks() as check:
            assert check.at_least(None, 100, "gold") is False
            assert check.between(None, 1, 3, "age") is False
            assert check.contains(None, "x", "traits") is False
            assert check.not_contains(None, "x", "no traits") is False
            assert check.approx(None, 1.5, "ratio") is False
            assert check.true(_Unbool(), "flag") is False
            assert check.equal(1, 1, "still runs") is True

    assert check.total == 7
    assert check.passed == 1
    assert len(check.failures) == 6
    assert check.failures[0].actual.startswith("None (error: TypeError:")
    assert check.failures[1].actual.startswith("None (error: TypeError:")
    assert check.failures[2].actual.startswith("None (error: TypeError:")
    assert check.failures[3].actual.startswith("None (error: TypeError:")
    assert check.failures[4].actual.startswith("None (error: TypeError:")
    assert check.failures[5].actual.endswith("(error: RuntimeError)")
    assert "6 of 7 checks failed:" in str(exc_info.value)


def test_raise_if_failed_outside_with() -> None:
    check = soft_checks()
    check.equal(1, 1, "ok")
    check.raise_if_failed()

    check.equal(1, 2, "mismatch")
    with pytest.raises(SoftCheckError) as exc_info:
        check.raise_if_failed()

    assert str(exc_info.value).startswith("1 of 2 checks failed:\n")
    assert "mismatch: expected 2, got 1" in str(exc_info.value)


def test_approx_floats() -> None:
    check = soft_checks()
    assert check.approx(28.51557, 28.515570001, "gold") is True
    assert check.approx(0.0, 1e-10, "near zero default abs") is True
    assert check.approx(0.0, 1e-8, "outside default abs") is False
    assert check.approx(100.0, 102.0, "custom rel pass", rel=0.05) is True
    assert check.approx(100.0, 110.0, "custom rel fail", rel=0.05) is False
    assert check.approx(1.0, 1.05, "custom abs pass", abs=0.1) is True
    assert check.approx(1.0, 1.2, "custom abs fail", abs=0.1) is False
    assert check.approx(1.0, 1.05, "positional tolerances", 0.1, 0.0) is True
    assert check.approx(float("nan"), 1.0, "nan") is False

    assert check.total == 9
    assert check.passed == 5
    assert [f.label for f in check.failures] == [
        "outside default abs",
        "custom rel fail",
        "custom abs fail",
        "nan",
    ]


def test_missing_frame_falls_back_to_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    def _no_frame(_depth: int = 0):
        raise ValueError("call stack is not deep enough")

    monkeypatch.setattr(sys, "_getframe", _no_frame)
    check = soft_checks()
    check.equal(1, 2, "fallback")
    assert check.failures[0].file == "<unknown>"
    assert check.failures[0].line == 0


def test_pytester_report_contains_soft_check_failures(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(plugin, "missing_screen_modules", list)
    fake_module = types.ModuleType("puppetking.game")
    fake_module.Game = _FakeGame
    monkeypatch.setitem(sys.modules, "puppetking.game", fake_module)
    monkeypatch.delenv(plugin.SAVE_ENV, raising=False)
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.setenv("LOCALAPPDATA", str(pytester.path / "_localappdata"))

    pytester.makepyfile(
        """
from puppetking import soft_checks

def test_soft_failures(game):
    with soft_checks() as check:
        check.equal(37, 162, "culture id")
        check.at_least(28.5, 100, "gold after the event")
        check.true(True, "ok check")
"""
    )
    result = pytester.runpytest_inprocess(
        "-p",
        plugin.__name__,
        "--run-game",
        "--ck3-save",
        "test_save",
        "--ck3-no-failure-save",
    )
    result.assert_outcomes(failed=1)

    report_path = pytester.path / "puppetking-results" / "report.md"
    assert report_path.is_file()
    content = report_path.read_text(encoding="utf-8")
    assert "SoftCheckError" in content
    assert "2 of 3 checks failed:" in content
    assert "culture id: expected 162, got 37" in content
    assert "gold after the event: expected at least 100, got 28.5" in content
