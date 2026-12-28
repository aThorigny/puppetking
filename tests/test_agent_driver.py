"""The agent session with the real ``Game`` class, on a simulated console and process."""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest
from agent_fakes import START, make_user_dir, player_files

pytest.importorskip("winreg", reason="Game needs Windows")

from puppetking import game as game_mod  # noqa: E402
from puppetking import game_queue  # noqa: E402
from puppetking import keys as keys_mod  # noqa: E402
from puppetking.agent import driver  # noqa: E402
from puppetking.agent import keeper as keeper_mod  # noqa: E402
from puppetking.agent.driver import GameBackend  # noqa: E402
from puppetking.agent.policy import Policy, PolicyError  # noqa: E402
from puppetking.agent.session import AgentSession, SessionError  # noqa: E402
from puppetking.system_tool import system_tool  # noqa: E402

REAL_SLEEP = time.sleep


class Console:
    """Behaves like the game's console for the few commands of these tests."""

    def __init__(self, user_dir):
        self.user_dir = user_dir
        self.log = user_dir / "logs" / "debug.log"
        self.history = user_dir / "console_history.txt"
        self.text_typed = ""
        self.commands: list[str] = []
        self.answers = True

    def key(self, scancode):
        if scancode != keys_mod.SC_ENTER:
            return
        command, self.text_typed = self.text_typed, ""
        self.commands.append(command)
        old = self.history.read_text(encoding="utf-8") if self.history.exists() else ""
        self.history.write_text(f"{old}{command}\n", encoding="utf-8")
        if self.answers:
            with self.log.open("a", encoding="utf-8") as log:
                log.write(f"[0]: Running console command: {command}\n")
                log.write("[0]: console_success: ok\n")

    def text(self, value):
        self.text_typed += value


class FakeKeeper:
    tied = False

    def __init__(self, folder, command=None):
        self.events: list[object] = []
        KEEPERS.append(self)

    def game_started(self, pid):
        self.events.append(pid)

    def done(self):
        self.events.append("done")

    def abandon(self):
        self.events.append("abandon")


KEEPERS: list[FakeKeeper] = []


@pytest.fixture
def machine(tmp_path, monkeypatch):
    KEEPERS.clear()
    user_dir = make_user_dir(tmp_path)
    (user_dir / "logs").mkdir()
    console = Console(user_dir)
    state = SimpleNamespace(
        user_dir=user_dir, console=console, exit=None, loads=True, args=None, started=False
    )

    def popen(args, **kwargs):
        state.args, state.started, state.exit = args, True, None
        text = "[0]: start\n" + ("[0]: Setting idler 'In Game'\n" if state.loads else "")
        console.log.write_text(text, encoding="utf-8")
        (user_dir / "save games" / "autosave.ck3").write_text("run", encoding="utf-8")

        def wait(timeout=None):
            return state.exit

        return SimpleNamespace(pid=77, returncode=0, poll=lambda: state.exit, wait=wait)

    def run(args, **kwargs):
        if args[0] == system_tool("taskkill"):
            state.exit, state.started = 0, False
        return SimpleNamespace(stdout="", returncode=0)

    monkeypatch.setattr(game_mod, "default_user_dir", lambda: user_dir)
    monkeypatch.setenv("CK3_EXE", str(tmp_path / "ck3.exe"))
    fake_subprocess = SimpleNamespace(
        Popen=popen, run=run, TimeoutExpired=game_mod.subprocess.TimeoutExpired
    )
    monkeypatch.setattr(game_mod, "subprocess", fake_subprocess)
    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)
    monkeypatch.setattr(driver, "is_game_running", lambda: False)
    monkeypatch.setattr(keys_mod, "process_window", lambda pid: 202)
    monkeypatch.setattr(keys_mod, "WindowMessages", lambda hwnd: console)
    monkeypatch.setattr(keeper_mod, "Keeper", FakeKeeper)
    monkeypatch.setattr(game_mod.time, "sleep", lambda s: REAL_SLEEP(min(s, 0.002)))
    return state


@pytest.fixture
def session(tmp_path, machine):
    before = player_files(machine.user_dir)
    policy = Policy(
        output=tmp_path / "out", saves=("PK_*",), game_options=("-debug_x",), mods=()
    )
    session = AgentSession(policy, GameBackend(policy))
    session.start()
    yield session
    session.shutdown(20)
    after = player_files(machine.user_dir)
    logs = ("logs", "console_history.txt")  # written by the game, not player files
    assert {k: v for k, v in after.items() if not k.startswith(logs)} == before


def finish(op):
    assert op.finished.wait(20), op.detail
    if op.error is not None:
        raise op.error
    return op.result


def test_a_session_with_the_real_game_class(session, machine, watchers):
    result = finish(session.launch(START, False, ()))
    assert result["date"] == "1066.9.15"
    assert f"-loadsave={START}" in machine.args and "-disable_ai" in machine.args
    assert machine.args[-1] == "-debug_x"
    game = session.game
    assert isinstance(game, driver.AgentGame) and game.mouse.policy == "keyboard_only"

    def command():
        game.run("effect add_gold = 1")
        return game.response("effect add_gold = 1")

    assert finish(session.submit("run_command", "command", command)) == "ok"
    finish(session.submit("advance_days", "advance", lambda: game.advance(3)))
    assert game.date == "1066.9.18"
    (line,) = game_queue.read().entries
    assert (line.state, line.what) == ("playing", f"an AI agent (save {START})")
    assert finish(session.close("test"))["anomalies"] == []
    assert game_queue.read().entries == ()
    assert KEEPERS[0].events == [77, "done"]
    assert watchers == []  # the keeper alone restores the files


def test_cancelling_a_long_advance_keeps_the_game(session, machine):
    finish(session.launch(START, True, ()))
    assert "-disable_ai" not in machine.args
    game = session.game
    machine.console.answers = False  # the date never comes
    op = session.submit("advance_days", "advance", lambda: game.advance(300))
    while "tick_day 300" not in machine.console.commands:
        REAL_SLEEP(0.01)
    session.cancel()
    assert op.finished.wait(5) and op.state == "cancelled"
    assert "stopped on request" in str(op.error)
    # The history holds exactly what the game received.
    assert [entry.command for entry in game.history] == machine.console.commands
    machine.console.answers = True
    finish(session.submit("run_command", "command", lambda: game.run("observe")))


@pytest.mark.parametrize("how", ["cancel", "close"])
def test_stopping_a_launch_closes_and_restores(session, machine, how):
    machine.loads = False
    op = session.launch(START, False, ())
    while not machine.started:
        REAL_SLEEP(0.01)
    if how == "cancel":
        session.cancel()
    else:
        finish(session.close("test"))
    assert op.finished.wait(10) and op.state == "cancelled"
    assert not machine.started and session.game is None
    assert KEEPERS[0].events == [77, "done"]


def test_a_reload_waits_for_an_ordinary_cancellation(session, machine, monkeypatch):
    finish(session.launch(START, False, ()))
    game = session.game
    steps = []

    def slow_reload(self, timeout, menu_timeout):
        steps.append("start")
        for _ in range(100):
            self._ensure_alive()
            REAL_SLEEP(0.005)
        steps.append("end")

    monkeypatch.setattr(game_mod.Game, "_reload", slow_reload)
    op = session.submit("reload_save", "reload", lambda: game._reload(1, 1))
    while not steps:
        REAL_SLEEP(0.005)
    session.cancel()
    assert op.finished.wait(5) and steps == ["start", "end"]


def test_a_running_game_is_refused(session, monkeypatch):
    monkeypatch.setattr(driver, "is_game_running", lambda: True)
    monkeypatch.setattr(game_mod, "is_game_running", lambda: True)
    object.__setattr__(session.policy, "wait_minutes", 0)
    with pytest.raises(SessionError, match="already running"):
        finish(session.launch(START, False, ()))
    assert GameBackend(session.policy).is_running()


def test_the_chosen_user_folder_is_used_everywhere(tmp_path, machine, monkeypatch):
    other = tmp_path / "usual"
    other.mkdir()
    policy = Policy(output=tmp_path / "out", saves=("PK_*",), user_dir=machine.user_dir)
    monkeypatch.setattr(game_mod, "default_user_dir", lambda: other)
    backend = GameBackend(policy)
    assert backend.user_dir() == machine.user_dir
    session = AgentSession(policy, backend)
    session.start()
    try:
        finish(session.launch(START, False, ()))
        assert f"-userdir={machine.user_dir.as_posix()}/" in machine.args
        assert session.game.guardian.user_dir == machine.user_dir
    finally:
        session.shutdown(20)


def test_a_folder_that_the_game_would_not_use_is_refused(tmp_path, machine, monkeypatch):
    monkeypatch.setenv("CK3_USER_DIR", str(tmp_path))
    with pytest.raises(PolicyError, match="--user-dir"):
        GameBackend(Policy(output=tmp_path / "out", saves=("PK_*",)))
