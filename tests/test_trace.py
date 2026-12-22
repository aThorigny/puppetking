"""Offline tests for the steps collected for the reports."""

from __future__ import annotations

import types
from pathlib import Path

import pytest

from puppetking.trace import MAX_GAME_ERRORS, StepCollector


class _Game:
    def __init__(self, output: Path) -> None:
        self.output = output
        self.date = "1066.9.15"
        self.history: list = []
        self.current_step_path: tuple[str, ...] = ()
        self.error_lines: list[str] = []
        self._listeners: list = []
        self._series = types.SimpleNamespace(_last_expected=2.0)

    def errors(self) -> list[str]:
        return list(self.error_lines)

    def sent(self, command: str, probe: bool = False) -> None:
        self.history.append(types.SimpleNamespace(command=command, probe=probe))


@pytest.fixture
def game(tmp_path) -> _Game:
    return _Game(tmp_path)


@pytest.fixture
def collector(game) -> StepCollector:
    collector = StepCollector(game.output)
    collector.attach(game)
    return collector


RECORD = types.SimpleNamespace(seconds=1.25, slow=True)


def test_fields_of_a_step(game, collector):
    game.sent("before the step")
    game.current_step_path = ("t::a", "a  step\nname")
    collector.enter("t::a", "body")
    collector.on_action_start("advance", "advance 30")
    game.sent("tick_day 30")
    game.sent("effect debug_log_date = yes", probe=True)
    game.date = "1066.10.15"
    game.error_lines += ["one", "  ", "two"]
    collector.on_action_end(RECORD, None, {"days": 30})
    (step,) = collector.tests["t::a"]
    assert (step.number, step.kind, step.label, step.phase) == (1, "advance", "advance 30", "body")
    assert (step.duration, step.usual, step.slow, step.ok) == (1.25, 2.0, True, True)
    assert (step.date_before, step.date_after, step.days) == ("1066.9.15", "1066.10.15", 30)
    assert step.steps == ("a step name",)
    assert [(c.text, c.probe) for c in step.commands] == [
        ("tick_day 30", False),
        ("effect debug_log_date = yes", True),
    ]
    assert step.game_errors == ["one", "two"]
    assert step.error is None


def test_texts_have_their_paths_cleaned(game, collector):
    home = Path.home() / "mods" / "x.txt"
    collector.enter("t::a", "body")
    collector.on_action_start("run", f"run {home}")
    game.sent(f"run {home}")
    game.error_lines.append(f"bad file {game.output / 'a.txt'}")
    collector.on_action_end(RECORD, RuntimeError(f"no {home}"), {"reply": f"read {home}"})
    (step,) = collector.tests["t::a"]
    texts = [step.label, step.commands[0].text, step.error, step.result, *step.game_errors]
    assert not any(str(Path.home()) in text or str(game.output) in text for text in texts)
    assert step.game_errors == ["bad file a.txt"]
    assert step.error.startswith("RuntimeError: no ~")


def test_only_actions_of_a_test_are_kept(game, collector):
    collector.on_action_start("run", "outside")
    collector.on_action_end(RECORD, None, {})
    collector.enter("t::a", "teardown")
    collector.on_action_start("close", "close")
    collector.on_action_end(RECORD, None, {})
    collector.leave()
    collector.on_action_start("save", "failure save")
    collector.on_action_end(None, None, {})
    assert collector.tests == {}


def test_missing_timing_record_and_many_errors(game, collector):
    collector.enter("t::a", "body")
    collector.on_action_start("run", "x")
    game.error_lines += [f"line {i}" for i in range(MAX_GAME_ERRORS + 7)]
    collector.on_action_end(None, None, {})
    (step,) = collector.tests["t::a"]
    assert step.duration is None
    assert len(step.game_errors) == MAX_GAME_ERRORS
    assert step.game_errors_left_out == 7


def test_error_log_that_cannot_be_read_or_starts_again(game, collector):
    collector.enter("t::a", "body")
    game.error_lines = ["a", "b"]
    collector.on_action_start("run", "x")
    collector.on_action_end(RECORD, None, {})
    game.error_lines = ["new"]
    collector.on_action_start("run", "y")
    collector.on_action_end(RECORD, None, {})
    del game.error_lines
    collector.on_action_start("run", "z")
    collector.on_action_end(RECORD, None, {})
    assert [s.game_errors for s in collector.tests["t::a"]] == [["a", "b"], ["new"], []]


def test_failure_inside_an_exception_group_and_first_failure_wins(game, collector):
    collector.enter("t::a", "body")
    collector.on_action_start("run", "x")
    error = RuntimeError("x")
    collector.on_action_end(RECORD, error, {})
    collector.leave()
    collector.failed("t::a", "body", ExceptionGroup("both", [ValueError(), error]))
    collector.failed("t::a", "teardown", None)
    failure = collector.failures["t::a"]
    assert (failure.phase, failure.step, failure.in_step) == ("body", 1, True)
