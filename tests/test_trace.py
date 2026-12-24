"""Offline tests for the steps collected for the reports."""

from __future__ import annotations

import types
from pathlib import Path

import pytest

from puppetking.trace import (
    MAX_GAME_ERRORS,
    MAX_LOG_LINES,
    LogPlace,
    LogSilence,
    StepCollector,
    align,
)


class _Game:
    def __init__(self, output: Path) -> None:
        self.output = output
        self.date = "1066.9.15"
        self.history: list = []
        self.current_step_path: tuple[str, ...] = ()
        self.error_lines: list[str] = []
        self.debug_log = types.SimpleNamespace(lines=[], read=lambda: [])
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


# --- Console replies and debug.log lines ---------------------------------------


def _line(text: str) -> str:
    return f"[12:00:00][C][x.cpp:1]: {text}"


def _cmd(text: str) -> str:
    return _line(f"Running console command: {text}")


def _ok(text: str) -> str:
    return _line(f"console_success: {text}")


def _step(game, collector, *commands: str, kind: str = "run", log: tuple[str, ...] = ()):
    collector.enter("t::a", "body")
    collector.on_action_start(kind, commands[0] if commands else kind)
    game.debug_log.lines += log
    for command in commands:
        game.sent(command)
    collector.on_action_end(RECORD, None, {})
    return collector.tests["t::a"][-1]


def _replies(step) -> list[tuple[str, str | None]]:
    return [(c.reply_status, c.reply) for c in step.commands]


@pytest.mark.parametrize(
    ("sent", "seen", "expected"),
    [
        ("", "", []),
        ("aba", "aba", [0, 1, 2]),
        ("aba", "", [None, None, None]),
        ("", "ab", []),
        ("aa", "a", [0, None]),
        ("abab", "abb", [0, 1, None, 2]),
        ("ab", "xaxxbx", [1, 4]),
        ("pcpd", "pppd", [0, None, 1, 3]),
    ],
)
def test_align(sent, seen, expected):
    assert align(sent, seen) == expected


def test_align_gives_up_on_unrelated_lists():
    with pytest.raises(ValueError, match="too different"):
        align(["a"] * 2000, ["b"] * 2000)


def test_replies_of_repeated_commands_and_probes(game, collector):
    game.sent("sent before the first test")
    first = _step(game, collector, "gold", "probe")
    second = _step(game, collector, "gold", "probe")
    game.debug_log.lines = [
        _cmd("sent before the first test"),
        _ok("x"),
        _cmd("gold"),
        _ok("1"),
        _cmd("probe"),
        _line("DATE: yes - 1066.9.15"),
        _ok("probe 1"),
        _cmd("gold "),
        _line("console_warning: 2"),
        _cmd("probe"),
        _line("console_success:"),
    ]
    collector.attach_log()
    assert _replies(first) == [("found", "1"), ("found", "probe 1")]
    assert _replies(second) == [("found", "console_warning: 2"), ("found", "")]
    assert first.log == [_ok("1"), _line("DATE: yes - 1066.9.15"), _ok("probe 1")]


def test_a_gap_never_shifts_the_following_replies(game, collector):
    lost = _step(game, collector, "lost")
    kept = _step(game, collector, "kept")
    last = _step(game, collector, "last")
    game.debug_log.lines = [
        _cmd("sent but not confirmed"),
        _ok("0"),
        _cmd("typed by the player"),
        _cmd("kept"),
        _ok("1"),
        _cmd("last"),  # its reply was still held back when the game was closed
    ]
    collector.attach_log()
    assert _replies(lost) == [("missing", None)]
    assert _replies(kept) == [("found", "1")]
    assert _replies(last) == [("missing", None)]
    assert (lost.log, last.log) == ([], [])


def test_lines_of_a_reload_belong_to_the_reload(game, collector):
    before = _step(game, collector, "before", log=(_cmd("before"), _ok("1")))
    reload = _step(
        game,
        collector,
        "probe",
        kind="reload",
        log=(
            _line("menu"),
            _line("Setting idler 'Load Save'"),
            _line("loading"),
            _line("Setting idler 'In Game'"),
            _cmd("probe"),
            _ok("2"),
        ),
    )
    collector.attach_log()
    assert before.log == [_ok("1"), _line("menu")]
    assert reload.log == [
        _line("Setting idler 'Load Save'"),
        _line("loading"),
        _line("Setting idler 'In Game'"),
        _ok("2"),
    ]
    assert _replies(reload) == [("found", "2")]


def test_lines_of_the_error_log_probe_are_left_out(game, collector):
    probe = "run puppetking_date_1a2b3c4d.txt"
    step = _step(game, collector, probe, kind="reload")
    game.debug_log.lines = [
        _cmd(probe),
        _line("PUPPETKING_DATE|1a2b3c4d|after=yes"),
        _line("a line of the game"),
    ]
    collector.attach_log()
    assert step.log == [_line("a line of the game")]


def test_answers_of_a_live_question_are_left_out(game, collector):
    ask = "run puppetking_q_1a2b3c4d.txt"
    step = _step(game, collector, ask)
    place = "file: run/puppetking_q_1a2b3c4d.txt line: 9"
    copied = f"[12:00:00][E][jomini_effect_impl.cpp:444]: {place}: PUPPETKING|1a2b3c4d|1|is=yes"
    game.debug_log.lines = [_cmd(ask), copied, _ok("done"), _line("a line of the game")]
    collector.attach_log()
    assert step.log == [_ok("done"), _line("a line of the game")]
    assert _replies(step) == [("found", "done")]


def test_long_excerpts_are_cut_and_cleaned(game, collector):
    step = _step(game, collector, "x")
    home = Path.home() / "x.txt"
    lines = [_line(f"{i} {home}") for i in range(MAX_LOG_LINES + 5)]
    game.debug_log.lines = [_cmd("x"), *lines, _ok(f"read {home}")]
    collector.attach_log()
    assert len(step.log) == MAX_LOG_LINES
    assert step.log_left_out == 6
    assert not any(str(Path.home()) in line for line in [*step.log, step.commands[0].reply])
    assert step.commands[0].reply.startswith("read ~")


def test_no_log_or_no_game_leaves_the_replies_unknown(game, collector):
    step = _step(game, collector, "x")
    collector.attach_log()
    StepCollector(game.output).attach_log()
    assert _replies(step) == [("unknown", None)]


# --- Silences of debug.log -------------------------------------------------------


def _silences(collector) -> list[tuple[int, int | None]]:
    collector.attach_log()
    return [(s.start.step, s.end.step if s.end else None) for s in collector.silences]


def _written(*commands: str) -> list[str]:
    return [line for command in commands for line in (_cmd(command), _ok("done"))]


def test_silence_from_the_first_step(game, collector):
    game.sent("launch probe")
    for name in "abc":
        _step(game, collector, name)
    game.debug_log.lines = [_line("loading"), *_written("launch probe")]
    collector.attach_log()
    assert collector.silences == [LogSilence(LogPlace("a", "t::a", 1))]


def test_silence_in_the_middle_of_a_step(game, collector):
    _step(game, collector, "a")
    _step(game, collector, "tick_day 360", "probe 1", "probe 2", kind="advance")
    _step(game, collector, "b")
    _step(game, collector, "c")
    game.debug_log.lines = [*_written("a", "tick_day 360", "probe 1"), _line("[E] war")]
    assert _silences(collector) == [(2, None)]


def test_silence_that_starts_before_a_reply(game, collector):
    for name in "abcde":
        _step(game, collector, name)
    game.debug_log.lines = [*_written("a"), _cmd("b")]
    assert _silences(collector) == [(2, None)]


def test_log_that_comes_back_is_marked_too(game, collector):
    for name in "abcdefg":
        _step(game, collector, name)
    game.debug_log.lines = _written("a", "d", "e", "g")
    assert _silences(collector) == [(2, 3), (6, 6)]


def test_no_silence(game, collector):
    _step(game, collector, "a")
    _step(game, collector, kind="response")  # sends nothing
    _step(game, collector, "b")
    game.debug_log.lines = _written("a", "b")
    assert _silences(collector) == []


@pytest.mark.parametrize("kept", [_written("a"), [*_written("a"), _cmd("b")]])
def test_lines_held_back_when_the_game_was_closed_are_not_a_silence(game, collector, kept):
    for name in "abc"[: 2 if len(kept) == 3 else 3]:
        _step(game, collector, name)
    game.debug_log.lines = kept
    assert _silences(collector) == []


def test_short_silence_at_the_end_needs_the_game_to_have_noticed(game, collector):
    for name in "ab":
        _step(game, collector, name)
    game.debug_log.lines = _written("a")
    game._silent_from = 2
    assert _silences(collector) == [(2, None)]
    game._silent_from = 0  # noticed before the line of "a" came: the log was back
    assert _silences(collector) == []


def test_command_written_in_another_way_is_not_a_silence(game, collector):
    for name in "abc":
        _step(game, collector, name)
    game.debug_log.lines = _written("a", "B?", "c")
    assert _silences(collector) == []


def test_silence_between_two_steps_is_left_out(game, collector):
    _step(game, collector, "a")
    game.sent("typed between two tests")
    _step(game, collector, "b")
    game.debug_log.lines = _written("a", "b")
    assert _silences(collector) == []
