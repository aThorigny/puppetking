"""``Game.is_true`` against a fake game: files, held-back logs, errors, clean-up."""

from __future__ import annotations

import os
import time
from decimal import Decimal

import pytest
from live_fakes import FakeScriptEngine

from puppetking import game as game_mod
from puppetking import live_query
from puppetking.debug_log import DebugLog
from puppetking.game import Game, PilotError
from puppetking.guardian import Guardian
from puppetking.live_query import LiveQueryError


class _Process:
    pid = 1234
    returncode = None

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        return 0


class _Console:
    """Console input that runs question files and writes the two game logs."""

    def __init__(self, user_dir, engine):
        self.user_dir = user_dir
        self.engine = engine
        self.typed: list[str] = []
        self.files_seen: list[bytes] = []
        self.hold_back = True  # the paused game keeps debug.log lines back [T]
        self.held: list[str] = []
        self.silent = False  # only errors reach debug.log then [T]
        self.edit_errors = lambda lines: lines
        self.late: list[tuple[float, list[str]]] = []  # lines error.log gets later
        self.delay = 0.0  # seconds before error.log gets anything
        self.on_run = lambda: None
        self._buffer = ""
        self._mtime = time.time_ns()

    def key(self, scancode):
        if scancode == game_mod.keys.SC_ENTER:
            command, self._buffer = self._buffer, ""
            self._enter(command)

    def text(self, text):
        self._buffer += text

    def tick(self):
        """Write to error.log the lines whose time has come."""
        for item in [item for item in self.late if item[0] <= time.monotonic()]:
            self.late.remove(item)
            self._append("error.log", item[1])

    def _append(self, name, lines):
        with (self.user_dir / "logs" / name).open("a", encoding="utf-8") as f:
            f.writelines(f"{line}\n" for line in lines)

    def _enter(self, command):
        self.typed.append(command)
        history = self.user_dir / "console_history.txt"
        with history.open("a", encoding="utf-8") as f:
            f.write(f"{command}\n")
        self._mtime += 1_000_000_000
        os.utime(history, ns=(self._mtime, self._mtime))
        lines = [f"[12:00:00][D][console.cpp:1]: Running console command: {command}"]
        if command.startswith("run "):
            self.on_run()
            name = command.removeprefix("run ")
            data = (self.user_dir / "run" / name).read_bytes()
            self.files_seen.append(data)
            debug, errors = self.engine.run(name, data)
            lines += debug
            self.late.append((time.monotonic() + self.delay, self.edit_errors(errors)))
            self.tick()
        lines.append("[12:00:00][D][console.cpp:2]: console_success: Executing effect")
        if self.silent:
            self._append("debug.log", [line for line in lines if "][E][" in line])
            return
        self.held += lines
        if not self.hold_back or not command.startswith("run "):
            self._append("debug.log", self.held)
            self.held = []


@pytest.fixture
def engine():
    return FakeScriptEngine()


@pytest.fixture
def game(tmp_path, monkeypatch, engine):
    now = [1000.0]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])
    user_dir = tmp_path / "ck3"
    (user_dir / "logs").mkdir(parents=True)
    for name in ("debug.log", "error.log"):
        (user_dir / "logs" / name).write_text("", encoding="utf-8")
    game = Game(
        _Process(),
        DebugLog(user_dir / "logs" / "debug.log"),
        Guardian(user_dir, tmp_path / "backups"),
        tmp_path / "out",
        "1066.9.15",
        error_log=DebugLog(user_dir / "logs" / "error.log"),
    )
    game._keys = _Console(user_dir, engine)

    def sleep(seconds):
        now[0] += max(seconds, 0.0)
        game._keys.tick()

    monkeypatch.setattr(time, "sleep", sleep)
    return game


def _run_files(game):
    return list((game.guardian.user_dir / "run").iterdir())


def test_is_true_returns_a_bool_and_removes_its_file(game, engine):
    engine.truth = {"gold >= 100": True, "is_at_war = yes": False}
    assert game.is_true("gold >= 100") is True
    assert game.is_true("is_at_war = yes") is False
    assert _run_files(game) == []
    assert all(data.startswith(b"\xef\xbb\xbf") for data in game._keys.files_seen)


@pytest.mark.parametrize("debug_log", ["working", "held back", "silent"])
def test_debug_log_changes_nothing(game, engine, debug_log):
    engine.truth = {"a = yes": True, "b = yes": False}
    engine.numbers = {"gold": Decimal("28.51557")}
    game._keys.hold_back = debug_log == "held back"
    game._keys.silent = debug_log == "silent"
    started = time.monotonic()
    assert game.is_true("a = yes") is True
    assert game.is_true("b = yes") is False
    assert game.value("gold") == 28.51557
    assert game.values({"x": "gold"}) == {"x": 28.51557}
    assert game.explain("a = yes b = yes").blocking == ["b = yes"]
    assert len(game._keys.typed) == 5  # no probe: one command each
    assert all(entry.probe for entry in game.history)
    assert game._silent_from is None
    assert time.monotonic() - started < 5 * 6.5
    assert game.errors() == []


def test_debug_log_is_not_even_read(game, engine, monkeypatch):
    engine.truth = {"a = yes": True}
    monkeypatch.setattr(game, "debug_log", None)
    assert game.is_true("a = yes")


def test_a_question_does_not_hide_a_known_silence(game, engine):
    engine.truth = {"a = yes": True}
    game._keys.silent = True
    game._note_silence()
    assert game.is_true("a = yes")
    assert game._debug_log_is_silent()


def test_scope_is_passed_on(game, engine):
    engine.truth = {"root|a = yes": True, "title:k_x.holder|a = yes": False}
    assert game.is_true("a = yes", scope="title:k_x.holder") is False


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda e: e.dropped.add("a = yes"), "Unknown trigger"),
        (lambda e: e.runtime_errors.update({"a = yes": "wrong scope"}), "wrong scope"),
        (lambda e: setattr(e, "has_player", False), "no played character"),
    ],
)
def test_doubtful_answers_raise(game, engine, change, message):
    engine.truth = {"a = yes": True}
    change(engine)
    with pytest.raises(LiveQueryError, match=message) as caught:
        game.is_true("a = yes")
    assert isinstance(caught.value, PilotError)
    assert "'a = yes'" in str(caught.value)
    assert _run_files(game) == []


def test_missing_scope_raises(game, engine):
    engine.missing_scopes = {"title:k_x.holder"}
    with pytest.raises(LiveQueryError, match="scope not found"):
        game.is_true("a = yes", scope="title:k_x.holder")


def test_invalid_condition_sends_nothing(game):
    with pytest.raises(ValueError):
        game.is_true("gold >= 100 } add_gold = 5 limit = { always = yes")
    assert game._keys.typed == []


def test_late_error_log_is_waited_for(game, engine):
    engine.truth = {"a = yes": False}
    game._keys.delay = 25
    assert game.is_true("a = yes", timeout=30) is False
    assert len(game._keys.typed) == 1


def test_answer_after_the_timeout_is_an_error_and_never_used_later(game, engine):
    engine.truth = {"a = yes": False}
    game._keys.delay = 40
    with pytest.raises(LiveQueryError, match="did not run.*event windows"):
        game.is_true("a = yes", timeout=30)
    assert _run_files(game) == []
    game._keys.delay = 0
    time.sleep(20)
    engine.truth = {"a = yes": True}
    assert game.is_true("a = yes") is True
    assert game.errors() == []


def test_lines_that_come_one_by_one(game, engine):
    engine.truth = {"a = yes": True, "b = yes": False}

    def one_by_one(lines):
        start = time.monotonic()
        game._keys.late += [(start + 0.7 * i, [line]) for i, line in enumerate(lines, start=1)]
        return []

    game._keys.edit_errors = one_by_one
    assert game.is_true("a = yes b = yes") is False


def test_error_log_emptied_between_two_questions(game, engine):
    engine.truth = {"a = yes": True}
    log = game.error_log.path
    game._keys._append("error.log", [f"[12:00:00][E][mod.cpp:1]: old {n}" for n in range(30)])
    assert len(game.errors()) == 30
    log.write_text("[12:00:01][E][mod.cpp:1]: new\n", encoding="utf-8")
    assert game.is_true("a = yes") is True
    assert game.errors() == ["[12:00:01][E][mod.cpp:1]: new"]


def test_one_end_line_is_enough(game, engine):
    engine.truth = {"a = yes": True}
    game._keys.edit_errors = lambda lines: lines[:-1]  # held back until the next line
    assert game.is_true("a = yes") is True


def test_file_that_did_not_run_raises_with_hints(game, engine):
    engine.truth = {"a = yes": False}
    game._keys.edit_errors = lambda lines: []
    with pytest.raises(LiveQueryError, match="did not run.*event windows"):
        game.is_true("a = yes", timeout=30)


def test_answer_without_its_last_line_raises(game, engine):
    engine.truth = {"a = yes": False}
    game._keys.edit_errors = lambda lines: lines[:-2]
    with pytest.raises(LiveQueryError, match="stopped before the end"):
        game.is_true("a = yes", timeout=30)


@pytest.mark.parametrize("number", range(1, 5))
def test_missing_or_repeated_line_raises(game, engine, number):
    engine.truth = {"a = yes": False}
    missing = number == 2  # "player=yes"
    game._keys.edit_errors = lambda lines: lines[: number - 1] + lines[number:]
    with pytest.raises(LiveQueryError, match="no played character" if missing else None):
        game.is_true("a = yes")
    game._keys.edit_errors = lambda lines: [*lines[:number], *lines[number - 1 :]]
    with pytest.raises(LiveQueryError, match="answered twice"):
        game.is_true("a = yes")
    assert game.errors() == []


@pytest.mark.parametrize("wait", [0.2, 0.7])
def test_mistake_written_just_after_the_answers_is_found(game, engine, wait):
    engine.truth = {"a = yes": False}

    def after(lines):
        name = game._keys.typed[-1].removeprefix("run ")
        late = [f'[12:00:00][E][x]: Error: "odd" in file: "run/{name}" near line: 9']
        game._keys.late.append((time.monotonic() + wait, late))
        return lines

    # the answers are first read 0.3 s after Enter
    game._keys.edit_errors = after
    with pytest.raises(LiveQueryError, match="odd"):
        game.is_true("a = yes")
    assert game.errors() == []


def test_answer_written_again_after_it_was_read_is_told_at_the_next_question(game, engine):
    engine.truth = {"a = yes": True}
    seen = []
    game._keys.edit_errors = lambda lines: seen.append(lines) or lines
    assert game.is_true("a = yes")
    game._keys._append("error.log", [seen[0][-1]])  # the second end line: normal
    assert game.is_true("a = yes")
    game._keys._append("error.log", [seen[0][2]])
    with pytest.raises(LiveQueryError, match="earlier question.*is=yes"):
        game.is_true("a = yes")


def test_errors_of_the_mod_stay_and_errors_of_questions_do_not(game, engine):
    engine.truth = {"a = yes": True}
    mod_error = "[12:00:00][E][x.cpp:1]: Error in common/my_mod.txt"
    game._keys.edit_errors = lambda lines: [mod_error, *lines, mod_error]
    assert game.is_true("a = yes")
    assert game.errors() == [mod_error, mod_error]
    engine.dropped = {"a = yes"}
    with pytest.raises(LiveQueryError):
        game.is_true("a = yes")
    assert game.errors() == [mod_error] * 4


def test_error_after_the_answer_is_told_at_the_next_question(game, engine):
    engine.truth = {"a = yes": True}
    assert game.is_true("a = yes")
    name = game._keys.typed[0].removeprefix("run ")
    game._keys._append("error.log", [f"[12:00:00][E][x]: late problem in run/{name} line: 9"])
    assert game.errors() == []
    with pytest.raises(LiveQueryError, match="earlier question.*late problem"):
        game.is_true("a = yes")
    assert game.is_true("a = yes")


def test_existing_files_are_never_touched(game, engine, monkeypatch):
    engine.truth = {"a = yes": True}
    run_dir = game.guardian.user_dir / "run"
    run_dir.mkdir()
    mine = run_dir / "puppetking_q_aaaaaaaa.txt"
    mine.write_text("mine", encoding="utf-8")
    tokens = iter(["aaaaaaaa", "bbbbbbbb"])
    monkeypatch.setattr(live_query.secrets, "token_hex", lambda n: next(tokens))
    assert game.is_true("a = yes")
    assert game._keys.typed[0] == "run puppetking_q_bbbbbbbb.txt"
    game._live.close()
    assert [path.name for path in run_dir.iterdir()] == [mine.name]
    assert mine.read_text(encoding="utf-8") == "mine"


def test_interrupted_question_leaves_no_file(game):
    def interrupt():
        raise KeyboardInterrupt

    game._keys.on_run = interrupt
    with pytest.raises(KeyboardInterrupt):
        game.is_true("a = yes")
    assert _run_files(game) == []


def test_file_locked_by_the_game_is_removed_on_close(game, engine, monkeypatch):
    engine.truth = {"a = yes": True}
    monkeypatch.setattr(game_mod.subprocess, "run", lambda *a, **k: None)
    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)
    with monkeypatch.context() as patch:

        def locked(self, missing_ok=False):
            raise PermissionError("in use")

        patch.setattr(live_query.Path, "unlink", locked)
        assert game.is_true("a = yes")
        assert len(_run_files(game)) == 1
    game.close()
    assert not (game.guardian.user_dir / "run").exists()


def test_unwritable_run_folder_is_a_clear_error(game):
    (game.guardian.user_dir / "run").write_text("a file", encoding="utf-8")
    with pytest.raises(LiveQueryError, match="could not write"):
        game.is_true("a = yes")
    assert game._keys.typed == []


def test_game_built_without_error_log_is_refused(game):
    game.error_log = None
    with pytest.raises(LiveQueryError, match="Game.launch"):
        game.is_true("a = yes")
    assert game.errors() == []


def test_question_is_one_timing_record_and_is_logged(game, engine):
    engine.truth = {"a = yes": True}
    game.is_true("a = yes")
    assert [(r.kind, r.label) for r in game.timings] == [("run", "is_true a = yes")]
    log = (game.output / "pilot_log.txt").read_text(encoding="utf-8")
    assert "1: a = yes" in log
    assert "-> True" in log


def test_is_true_inside_wait_until(game, engine):
    engine.truth = {"a = yes": False}
    calls = []

    def condition():
        calls.append(1)
        engine.truth["a = yes"] = len(calls) == 3
        return game.is_true("a = yes")

    game._probe_date = lambda timeout=30: "1066.9.16"
    assert game.wait_until(condition, max_days=5) == 2


# --- Numbers ------------------------------------------------------------------


def test_value(game, engine):
    engine.numbers = {"gold": Decimal("28.51557")}
    assert game.value("gold") == 28.51557
    assert game.timings[-1].label == "value gold"


def test_values_are_read_with_one_file(game, engine):
    engine.numbers = {"gold": Decimal(159), "county_control": Decimal(-3)}
    wanted = {"gold": "gold", "control": ("title:c_x", "county_control")}
    assert game.values(wanted) == {"gold": 159.0, "control": -3.0}
    assert len(game._keys.files_seen) == 1


def test_values_name_every_number_that_failed(game, engine):
    engine.numbers = {"gold": Decimal(159)}
    engine.missing_scopes = {"title:c_nowhere"}
    wanted = {"gold": "gold", "a": "var:none", "b": ("title:c_nowhere", "gold")}
    with pytest.raises(LiveQueryError) as caught:
        game.values(wanted)
    message = str(caught.value)
    assert "a (var:none): the game found no value" in message
    assert "b (gold [title:c_nowhere]): scope not found" in message
    assert "gold (gold)" not in message


def test_values_checks_its_arguments_first(game):
    assert game.values({}) == {}
    with pytest.raises(TypeError, match="'x'"):
        game.values({"x": ("a", "b", "c")})
    assert game._keys.typed == []


# --- explain ------------------------------------------------------------------


def test_explain_asks_everything_in_one_file(game, engine):
    engine.truth = {"a = yes": True, "b = yes": False}
    result = game.explain("a = yes b = yes")
    assert result.blocking == ["b = yes"]
    assert len(game._keys.files_seen) == 1
    assert game.timings[-1].label == "explain a = yes b = yes"


def test_explain_reports_a_game_that_does_not_answer(game, engine):
    engine.truth = {"a = yes": True, "b = yes": False}
    game._keys.edit_errors = lambda lines: []
    with pytest.raises(LiveQueryError):
        game.explain("a = yes b = yes", timeout=30)
