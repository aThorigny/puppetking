"""Tests for the single game session: queue, cancellation, limits, closing."""

from __future__ import annotations

import os
import threading
import time

import pytest
from agent_fakes import (
    RUNNING,
    START,
    FakeBackend,
    another_program_plays,
    make_user_dir,
    player_files,
)

from puppetking import game_queue
from puppetking.agent import keeper
from puppetking.agent import session as session_mod
from puppetking.agent.policy import Policy, PolicyError
from puppetking.agent.session import AgentSession, SessionError


@pytest.fixture
def user_dir(tmp_path):
    return make_user_dir(tmp_path)


@pytest.fixture
def session(tmp_path, user_dir):
    before = player_files(user_dir)
    policy = Policy(output=tmp_path / "out", saves=("PK_*",), max_saves=2)
    session = AgentSession(policy, FakeBackend(user_dir))
    session.start()
    yield session
    session.backend.close_error = ""
    session.shutdown(10)
    if not getattr(session, "leave_files", False):
        assert player_files(user_dir) == before


def finish(op, seconds=20):
    assert op.finished.wait(seconds), op.detail
    if op.error is not None:
        raise op.error
    return op.result


def launch(session):
    return finish(session.launch(START, False, ()))


def test_launch_then_close_restores_the_player_files(session, user_dir):
    before = player_files(user_dir)
    result = launch(session)
    assert result["date"] == "1066.9.15" and session.folder.name == result["session"]
    assert player_files(user_dir) != before
    summary = finish(session.close("test"))
    assert player_files(user_dir) == before
    assert set(summary["files_restored"]) == {"autosave.ck3", "continue_game.json"}
    assert session.game is None and session.last_session == summary
    with pytest.raises(SessionError, match="no game is running"):
        session.close("again")


def test_launch_says_when_the_keeper_can_be_stopped_with_the_client(session, monkeypatch):
    monkeypatch.setattr(keeper.Keeper, "tied", True)
    assert "next start of the server" in launch(session)["warning"]


def test_no_keeper_is_left_after_a_normal_close(session):
    assert "warning" not in launch(session)
    folder, process = session.folder, session.keeper._process
    assert process.is_alive()
    finish(session.close("test"))
    assert not process.is_alive() and not list(folder.glob("agent_keeper*"))


def test_launch_during_a_restoration_asks_for_a_moment(session, monkeypatch):
    folder = session.policy.output / "session-1"
    found = keeper.Leftover(folder, "restoring", "the files are being restored")
    monkeypatch.setattr(keeper, "recover_all", lambda output, is_running: [found])
    with pytest.raises(SessionError, match="being restored; try again in a moment"):
        launch(session)


def test_one_operation_at_a_time(session):
    launch(session)
    with pytest.raises(SessionError, match="already running"):
        session.launch(START, False, ())
    session.backend.day_seconds = 1
    op = session.submit("advance_days", "advance 100 days", lambda: session.game.advance(100))
    with pytest.raises(SessionError, match="still running"):
        session.submit("other", "other", lambda: None)
    assert session.running() is op
    session.cancel()
    assert op.finished.wait(5) and op.state == "cancelled"
    assert session.game is not None  # the game goes on
    assert finish(session.submit("other", "other", lambda: 5)) == 5


@pytest.mark.parametrize("name", ["MyRealCampaign", "PK_Test/../MyRealCampaign", ""])
def test_a_save_that_is_not_allowed_is_not_launched(session, name):
    with pytest.raises(PolicyError, match="not allowed"):
        session.launch(name, False, ())
    assert session.running() is None and session.folder is None


def test_close_stops_a_running_operation(session):
    launch(session)
    inside = threading.Event()

    def held():
        with session.control.hold():  # an ordinary cancellation would wait
            inside.set()
            session.game.pause(60)

    op = session.submit("reload_save", "reload", held)
    assert inside.wait(5)
    session.cancel()
    assert not op.finished.wait(0.3)
    closing = session.close("test")
    assert session.close("twice") is closing
    finish(closing)
    assert op.state == "cancelled" and session.game is None


@pytest.mark.parametrize("how", ["cancel", "close"])
def test_stopping_a_launch_restores_the_files(session, user_dir, how):
    before = player_files(user_dir)
    session.backend.load_seconds = 60
    op = session.launch(START, False, ())
    while not (user_dir / RUNNING).exists():
        time.sleep(0.01)
    if how == "cancel":
        session.cancel()
    else:
        finish(session.close("test"))
    assert op.finished.wait(10) and op.state == "cancelled"
    assert player_files(user_dir) == before and session.game is None


def test_a_game_of_the_player_is_never_touched(session, user_dir):
    (user_dir / RUNNING).touch()
    object.__setattr__(session.policy, "wait_minutes", 0)
    with pytest.raises(SessionError, match="already running.*nothing was launched") as caught:
        launch(session)
    assert "It is never closed" in str(caught.value)
    assert session.backend.launches == [] and not list(session.policy.output.glob("session-*"))
    (user_dir / RUNNING).unlink()


@pytest.fixture
def waits(monkeypatch):
    """Let the launches wait for their turn, looking often."""
    monkeypatch.setattr(game_queue, "_sleep", lambda seconds: time.sleep(0.01))


def _until_it_waits(op):
    while op.in_the_way is None:
        assert not op.finished.wait(0.01), op.error


def test_a_launch_waits_for_its_turn_and_keeps_it(session, waits):
    other = another_program_plays()
    op = session.launch(START, False, ())
    _until_it_waits(op)
    assert "in use by another program" in op.in_the_way.message(names=False)
    assert session.backend.launches == [] and session.folder is None
    game_queue._remove(other)
    finish(op)
    assert op.in_the_way is None
    finish(session.close("test"))
    assert game_queue.read().entries == ()


@pytest.mark.parametrize("how", ["cancel", "close", "silent"])
def test_a_waiting_launch_can_stop(session, waits, how):
    another_program_plays()
    op = session.launch(START, False, ())
    _until_it_waits(op)
    if how == "cancel":
        session.cancel()
    elif how == "close":
        finish(session.close("test"))
    else:
        session._last_use -= session.policy.idle_minutes * 60 + 1
    assert op.finished.wait(5)
    assert op.state == ("failed" if how == "silent" else "cancelled")
    text = "no request for 15 minutes" if how == "silent" else "no longer waiting"
    assert text in str(op.error)
    assert session.backend.launches == [] and game_queue.read().waiting == ()


def test_a_failed_launch_gives_the_turn_back(session, monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError("no game")

    monkeypatch.setattr(session.backend, "launch", fail)
    with pytest.raises(RuntimeError, match="no game"):
        launch(session)
    assert game_queue.read().entries == ()


def test_a_failed_close_can_be_tried_again(session):
    launch(session)
    session.backend.close_error = "game did not exit"
    with pytest.raises(RuntimeError, match="did not exit"):
        finish(session.close("test"))
    assert session.game is not None and session.keeper is not None
    session.backend.close_error = ""
    finish(session.close("test"))


def _play(user_dir, name="MyRealCampaign"):
    """Do what the player's own game does to their files."""
    (user_dir / "save games" / f"{name}.ck3").write_text("played by hand", encoding="utf-8")
    (user_dir / "save games" / "autosave.ck3").write_text("played by hand", encoding="utf-8")


def _end_with(session, step):
    """End the session as the watch thread does when the game has exited."""
    step()
    session.tick()
    op = session.running() or session.last
    assert op.name == "close_game"
    with pytest.raises(SessionError, match="A person must do it"):
        finish(op)


def _nothing_comes_back(session, user_dir, folder):
    """Neither this server, nor its end, nor the next one may touch the player's files."""
    played = player_files(user_dir)
    for _ in range(3):
        session.tick()
        assert session.running() is None
    with pytest.raises(SessionError, match="A person must do it"):
        launch(session)
    session.shutdown(10)
    other = AgentSession(session.policy, FakeBackend(user_dir))
    other.start()
    found = finish(other.running() or other.last)
    other.shutdown(10)
    assert found[folder.name].startswith("left:")
    assert player_files(user_dir) == played
    assert (folder / keeper.BACKUP_NAME / "snapshot.json").is_file()


def test_the_saves_of_the_player_s_own_game_stay_when_they_quit_it(session, user_dir):
    launch(session)
    session.leave_files = True
    folder, process = session.folder, session.keeper._process

    def quit_and_play():
        session.game.exit()
        (user_dir / RUNNING).touch()

    _end_with(session, quit_and_play)
    assert session.game is None and session.folder is None and not process.is_alive()
    assert "own game was running" in session.last_session["anomalies"][0]
    assert str(user_dir) not in session.last_session["anomalies"][0]
    log = (folder / "pilot_log.txt").read_text(encoding="utf-8")
    assert f'python -m puppetking restore "{folder}" --user-dir "{user_dir}"' in log
    assert "left the files to the person" in log
    _play(user_dir, "NewCampaign")
    (user_dir / RUNNING).unlink()
    _nothing_comes_back(session, user_dir, folder)


def test_a_game_that_windows_is_slow_to_free_is_not_the_one_of_the_player(
    session, user_dir, monkeypatch
):
    before = player_files(user_dir)
    launch(session)
    session.game.exit()
    with monkeypatch.context() as patch:
        patch.setattr(session.backend, "is_running", lambda: True)
        session.tick()
        with pytest.raises(RuntimeError, match="another CK3 instance"):
            finish(session.running() or session.last)
        assert session.game is not None and session.keeper is not None
    session.tick()
    finish(session.running() or session.last)
    assert session.game is None and player_files(user_dir) == before


def test_files_changed_after_the_end_of_the_game_are_left_to_the_person(session, user_dir):
    launch(session)
    session.leave_files = True
    folder = session.folder
    session.game.exit()
    session._game_ended = time.time() - 600  # the player played, and quit, since then
    _end_with(session, lambda: _play(user_dir))
    assert "after the game ended" in session.last_session["anomalies"][0]
    _nothing_comes_back(session, user_dir, folder)


def test_a_close_is_tried_again_when_windows_cannot_tell(session, user_dir, monkeypatch):
    launch(session)
    session.game.exit()

    def unknown():
        raise RuntimeError("cannot tell whether Crusader Kings III is running")

    with monkeypatch.context() as patch:
        patch.setattr(session.backend, "is_running", unknown)
        session.tick()
        with pytest.raises(RuntimeError, match="cannot tell"):
            finish(session.running() or session.last)
        assert session.game is not None and session.keeper is not None
    session.tick()
    finish(session.running() or session.last)
    assert session.game is None


def test_launch_is_refused_until_an_old_session_is_repaired(session, user_dir):
    launch(session)
    folder = session.folder
    session.backend.close_error = "stuck"
    session.leave_files = True
    session.shutdown(10)  # the keeper takes over: it ends the game and restores
    deadline = time.monotonic() + 20
    while (folder / keeper.BACKUP_NAME).exists():
        assert time.monotonic() < deadline
        time.sleep(0.05)
    assert not (user_dir / RUNNING).exists()

    # Same story, but the keeper was killed too and the player has played since.
    other = AgentSession(session.policy, FakeBackend(user_dir))
    broken = other.policy.output / "session-20260101-000000"
    broken.mkdir()
    keeper.Guardian(user_dir, broken / keeper.BACKUP_NAME).protect()
    keeper.write_record(broken, user_dir, now=time.time() - 3600)
    (user_dir / "save games" / "autosave.ck3").write_text("played since", encoding="utf-8")
    other.start()
    assert "changed" in finish(other.current or other.last)[broken.name]
    with pytest.raises(SessionError, match="A person must do it"):
        launch(other)
    keeper.write_record(broken, user_dir)
    with pytest.raises(SessionError, match="try again in"):
        launch(other)
    other.shutdown(10)
    with pytest.raises(SessionError, match="stopping"):
        other.submit("x", "x", lambda: None)


@pytest.mark.parametrize("case", ["time limit", "exited by itself", "no request"])
def test_the_session_closes_by_itself(session, case):
    launch(session)
    session.tick()
    assert session.running() is None
    if case == "time limit":
        session.backend.day_seconds = 1
        session.submit("advance_days", "advance", lambda: session.game.advance(100))
        session._opened -= session.policy.max_session_minutes * 60 + 1
    elif case == "no request":
        session._last_use -= session.policy.idle_minutes * 60 + 1
    else:
        session.game.exit()
    session.tick()
    finish(session.running() or session.last)
    assert session.game is None and case in session.last_session["reason"]
    session.tick()


def test_new_saves_are_limited(session, monkeypatch):
    with pytest.raises(SessionError):
        session.check_new_save("a")
    launch(session)
    session.game.save("a")
    with pytest.raises(PolicyError, match="already has"):
        session.check_new_save("a")
    assert session.check_new_save("b") == "b"
    monkeypatch.setattr(session_mod, "MIN_FREE_BYTES", 10**30)
    with pytest.raises(SessionError, match="2 GB"):
        session.check_new_save("b")
    session.saves_written = 2
    with pytest.raises(PolicyError, match="its limit"):
        session.check_new_save("b")


def test_reports_go_through_the_cleaner(session, user_dir, monkeypatch):
    session.clean = lambda text: text.replace(str(user_dir), "<ck3 user directory>")
    launch(session)
    restore = session.game.guardian.restore

    def restore_with_a_path(folder):
        report = restore(folder)
        report.anomalies.append(f"could not move {user_dir / 'x.ck3'}")
        return report

    monkeypatch.setattr(session.game.guardian, "restore", restore_with_a_path)
    summary = finish(session.close("test"))
    assert summary["anomalies"] == [f"could not move <ck3 user directory>{os.sep}x.ck3"]
    assert str(user_dir) not in str(session.last_session)
