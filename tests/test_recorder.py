"""``python -m puppetking record`` with a fake game that writes the same files as CK3."""

from __future__ import annotations

import inspect
import io
import shutil
import signal
import sys
import types
from contextlib import contextmanager

import pytest
from scenario_fakes import fixture_save

import puppetking.recorder as recorder
from puppetking import dates
from puppetking.debug_log import DebugLog, LogTimeout
from puppetking.guardian import Guardian
from puppetking.scenario import load_scenario
from puppetking.user_folder import UserFolderError, choose_user_folder

START = "1066.9.15"
PROBES = ("effect debug_log_date = yes", "effect debug_log_date=yes")


class PilotError(RuntimeError):
    pass


class GameBusy(PilotError):
    pass


class FakeGame:
    """Writes console_history.txt and debug.log as measured in CK3 1.21.1.1."""

    def __init__(self, user_dir, output) -> None:
        self.output = output
        self.user_dir = user_dir
        self.guardian = Guardian(user_dir, output / "_guardian_backup")
        self.guardian.protect(user_dir / "save games" / "start.ck3")
        self.date = START
        self.now = START
        self.history: list = []
        self.exit_code: int | None = None
        self.process = types.SimpleNamespace(poll=lambda: self.exit_code)
        self.log_path = user_dir / "logs" / "debug.log"
        self.log_path.parent.mkdir(exist_ok=True)
        self.log_path.write_text("Setting idler 'In Game'\n", encoding="utf-8")
        self.debug_log = DebugLog(self.log_path)
        self.debug_log.read()
        self.held: list[str] = []
        self.silent = False
        self.console_open = False
        self.probes = 0
        self.console_scancode = self._console_scancode = 41
        self._keys = types.SimpleNamespace(key=self._key)
        self.closed = 0

    def _key(self, scancode: int) -> None:
        assert scancode == 41
        self.console_open = not self.console_open

    def type(self, command: str, reply: str = "console_success: ok") -> None:
        """What the game does when a command is typed, by a person or not."""
        path = self.user_dir / "console_history.txt"
        lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
        if not lines or lines[-1] != command:
            path.write_text("\n".join([*lines, command]) + "\n", encoding="utf-8")
        days = command.removeprefix("tick_day ")
        if days.isdecimal():
            self.now = dates.add_days(self.now, int(days))
        if command.startswith("save ") and "/" not in command:
            save = fixture_save().replace(b"1066.9.15", self.now.encode())
            (self.user_dir / "save games" / f"{command[5:]}.ck3").write_bytes(save)
        if self.silent:
            return
        self.log(*self.held, f"[1][D][c.cpp:1]: Running console command: {command}")
        self.held = [f"[1][D][c.cpp:1]: {reply}"]

    def log(self, *lines: str) -> None:
        with self.log_path.open("a", encoding="utf-8", newline="\n") as f:
            f.writelines(f"{line}\n" for line in lines)

    def _forget_console_line(self) -> None:
        self.forgotten = self.probes

    def _probe_date(self) -> str:
        assert self.forgotten == self.probes, "the person may have typed in the console"
        if self.console_open:
            raise PilotError("command not received by the game")
        probe = PROBES[self.probes % 2]
        self.probes += 1
        self.type(probe)
        self.history.append(types.SimpleNamespace(command=probe, probe=True))
        if self.silent:
            raise PilotError("no DATE line") from LogTimeout("x")
        return self.now

    def close(self):
        self.closed += 1
        report = self.guardian.restore(self.output)
        shutil.rmtree(self.guardian.backup_dir)
        return report


class Session:
    """Runs the recorder; ``play`` lists what the person does, one action per pause."""

    def __init__(self, tmp_path, monkeypatch) -> None:
        self.tmp_path = tmp_path
        self.user_dir = tmp_path / "user"
        (self.user_dir / "save games").mkdir(parents=True)
        (self.user_dir / "save games" / "start.ck3").write_bytes(fixture_save())
        (self.user_dir / "console_history.txt").write_text("observe\n", encoding="utf-8")
        self.target = tmp_path / "gold.ck3test.toml"
        self.game: FakeGame | None = None
        self.launches: list[dict] = []
        self.launch_error: Exception | None = None
        self.launch_probe = False
        self.turn_error: Exception | None = None
        self.turns: list[str] = []
        self.actions: list = []
        self.live: list[str] = []
        self.clock = 0.0
        module = types.ModuleType("puppetking.game")
        module.Game = self
        module.PilotError = PilotError
        module.GameBusy = GameBusy
        module.launch_user_dir = self.launch_user_dir
        module.save_date = self.read_date
        module.game_turn = self.game_turn
        monkeypatch.setitem(sys.modules, "puppetking.game", module)
        monkeypatch.setattr(recorder.time, "sleep", self.sleep)
        monkeypatch.setattr(recorder.time, "monotonic", lambda: self.clock)

    def launch_user_dir(self, wanted, options):
        usual = self.tmp_path / "user"
        try:
            return choose_user_folder(wanted, options, find=lambda: usual, default=lambda: usual)
        except UserFolderError as exc:
            raise PilotError(str(exc)) from None

    def game_turn(self, what, **kwargs):
        if self.turn_error is not None:
            raise self.turn_error
        return self._turn(what)

    @contextmanager
    def _turn(self, what):
        self.turns.append(what)
        yield
        self.turns.append("released")

    @staticmethod
    def read_date(path) -> str:
        return path.read_bytes().split(b"meta_date=")[1].split()[0].decode()

    def launch(self, save, **kwargs):
        self.launches.append({"save": save, **kwargs})
        if self.launch_error is not None:
            raise self.launch_error
        self.game = FakeGame(self.user_dir, kwargs["output"])
        if self.launch_probe:
            self.game.type(PROBES[0])
            self.game.history.append(types.SimpleNamespace(command=PROBES[0], probe=True))
        return self.game

    def sleep(self, seconds: float) -> None:
        self.clock += seconds
        if self.target.exists():
            self.live.append(self.target.read_text(encoding="utf-8"))
        if not self.actions:
            return
        action = self.actions.pop(0)
        if callable(action):
            action()
        elif action is not None:
            self.game.type(action)

    def record(self, *actions, stop=True, **kwargs) -> int:
        self.actions = list(actions)
        if stop:
            self.actions += [None, lambda: signal.raise_signal(signal.SIGINT)]
        self.out, self.err = io.StringIO(), io.StringIO()
        options = {"save": "start", "output": self.tmp_path / "results", **kwargs}
        before = signal.getsignal(signal.SIGINT)
        code = recorder.record(self.target, out=self.out, err=self.err, **options)
        assert signal.getsignal(signal.SIGINT) is before
        return code

    @property
    def text(self) -> str:
        return self.target.read_text(encoding="utf-8")

    @property
    def steps(self):
        return [(step.action, step.value) for step in load_scenario(self.target).steps]


@pytest.fixture
def session(tmp_path, monkeypatch) -> Session:
    return Session(tmp_path, monkeypatch)


def test_full_recording(session):
    typed = ["save before", "run my_event.txt", "tick_day 30", "tick_day 30", "save after"]
    code = session.record(*typed)
    assert code == 0, session.err.getvalue()
    assert session.steps == [
        ("save", "before"),
        ("run", "run my_event.txt"),
        ("advance", 30),
        ("advance", 30),
        ("save", "after"),
    ]
    assert "CHECK" not in session.text
    assert "debug_log_date" not in session.text
    assert load_scenario(session.target).name == "gold (recorded)"
    assert "5 step(s), 0 place(s) to check" in session.out.getvalue()
    assert session.launches[0]["background"] is False


def test_player_files_go_through_the_guardian(session):
    assert session.record("save mine") == 0
    saves = session.user_dir / "save games"
    assert [path.name for path in saves.iterdir()] == ["start.ck3"]
    assert (session.tmp_path / "results" / "gold_recording" / "mine.ck3").is_file()
    assert (session.user_dir / "console_history.txt").read_text(encoding="utf-8") == "observe\n"
    assert "Save made while recording" in session.out.getvalue()


def test_the_chosen_console_key_is_used_and_kept_in_a_script(session):
    session.target = session.tmp_path / "gold.py"
    assert session.record("observe", console_scancode=0x2B) == 0
    assert session.launches[0]["console_scancode"] == 0x2B
    assert "console_scancode=0x2b" in session.text


def test_the_chosen_user_folder_is_followed_and_kept_in_a_script(session):
    session.target = session.tmp_path / "gold.py"
    usual, session.user_dir = session.user_dir, session.user_dir.rename(session.tmp_path / "other")
    usual.mkdir()
    assert session.record("observe", user_dir=str(session.user_dir)) == 0
    assert session.launches[0]["user_dir"] == str(session.user_dir)
    assert f"user_dir={session.user_dir.as_posix()!r}" in session.text


@pytest.mark.parametrize("kwargs", [{"user_dir": "missing"}, {"options": ["-userdir=x/"]}])
def test_a_user_folder_that_cannot_be_used_launches_nothing(session, kwargs):
    assert session.record(**kwargs) == recorder.EXIT_REFUSED
    assert session.launches == []
    assert "The game was not launched" in session.err.getvalue()


def test_second_recording_keeps_the_saves_of_the_first(session):
    assert session.record("save mine") == 0
    assert session.record("save mine", overwrite=True) == 0
    assert session.launches[1]["output"].name == "gold_recording_2"
    assert (session.tmp_path / "results" / "gold_recording" / "mine.ck3").is_file()


def test_first_command_equal_to_the_last_of_the_history(session):
    assert session.record("observe", "observe") == 0
    assert session.steps == [("run", "observe"), ("run", "observe")]
    assert "CHECK" not in session.text


def test_the_probe_of_a_binary_save_is_not_recorded(session):
    session.launch_probe = True
    assert session.record("tick_day 3") == 0
    assert session.steps == [("advance", 3)]
    assert "CHECK" not in session.text


def test_a_probe_typed_by_the_person_is_kept(session):
    assert session.record("observe", PROBES[0]) == 0
    assert session.steps == [("run", "observe"), ("run", PROBES[0])]


def test_unpaused_time_is_flagged(session):
    def play():
        session.game.now = dates.add_days(session.game.now, 12)

    assert session.record("tick_day 3", play) == 0
    assert "12 days passed before the end of the recording without a command" in session.text
    assert load_scenario(session.target).name == "gold (recorded, 1 to check)"


def test_silent_debug_log_is_flagged(session):
    def silence():
        session.game.silent = True

    assert session.record("observe", silence, "tick_day 3") == 0
    assert session.steps == [("run", "observe"), ("advance", 3)]
    assert "debug.log went silent before the reply to the next command" in session.text
    assert "debug.log has no trace of the next command because it was silent" in session.text
    assert "end of the recording could not be checked" in session.text
    assert "WARNING: the end could not be checked" in session.out.getvalue()


def test_console_left_open(session):
    assert session.record("tick_day 3", lambda: session.game._key(41)) == 0
    assert "CHECK" not in session.text


def test_loaded_save_is_flagged(session):
    def load():
        session.game.log("Setting idler 'Load Save'", "Setting idler 'In Game'")

    assert session.record("tick_day 3", load, "observe") == 0
    assert "a save was loaded here" in session.text


def test_game_closed_by_the_person(session):
    def leave():
        session.game.log(*session.game.held)
        session.game.exit_code = 0

    assert session.record("tick_day 3", leave, stop=False) == 0
    assert session.steps == [("advance", 3)]
    assert "end of the recording could not be checked" in session.text
    assert session.game.probes == 0
    assert session.game.closed == 1


def test_nothing_is_typed_in_the_game_while_the_person_plays(session):
    seen = []
    actions = ["observe", None, None, lambda: seen.append(session.game.probes)]
    assert session.record(*actions) == 0
    assert seen == [0]


def test_file_exists_during_the_recording(session):
    assert session.record("observe", None, None, "tick_day 3", None, None) == 0
    assert any("this recording was not finished" in text for text in session.live)
    assert "not finished" not in session.text


def test_nothing_typed_writes_nothing(session):
    assert session.record() == 1
    assert not session.target.exists()
    assert "No command to replay" in session.err.getvalue()
    assert session.game.closed == 1


def test_locked_file_is_written_elsewhere(session, monkeypatch):
    replace = recorder.os.replace

    def locked(source, target):
        if target == session.target:
            raise PermissionError("in use")
        replace(source, target)

    monkeypatch.setattr(recorder.os, "replace", locked)
    assert session.record("observe", None, None) == 0
    assert (session.tmp_path / "results" / "gold_recording" / "gold.ck3test.toml").is_file()
    assert session.out.getvalue().count("cannot be written for now") == 1
    assert not list(session.tmp_path.glob("*.tmp"))


def test_ctrl_c_during_the_end_does_not_stop_the_restore(session):
    actions = ["observe", lambda: signal.raise_signal(signal.SIGINT)]
    actions += [lambda: signal.raise_signal(signal.SIGINT)] * 3
    assert session.record(*actions, stop=False) == 0
    assert session.game.closed == 1


def test_ctrl_c_while_loading_stops_the_launch_but_not_its_restore(session):
    restored = []

    def launch(save, **kwargs):
        try:
            signal.raise_signal(signal.SIGINT)  # the person stops while the game loads
        except KeyboardInterrupt:
            signal.raise_signal(signal.SIGINT)  # pressed again while Game.launch restores
            signal.raise_signal(signal.SIGINT)
            restored.append(save)
            raise
        raise AssertionError("Ctrl+C did not stop the launch")

    session.launch = launch
    before = signal.getsignal(signal.SIGINT)
    with pytest.raises(KeyboardInterrupt):
        recorder.record(session.target, save="start", out=io.StringIO(), err=io.StringIO())
    assert restored == ["start"]
    assert signal.getsignal(signal.SIGINT) is before
    assert not session.target.exists()


def test_unclean_close_and_anomaly(session, monkeypatch):
    def overwrite():
        (session.user_dir / "save games" / "other.ck3").write_bytes(b"changed")

    (session.user_dir / "save games" / "other.ck3").write_bytes(b"x")
    assert session.record("observe", overwrite) == 1
    assert "save modified without backup: other.ck3" in session.err.getvalue()

    def fail(_game):
        raise PilotError("game did not exit")

    monkeypatch.setattr(FakeGame, "close", fail)
    session.target.unlink()
    assert session.record("observe", output=session.tmp_path / "other") == 1
    assert "game did not exit" in session.err.getvalue()
    assert session.target.exists()


def test_python_script(session):
    session.target = session.tmp_path / "gold.py"
    assert session.record("tick_day 3") == 0
    assert "game.advance(3)" in session.text


def test_refused_before_the_launch(session, tmp_path):
    session.target.write_text("mine", encoding="utf-8")
    assert session.record() == 2
    assert "already exists" in session.err.getvalue()
    assert session.text == "mine"
    for name, message in [
        ("gold.toml", "must end with"),
        ("missing/gold.py", "folder not found"),
        ("folder.py", "this is a folder"),
    ]:
        (tmp_path / "folder.py").mkdir(exist_ok=True)
        session.target = tmp_path / name
        assert session.record() == 2
        assert message in session.err.getvalue()
    session.target = tmp_path / "new.py"
    assert session.record(save="strat") == 2
    assert 'did you mean "start.ck3"?' in session.err.getvalue()
    assert session.record(mods=("mod/none.mod",)) == 2
    assert session.launches == []


def test_launch_failure(session):
    session.launch_error = PilotError("CK3 is already running")
    assert session.record() == 1
    assert "The game did not start: CK3 is already running" in session.err.getvalue()


def test_a_game_still_in_use_has_its_own_exit_code(session):
    session.turn_error = GameBusy("not free after 60 min")
    assert session.record() == 3
    assert "not free after 60 min" in session.err.getvalue()
    session.turn_error = PilotError("CK3 is already running")
    assert session.record() == 2
    assert session.launches == []


def test_command_line(monkeypatch, capsys):
    main = pytest.importorskip("puppetking.__main__").main  # needs Windows
    calls = []

    def fake(*args, **kwargs):
        calls.append((args, kwargs))
        return 0

    monkeypatch.setattr(recorder, "record", fake)
    argv = ["record", "a.py", "--save", "s", "--mod", "mod/a.mod", "--mod", "mod/b.mod", "--ai"]
    assert main([*argv, "--option=-x", "--overwrite", "--user-dir", "u"]) == 0
    assert calls == [
        (
            ("a.py",),
            {
                "save": "s",
                "mods": ["mod/a.mod", "mod/b.mod"],
                "ai": True,
                "options": ["-x"],
                "output": "puppetking-results",
                "overwrite": True,
                "user_dir": "u",
                "console_scancode": 0x29,
                "wait": 3600.0,
            },
        )
    ]

    def interrupted(*_args, **_kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(recorder, "record", interrupted)
    assert main(argv) == 130
    assert "Interrupted" in capsys.readouterr().err


def test_folder_that_was_not_restored_is_kept(tmp_path):
    folder = tmp_path / "gold_recording"
    (folder / "_guardian_backup").mkdir(parents=True)
    (folder / "mine.ck3").touch()
    assert recorder._session_folder(folder) == tmp_path / "gold_recording_2"
    (folder / "_guardian_backup" / "snapshot.json").touch()
    assert recorder._session_folder(folder) == folder  # Game.launch refuses it


def test_real_game_has_what_the_recorder_uses():
    game = pytest.importorskip("puppetking.game")  # needs Windows
    source = inspect.getsource(game.Game.__init__)
    for name in ("_keys", "_console_scancode", "debug_log", "guardian", "history", "process"):
        assert f"self.{name}" in source
    assert inspect.signature(game.Game._probe_date).parameters["timeout"].default == 30
    assert "background" in inspect.signature(game.Game.launch).parameters


def test_debug_log_recreated_and_unusual_saves(session):
    def recreate():
        session.game.log_path.write_text("new\n", encoding="utf-8")
        session.game.held = []

    assert session.record("save a/b", "observe", None, recreate, None, "tick_day 3") == 0
    assert session.steps == [("save", "a_b"), ("run", "observe"), ("advance", 3)]


def test_waits_for_a_long_advance_to_end(session, monkeypatch):
    seen = iter(["1066.9.20", "1066.10.1", "1066.10.15"])
    monkeypatch.setattr(FakeGame, "_probe_date", lambda _game: next(seen))
    assert session.record("tick_day 30") == 0
    assert "CHECK" not in session.text
