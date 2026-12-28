"""Offline unit tests for bounded mouse loans."""

from __future__ import annotations

import threading
import time
from typing import ClassVar

import pytest
from experiment_game import FakeGame, read_gold

from puppetking import mouse as mouse_mod
from puppetking.experiment import compare
from puppetking.game import PilotError
from puppetking.mouse import Mouse, MouseRefused


class _FakeHooks:
    """In-memory replacement for Windows low-level mouse/keyboard hooks."""

    instances: ClassVar[list[_FakeHooks]] = []
    initial_last_activity: ClassVar[float] = 0.0

    def __init__(self):
        self.active = False
        self.blocked = 0
        self.aborted = False
        self.ok = True
        self.closed = False
        self.last_activity = self.initial_last_activity
        _FakeHooks.instances.append(self)

    def close(self) -> None:
        self.active = False
        self.closed = True


def _wire_fake_mouse(
    monkeypatch,
    start: tuple[int, int] = (500, 300),
    client_origin: tuple[int, int] = (10, 40),
    size: tuple[int, int] = (1920, 1080),
):
    state = {
        "cursor": start,
        "messages": [],
        "beeps": 0,
    }

    def fake_pos() -> tuple[int, int]:
        return state["cursor"]

    def fake_set(x: int, y: int) -> None:
        state["cursor"] = (x, y)

    def fake_client_to_screen(hwnd: int, x: int, y: int) -> tuple[int, int]:
        return client_origin[0] + x, client_origin[1] + y

    def fake_client_size(hwnd: int) -> tuple[int, int]:
        return size

    def fake_post(hwnd: int, msg: int, wparam: int, lparam: int) -> bool:
        state["messages"].append((hwnd, msg, wparam, lparam))
        return True

    def fake_beep() -> None:
        state["beeps"] += 1

    monkeypatch.setattr(mouse_mod, "cursor_position", fake_pos)
    monkeypatch.setattr(mouse_mod, "set_cursor_position", fake_set)
    monkeypatch.setattr(mouse_mod, "client_to_screen", fake_client_to_screen)
    monkeypatch.setattr(mouse_mod, "client_size", fake_client_size)
    monkeypatch.setattr(mouse_mod, "post_message", fake_post)
    monkeypatch.setattr(mouse_mod, "beep", fake_beep)
    return state


def test_mouse_keyboard_only(monkeypatch):
    _FakeHooks.instances.clear()
    _wire_fake_mouse(monkeypatch)
    monkeypatch.setattr(Mouse, "hooks_cls", _FakeHooks)
    notes: list[str] = []
    m = Mouse(hwnd=123, policy="keyboard_only", log=notes.append)
    with pytest.raises(PilotError), m.borrow("click portrait"):
        pass
    assert any("refused" in note for note in notes)
    assert _FakeHooks.instances == []


def test_mouse_autonomous_restores_cursor_on_error(monkeypatch):
    _FakeHooks.instances.clear()
    state = _wire_fake_mouse(monkeypatch, start=(500, 300), client_origin=(10, 40))
    monkeypatch.setattr(Mouse, "hooks_cls", _FakeHooks)
    notes: list[str] = []
    m = Mouse(hwnd=123, policy="autonomous", log=notes.append)

    with pytest.raises(RuntimeError, match="error in block"), m.borrow(
        "hover gold", max_duration=2.0
    ) as loan:
        loan.move(100, 200)
        assert state["cursor"] == (110, 240)
        raise RuntimeError("error in block")

    assert state["cursor"] == (500, 300)
    assert len(_FakeHooks.instances) == 1
    assert _FakeHooks.instances[0].active is False
    assert any("loan:" in note for note in notes)


def test_mouse_safety_timer_cuts_lock(monkeypatch):
    _FakeHooks.instances.clear()
    state = _wire_fake_mouse(monkeypatch, start=(400, 250))
    monkeypatch.setattr(Mouse, "hooks_cls", _FakeHooks)
    notes: list[str] = []
    m = Mouse(hwnd=123, policy="autonomous", log=notes.append)

    with m.borrow("timer test", max_duration=0.2) as loan:
        time.sleep(0.5)
        assert _FakeHooks.instances[0].active is False
        with pytest.raises(PilotError):
            loan.click(10, 20)

    assert m.loan_changes == 2  # one start, one end
    assert state["cursor"] == (400, 250)
    assert any("cut after max_duration" in note for note in notes)


def test_mouse_shared_activity_and_pause(monkeypatch):
    _FakeHooks.instances.clear()
    _wire_fake_mouse(monkeypatch)
    monkeypatch.setattr(Mouse, "hooks_cls", _FakeHooks)

    # Case 1: recent physical mouse activity blocks the loan.
    _FakeHooks.initial_last_activity = time.monotonic()
    active_notes: list[str] = []
    m_active = Mouse(
        hwnd=123,
        policy="shared",
        log=active_notes.append,
        idle=2.0,
        max_wait=0.3,
        warning=0.1,
    )
    with pytest.raises(PilotError), m_active.borrow("click portrait"):
        pass

    # Case 2: mouse idle, then Pause pressed during the warning window.
    _FakeHooks.instances.clear()
    _FakeHooks.initial_last_activity = 0.0
    pause_notes: list[str] = []
    m_pause = Mouse(
        hwnd=123,
        policy="shared",
        log=pause_notes.append,
        idle=0.1,
        max_wait=1.0,
        warning=0.5,
    )

    def _press_pause_on_beep() -> None:
        hooks = _FakeHooks.instances[-1]
        t = threading.Timer(0.05, setattr, args=(hooks, "aborted", True))
        t.daemon = True
        t.start()

    monkeypatch.setattr(mouse_mod, "beep", _press_pause_on_beep)
    with pytest.raises(PilotError, match="refused by user"), m_pause.borrow("click portrait"):
        pass
    assert any("refused by user" in note for note in pause_notes)


def test_mouse_borrow_parks_pointer_when_origin_inside_client(monkeypatch):
    _FakeHooks.instances.clear()
    state = _wire_fake_mouse(
        monkeypatch, start=(500, 300), client_origin=(100, 50), size=(800, 600)
    )
    monkeypatch.setattr(Mouse, "hooks_cls", _FakeHooks)
    notes: list[str] = []
    m = Mouse(hwnd=123, policy="autonomous", log=notes.append)

    with m.borrow("reload: click Load", max_duration=2.0, park=(400, -16)) as loan:
        loan.move(200, 100)

    assert state["cursor"] == (500, 34)
    assert any("loan: pointer parked at (500, 34)" in note for note in notes)


def test_mouse_borrow_ignores_park_when_origin_outside_client(monkeypatch):
    _FakeHooks.instances.clear()
    state = _wire_fake_mouse(
        monkeypatch, start=(20, 20), client_origin=(100, 50), size=(800, 600)
    )
    monkeypatch.setattr(Mouse, "hooks_cls", _FakeHooks)
    notes: list[str] = []
    m = Mouse(hwnd=123, policy="autonomous", log=notes.append)

    with m.borrow("reload: click Load", max_duration=2.0, park=(400, -16)) as loan:
        loan.move(200, 100)

    assert state["cursor"] == (20, 20)
    assert not any("parked" in note for note in notes)


def test_mouse_borrow_can_park_wherever_the_pointer_was(monkeypatch):
    _FakeHooks.instances.clear()
    state = _wire_fake_mouse(
        monkeypatch, start=(20, 20), client_origin=(100, 50), size=(800, 600)
    )
    monkeypatch.setattr(Mouse, "hooks_cls", _FakeHooks)
    m = Mouse(hwnd=123, policy="autonomous")

    with m.borrow("click", max_duration=2.0, park=(600, 580), always_park=True) as loan:
        loan.move(200, 100)

    assert state["cursor"] == (700, 630)
    assert not [msg for msg in state["messages"] if msg[1] == mouse_mod.WM_MOUSELEAVE]
    # The game is told, or it keeps the tooltip of the last place.
    last = state["messages"][-1]
    assert last == (123, mouse_mod.WM_MOUSEMOVE, 0, mouse_mod.lparam(600, 580))


def test_mouse_borrow_parks_in_a_game_on_a_screen_with_negative_coordinates(monkeypatch):
    _FakeHooks.instances.clear()
    state = _wire_fake_mouse(
        monkeypatch, start=(500, 300), client_origin=(-1920, -200), size=(1920, 1080)
    )
    monkeypatch.setattr(Mouse, "hooks_cls", _FakeHooks)
    m = Mouse(hwnd=123, policy="autonomous")

    with m.borrow("click", max_duration=2.0, park=(1610, 1056), always_park=True) as loan:
        loan.move(200, 100)

    assert state["cursor"] == (-310, 856)
    last = state["messages"][-1]
    assert last == (123, mouse_mod.WM_MOUSEMOVE, 0, mouse_mod.lparam(1610, 1056))


@pytest.mark.parametrize("tries", [0, 1, 5])
def test_return_cursor_on_another_screen(monkeypatch, tries):
    asked = []

    def set_position(x, y):
        asked.append((x, y))

    monkeypatch.setattr(mouse_mod, "set_cursor_position", set_position)
    monkeypatch.setattr(
        mouse_mod, "cursor_position", lambda: asked[-1] if len(asked) > tries else (0, 0)
    )
    place = (-1500, -40)
    assert mouse_mod.return_cursor(place) == (place if tries < 2 else (0, 0))
    assert asked == [place] * min(tries + 1, 2)


def test_used_since_loan(monkeypatch):
    _FakeHooks.instances.clear()
    _wire_fake_mouse(monkeypatch, start=(20, 20), client_origin=(100, 50), size=(800, 600))
    monkeypatch.setattr(Mouse, "hooks_cls", _FakeHooks)
    m = Mouse(hwnd=123, policy="autonomous")
    assert not m.used_since_loan()
    with m.borrow("click", max_duration=2.0):
        m._hooks.last_activity = mouse_mod.time.monotonic()  # blocked: it moved nothing
    assert not m.used_since_loan()
    m._hooks.last_activity = mouse_mod.time.monotonic() + 1
    assert m.used_since_loan()


def test_mouse_borrow_without_park_restores_origin_inside_client(monkeypatch):
    _FakeHooks.instances.clear()
    state = _wire_fake_mouse(
        monkeypatch, start=(500, 300), client_origin=(100, 50), size=(800, 600)
    )
    monkeypatch.setattr(Mouse, "hooks_cls", _FakeHooks)
    notes: list[str] = []
    m = Mouse(hwnd=123, policy="autonomous", log=notes.append)

    with m.borrow("click button", max_duration=2.0) as loan:
        loan.move(200, 100)

    assert state["cursor"] == (500, 300)
    assert not any("parked" in note for note in notes)


def test_mouse_borrow_posts_mouseleave_when_parked_outside_client(monkeypatch):
    _FakeHooks.instances.clear()
    state = _wire_fake_mouse(
        monkeypatch, start=(500, 300), client_origin=(100, 50), size=(800, 600)
    )
    monkeypatch.setattr(Mouse, "hooks_cls", _FakeHooks)
    notes: list[str] = []
    m = Mouse(hwnd=123, policy="autonomous", log=notes.append)

    with m.borrow("reload: click Load", max_duration=2.0, park=(400, -16)) as loan:
        loan.move(200, 100)

    leave_msgs = [msg for msg in state["messages"] if msg[1] == mouse_mod.WM_MOUSELEAVE]
    assert leave_msgs == [(123, mouse_mod.WM_MOUSELEAVE, 0, 0)]
    assert any(
        "loan: pointer left the client area, WM_MOUSELEAVE posted" in note for note in notes
    )


def test_mouse_borrow_skips_mouseleave_when_clamped_inside_client(monkeypatch):
    _FakeHooks.instances.clear()
    state = _wire_fake_mouse(
        monkeypatch, start=(500, 300), client_origin=(0, 0), size=(800, 600)
    )

    def clamped_set(x: int, y: int) -> None:
        state["cursor"] = (x, max(0, y))

    monkeypatch.setattr(mouse_mod, "set_cursor_position", clamped_set)
    monkeypatch.setattr(Mouse, "hooks_cls", _FakeHooks)
    notes: list[str] = []
    m = Mouse(hwnd=123, policy="autonomous", log=notes.append)

    with m.borrow("reload: click Load", max_duration=2.0, park=(500, -16)) as loan:
        loan.move(200, 100)

    assert state["cursor"] == (500, 0)
    assert not any(msg[1] == mouse_mod.WM_MOUSELEAVE for msg in state["messages"])
    assert any("loan: pointer parked at (500, 0)" in note for note in notes)
    assert not any("WM_MOUSELEAVE" in note for note in notes)


def test_mouse_borrow_skips_mouseleave_when_origin_outside_client(monkeypatch):
    _FakeHooks.instances.clear()
    state = _wire_fake_mouse(
        monkeypatch, start=(20, 20), client_origin=(100, 50), size=(800, 600)
    )
    monkeypatch.setattr(Mouse, "hooks_cls", _FakeHooks)
    notes: list[str] = []
    m = Mouse(hwnd=123, policy="autonomous", log=notes.append)

    with m.borrow("reload: click Load", max_duration=2.0, park=(400, -16)) as loan:
        loan.move(200, 100)

    assert not any(msg[1] == mouse_mod.WM_MOUSELEAVE for msg in state["messages"])
    assert not any("WM_MOUSELEAVE" in note for note in notes)


def test_mouse_borrow_skips_mouseleave_without_park(monkeypatch):
    _FakeHooks.instances.clear()
    state = _wire_fake_mouse(
        monkeypatch, start=(500, 300), client_origin=(100, 50), size=(800, 600)
    )
    monkeypatch.setattr(Mouse, "hooks_cls", _FakeHooks)
    notes: list[str] = []
    m = Mouse(hwnd=123, policy="autonomous", log=notes.append)

    with m.borrow("click button", max_duration=2.0) as loan:
        loan.move(200, 100)

    assert not any(msg[1] == mouse_mod.WM_MOUSELEAVE for msg in state["messages"])
    assert not any("WM_MOUSELEAVE" in note for note in notes)


def test_mouse_borrow_logs_and_continues_when_mouseleave_fails(monkeypatch):
    _FakeHooks.instances.clear()
    state = _wire_fake_mouse(
        monkeypatch, start=(500, 300), client_origin=(100, 50), size=(800, 600)
    )
    original_post = mouse_mod.post_message

    def failing_mouseleave(hwnd: int, msg: int, wparam: int, lp: int) -> bool:
        if msg == mouse_mod.WM_MOUSELEAVE:
            raise OSError("post failed")
        return original_post(hwnd, msg, wparam, lp)

    monkeypatch.setattr(mouse_mod, "post_message", failing_mouseleave)
    monkeypatch.setattr(Mouse, "hooks_cls", _FakeHooks)
    notes: list[str] = []
    m = Mouse(hwnd=123, policy="autonomous", log=notes.append)

    with m.borrow("reload: click Load", max_duration=2.0, park=(400, -16)) as loan:
        loan.move(200, 100)

    assert state["cursor"] == (500, 34)
    assert _FakeHooks.instances[0].active is False
    assert any("loan: pointer parked at (500, 34)" in note for note in notes)
    assert any("loan: WM_MOUSELEAVE failed: post failed" in note for note in notes)
    assert any("loan: reload: click Load;" in note for note in notes)


def test_mouse_borrow_logs_when_mouseleave_is_refused(monkeypatch):
    _FakeHooks.instances.clear()
    state = _wire_fake_mouse(
        monkeypatch, start=(500, 300), client_origin=(100, 50), size=(800, 600)
    )
    original_post = mouse_mod.post_message

    def refusing_mouseleave(hwnd: int, msg: int, wparam: int, lp: int) -> bool:
        if msg == mouse_mod.WM_MOUSELEAVE:
            return False
        return original_post(hwnd, msg, wparam, lp)

    monkeypatch.setattr(mouse_mod, "post_message", refusing_mouseleave)
    monkeypatch.setattr(Mouse, "hooks_cls", _FakeHooks)
    notes: list[str] = []
    m = Mouse(hwnd=123, policy="autonomous", log=notes.append)

    with m.borrow("reload: click Load", max_duration=2.0, park=(400, -16)) as loan:
        loan.move(200, 100)

    assert state["cursor"] == (500, 34)
    assert any("loan: WM_MOUSELEAVE failed: PostMessageW refused it" in note for note in notes)
    assert not any("WM_MOUSELEAVE posted" in note for note in notes)


def test_loan_scroll_down_and_up_uses_screen_coords_and_wheel_delta(monkeypatch):
    _FakeHooks.instances.clear()
    state = _wire_fake_mouse(monkeypatch, start=(500, 300), client_origin=(10, 40))
    monkeypatch.setattr(Mouse, "hooks_cls", _FakeHooks)
    monkeypatch.setattr(mouse_mod.time, "sleep", lambda _: None)
    m = Mouse(hwnd=123, policy="autonomous", log=lambda _: None)

    expected_screen_lp = mouse_mod.lparam(110, 240)
    expected_down_wp = ((-mouse_mod.WHEEL_DELTA) & 0xFFFF) << 16
    expected_up_wp = (mouse_mod.WHEEL_DELTA & 0xFFFF) << 16

    with m.borrow("scroll down", max_duration=2.0) as loan:
        loan.scroll(100, 200, 3)

    wheel_down = [msg for msg in state["messages"] if msg[1] == mouse_mod.WM_MOUSEWHEEL]
    assert len(wheel_down) == 3
    assert all(
        msg == (123, mouse_mod.WM_MOUSEWHEEL, expected_down_wp, expected_screen_lp)
        for msg in wheel_down
    )
    assert expected_down_wp == 0xFF880000
    assert expected_screen_lp != mouse_mod.lparam(100, 200)

    state["messages"].clear()
    with m.borrow("scroll up", max_duration=2.0) as loan:
        loan.scroll(100, 200, -1)

    wheel_up = [msg for msg in state["messages"] if msg[1] == mouse_mod.WM_MOUSEWHEEL]
    assert wheel_up == [(123, mouse_mod.WM_MOUSEWHEEL, expected_up_wp, expected_screen_lp)]
    assert expected_up_wp == 0x00780000


def test_loan_scroll_zero_posts_nothing(monkeypatch):
    _FakeHooks.instances.clear()
    state = _wire_fake_mouse(monkeypatch, start=(500, 300), client_origin=(10, 40))
    monkeypatch.setattr(Mouse, "hooks_cls", _FakeHooks)
    monkeypatch.setattr(mouse_mod.time, "sleep", lambda _: None)
    m = Mouse(hwnd=123, policy="autonomous", log=lambda _: None)

    with m.borrow("scroll noop", max_duration=2.0) as loan:
        loan.scroll(100, 200, 0)

    assert state["messages"] == []


def test_loan_scroll_raises_when_loan_expires_between_notches(monkeypatch):
    _FakeHooks.instances.clear()
    state = _wire_fake_mouse(monkeypatch, start=(500, 300), client_origin=(10, 40))
    monkeypatch.setattr(Mouse, "hooks_cls", _FakeHooks)

    def _expire_between_notches(seconds: float) -> None:
        if seconds == 0.05:
            _FakeHooks.instances[0].active = False

    monkeypatch.setattr(mouse_mod.time, "sleep", _expire_between_notches)
    m = Mouse(hwnd=123, policy="autonomous", log=lambda _: None)

    with m.borrow("scroll cut", max_duration=2.0) as loan, pytest.raises(PilotError):
        loan.scroll(100, 200, 3)

    wheel_msgs = [msg for msg in state["messages"] if msg[1] == mouse_mod.WM_MOUSEWHEEL]
    assert len(wheel_msgs) == 1


# --- why a loan was refused --------------------------------------------------
@pytest.fixture
def lend(monkeypatch):
    """Build a mouse on a fake clock; ``events`` maps a time to what the person does then."""
    _FakeHooks.instances.clear()
    monkeypatch.setattr(_FakeHooks, "initial_last_activity", 0.0)
    monkeypatch.setattr(Mouse, "hooks_cls", _FakeHooks)
    state = _wire_fake_mouse(monkeypatch)
    now = [1000.0]

    def build(events=None, policy="shared", moving_until=0.0):
        pending = sorted((events or {}).items())

        def sleep(seconds: float) -> None:
            now[0] += seconds
            hooks = _FakeHooks.instances[-1]
            if now[0] < 1000 + moving_until:
                hooks.last_activity = now[0]
            while pending and now[0] >= 1000 + pending[0][0]:
                pending.pop(0)[1](hooks)

        monkeypatch.setattr(mouse_mod.time, "monotonic", lambda: now[0])
        monkeypatch.setattr(mouse_mod.time, "sleep", sleep)
        if moving_until:
            monkeypatch.setattr(_FakeHooks, "initial_last_activity", 1000.0)
        notes: list[str] = []
        lent = Mouse(hwnd=123, policy=policy, log=notes.append)
        lent.notes, lent.state, lent.now = notes, state, now
        return lent

    return build


def _press_pause(hooks) -> None:  # what the keyboard hook does
    hooks.aborted = True
    hooks.active = False


def _clicks(lent) -> int:
    return sum(msg[1] == mouse_mod.WM_LBUTTONDOWN for msg in lent.state["messages"])


def test_a_mouse_in_use_says_so(lend):
    lent = lend(moving_until=100)
    with pytest.raises(MouseRefused, match="still in use after 30 s") as exc_info:
        with lent.borrow("click"):
            pytest.fail("the mouse must not be lent")
    assert exc_info.value.refusal == "in use"
    assert isinstance(exc_info.value, PilotError)
    assert lent.now[0] == pytest.approx(1030, abs=0.1)
    assert (lent.loan_changes, lent.state["beeps"]) == (0, 0)


def test_a_mouse_released_in_time_is_lent(lend):
    lent = lend(moving_until=10)
    with lent.borrow("click") as loan:
        loan.click(5, 5)
    assert _clicks(lent) == 1


def test_keyboard_only_has_its_own_refusal(lend):
    with pytest.raises(MouseRefused) as exc_info, lend(policy="keyboard_only").borrow("click"):
        pass
    assert exc_info.value.refusal == "keyboard_only"


@pytest.mark.parametrize(
    ("at", "moving_until"),
    [(1.0, 10), (0.5, 0), (2.98, 0)],
    ids=["while waiting for the mouse", "during the notice", "at the end of the notice"],
)
def test_pause_before_the_loan_refuses_it(lend, at, moving_until):
    lent = lend({at: _press_pause}, moving_until=moving_until)
    with pytest.raises(MouseRefused, match="refused by user") as exc_info:
        with lent.borrow("click"):
            pytest.fail("the mouse must not be lent")
    assert exc_info.value.refusal == "pause"
    assert lent.now[0] < 1000 + at + 0.1, "at once"


def test_pause_just_before_the_loan_starts_is_not_lost(lend, monkeypatch):
    lent = lend(policy="autonomous")

    def position():
        _press_pause(_FakeHooks.instances[-1])
        return (500, 300)

    monkeypatch.setattr(mouse_mod, "cursor_position", position)
    with pytest.raises(MouseRefused), lent.borrow("click"):
        pytest.fail("the mouse must not be lent")
    assert _FakeHooks.instances[-1].active is False


@pytest.mark.parametrize("policy", ["shared", "autonomous"])
def test_pause_during_a_loan_ends_it(lend, policy):
    lent = lend(policy=policy)
    with pytest.raises(MouseRefused, match="Pause") as exc_info:
        with lent.borrow("click") as loan:
            loan.click(5, 5)
            _press_pause(_FakeHooks.instances[-1])
            loan.click(6, 6)
    assert exc_info.value.refusal == "pause"
    assert _clicks(lent) == 1
    assert lent.state["cursor"] == (500, 300)


def test_pause_after_the_last_click_is_not_lost(lend):
    lent = lend()
    with pytest.raises(MouseRefused, match="cut by Pause key: click") as exc_info:
        with lent.borrow("click") as loan:
            loan.click(5, 5)
            _press_pause(_FakeHooks.instances[-1])
    assert exc_info.value.refusal == "pause"
    assert _clicks(lent) == 1
    assert lent.state["cursor"] == (500, 300)
    assert lent.loan_changes == 2
    assert _FakeHooks.instances[-1].active is False


def test_a_mouse_freed_by_pause_during_a_move_is_a_pause(lend, monkeypatch):
    lent = lend(policy="autonomous")
    with pytest.raises(MouseRefused) as exc_info:
        with lent.borrow("click") as loan:

            def moved_by_the_person(x, y):
                _press_pause(_FakeHooks.instances[-1])
                lent.state["cursor"] = (1, 1)

            monkeypatch.setattr(mouse_mod, "set_cursor_position", moved_by_the_person)
            loan.move(5, 5)
    assert exc_info.value.refusal == "pause"
    assert "not at expected position" in str(exc_info.value)


def test_pause_does_not_hide_another_error(lend):
    with pytest.raises(ZeroDivisionError), lend().borrow("click"):
        _press_pause(_FakeHooks.instances[-1])
        _ = 1 / 0


def test_a_loan_that_lasted_too_long_is_not_a_refusal(lend):
    with pytest.raises(PilotError, match="max_duration") as exc_info:
        mouse_mod.Loan(123, _FakeHooks(), _set_event()).move(5, 5)
    assert not isinstance(exc_info.value, MouseRefused)


def _set_event() -> threading.Event:
    event = threading.Event()
    event.set()
    return event


def test_an_old_pause_does_not_refuse_the_next_loan(lend):
    lent = lend()
    with pytest.raises(MouseRefused), lent.borrow("first"):
        _press_pause(_FakeHooks.instances[-1])
    with lent.borrow("second") as loan:
        loan.click(5, 5)
    assert _clicks(lent) == 1


# --- waiting without borrowing -----------------------------------------------
def test_wait_until_free_waits_for_the_whole_rest(lend):
    lent = lend(moving_until=60)
    assert lent.wait_until_free(300, 10) is True
    assert lent.now[0] == pytest.approx(1070, abs=0.2)
    assert _FakeHooks.instances[-1].active is False
    assert (lent.state["messages"], lent.state["beeps"], lent.loan_changes) == ([], 0, 0)


def test_wait_until_free_gives_up_after_the_limit(lend):
    lent = lend(moving_until=1000)
    assert lent.wait_until_free(300, 10) is False
    assert lent.now[0] == pytest.approx(1300, abs=0.1)


def test_wait_until_free_can_be_stopped(lend):
    lent = lend(moving_until=1000)
    assert lent.wait_until_free(300, 10, stop=lambda: lent.now[0] > 1020) is False
    assert lent.now[0] == pytest.approx(1020, abs=0.1)


def test_wait_until_free_stops_at_once_on_pause(lend):
    lent = lend({5: _press_pause}, moving_until=1000)
    with pytest.raises(MouseRefused) as exc_info:
        lent.wait_until_free(300, 10)
    assert exc_info.value.refusal == "pause"
    assert lent.now[0] == pytest.approx(1005, abs=0.1)


def test_pause_between_the_refusal_and_the_wait_is_not_lost(lend):
    lent = lend(moving_until=1000)
    with pytest.raises(MouseRefused), lent.borrow("click"):
        pass
    _press_pause(_FakeHooks.instances[-1])
    with pytest.raises(MouseRefused) as exc_info:
        lent.wait_until_free(300, 10)
    assert exc_info.value.refusal == "pause"


# --- an experiment with the real mouse class ---------------------------------
@pytest.mark.parametrize(
    ("events", "moving_until", "runs", "stopped"),
    [
        ({}, 100, 2, None),
        ({}, 5000, 0, "not free long enough within 30 min"),
        ({60: _press_pause}, 5000, 0, "Pause was pressed"),
    ],
    ids=["in use then free", "in use for too long", "Pause while waiting"],
)
def test_an_experiment_waits_for_the_mouse(lend, tmp_path, events, moving_until, runs, stopped):
    lent = lend(events, moving_until=moving_until)
    game = FakeGame(tmp_path)
    game.mouse, reload = lent, game.reload

    def reload_with_the_mouse():
        with lent.borrow("reload") as loan:
            loan.click(5, 5)
        reload()

    game.reload = reload_with_the_mouse
    result = compare(game, {"a": None, "b": None}, read_gold, days=1, repeat=1)
    assert (len(result.runs), result.failed) == (runs, ())
    assert _clicks(lent) == runs
    assert (stopped in result.stopped) if stopped else result.stopped is None
