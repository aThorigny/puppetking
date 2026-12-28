"""``try-events`` with a fake game that opens scripted windows: CK3 is never started."""

from __future__ import annotations

import io
import json
import types
from contextlib import contextmanager
from pathlib import Path

import pytest
from scenario_fakes import fixture_save

from puppetking import __main__ as cli
from puppetking import event_windows, try_events
from puppetking import game as game_mod
from puppetking.mouse import MouseRefused

Image = pytest.importorskip("PIL.Image", reason="needs the screen extra")

SIZE = (1366, 768)
MOD = "mod/pk_sample.mod"
REST = (1146, 751)
FROM = (-500, 300)  # on another screen
STAYS, AGAIN = "stays", "again"
OPTION = (400, 550, 185, 20)  # centered where the game puts the last option


def window(*texts: str, then: object = None) -> dict:
    """A window with its lines of text and two options. ``then`` is what a click on them does."""
    lines = [(text, (420, 180 + 30 * at, 300, 20)) for at, text in enumerate(texts)]
    lines += [(f"{texts[0]}: yes", (400, 510, 185, 20)), (f"{texts[0]}: no", OPTION)]
    return {"lines": lines, "then": then}


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class FakeMouse:
    def __init__(self, game: FakeGame) -> None:
        self.game = game
        self.refusals: list[str] = []
        self.free = True
        self.used = False  # the player moved the mouse since the last loan
        self.paused = False  # Pause pressed since the last loan
        self.waited = 0

    @contextmanager
    def borrow(self, reason, max_duration=10, park=None, always_park=False):
        if self.refusals:
            raise MouseRefused("the mouse is not free", self.refusals.pop(0))
        assert park == REST and always_park  # also when the pointer was on another screen
        self.game.shown = self.game.after_rest or self.game.shown
        self.game.after_rest = None
        yield types.SimpleNamespace(click=self.game.click)
        self.game.bench.pointer = park

    def used_since_loan(self) -> bool:
        return self.used

    def wait_until_free(self, limit, rest, stop=None) -> bool:
        if self.paused:
            raise MouseRefused("Pause pressed", "pause")
        if not limit:
            return True
        self.waited += 1
        return self.free


class FakeGame:
    def __init__(self, bench: Bench) -> None:
        self.bench = bench
        self.shown: list[dict | None] = [None]  # what the next captures show, the last one stays
        self.after_rest: list[dict | None] | None = None  # shown once the pointer is moved
        self.after_reload: dict | None = None
        self.lines: list[str] = list(bench.loading)
        self.debug_log = types.SimpleNamespace(lines=[], read=lambda: [])
        self.mouse = FakeMouse(self)
        self.exit_code: int | None = None
        self.process = types.SimpleNamespace(poll=lambda: self.exit_code)
        self.date, self.game_version, self.hwnd = "1066.9.15", "1.21.2", 1
        self.recorded: list[tuple[Path, str]] = []
        self.closed = False
        self.log: list[str] = []
        self._log = self.log.append
        self._error_probe = types.SimpleNamespace(flush=lambda timeout: None)
        self.screen = types.SimpleNamespace(capture=self.capture, positions=self.positions)

    def capture(self):
        if len(self.shown) > 1:
            self.shown.pop(0)
        image, now = Image.new("RGB", SIZE, "black"), self.shown[0]
        for box in now.get("covers", ()) if now else ():
            image.paste("white", box)
        return image

    def positions(self, zone, image):
        return list(self.shown[0]["lines"]) if self.shown[0] else []

    def click(self, x: int, y: int) -> None:
        self.bench.clicks.append((x, y))
        now = self.shown[-1]
        if now is None or now["then"] == STAYS:
            return
        if now["then"] == AGAIN:
            self.shown = [now, None, now]
        else:
            self.shown = [now, now["then"]]

    def run(self, command: str) -> None:
        identifier = command.removeprefix("event ")
        self.bench.fired.append(identifier)
        action = self.bench.actions.get(identifier, {})
        action = action.pop(0) if isinstance(action, list) else action
        if "raises" in action:
            raise action["raises"]
        if "crash" in action:
            self.exit_code = 1
            raise game_mod.PilotError("the game closed")
        if not self.bench.silent:
            reply = action.get("reply", f"console_success: Fired Event: {identifier}")
            self.debug_log.lines += [
                f"[10:00:00][D][console.cpp:1]: Running console command: {command}",
                f"[10:00:00][D][console.cpp:2]: {reply}",
            ]
        self.lines += action.get("errors", [])
        self.shown = [None, action.get("window")]

    def errors(self) -> list[str]:
        return list(self.lines)

    def reload(self) -> None:
        self.bench.reloads += 1
        assert self._pointer_rest == REST
        self.shown = [self.after_reload]

    def _record_output(self, path: Path, kind: str) -> None:
        assert path.is_file()
        self.recorded.append((path, kind))

    def close(self):
        self.closed = True
        self.exit_code = 0
        return types.SimpleNamespace(anomalies=self.bench.anomalies)


class Bench:
    def __init__(self, tmp_path: Path) -> None:
        self.user_dir = tmp_path / "Jane Doe" / "Crusader Kings III"
        self.mod = self.user_dir / "mod" / "pk_sample"
        self.output = tmp_path / "results"
        (self.mod / "events").mkdir(parents=True)
        (self.user_dir / "mod" / "pk_sample.mod").write_text(
            'name="pk_sample"\npath="mod/pk_sample"\n', encoding="utf-8"
        )
        (self.user_dir / "save games").mkdir()
        (self.user_dir / "save games" / "demo.ck3").write_bytes(fixture_save())
        self.actions: dict[str, dict | list] = {}
        self.loading: list[str] = []
        self.anomalies: list[str] = []
        self.fired: list[str] = []
        self.clicks: list[tuple[int, int]] = []
        self.games: list[FakeGame] = []
        self.launches: list[dict] = []
        self.launch_errors: list[BaseException | None] = []
        self.reloads = 0
        self.silent = False
        self.prepare = lambda game: None
        self.pointer = FROM
        self.hooks = types.SimpleNamespace(last_activity=0.0, close=lambda: None)

    def events(self, text: str) -> None:
        (self.mod / "events" / "a.txt").write_text(text, encoding="utf-8")

    def launch(self, save: str, **kwargs) -> FakeGame:
        self.launches.append({"save": save, **kwargs})
        error = self.launch_errors.pop(0) if self.launch_errors else None
        if error is not None:
            raise error
        self.games.append(FakeGame(self))
        self.prepare(self.games[-1])
        return self.games[-1]

    def run(self, **kwargs) -> tuple[int, dict, str]:
        """Return the exit code, the last JSON file written, and the text shown."""
        out, err = io.StringIO(), io.StringIO()
        code = try_events.try_events(
            MOD, "demo", output=self.output, user_dir=self.user_dir, out=out, err=err, **kwargs
        )
        files = sorted(self.output.glob("events-*.json"))
        data = json.loads(files[-1].read_text(encoding="utf-8")) if files else {}
        return code, data, out.getvalue() + err.getvalue()

    def one(self, action: dict | list, text: str = "town.1 = { }") -> dict:
        self.events(text)
        self.actions["town.1"] = action
        code, data, _ = self.run()
        assert code == 0
        return data["events"][0]


@pytest.fixture
def bench(tmp_path, monkeypatch) -> Bench:
    bench, clock = Bench(tmp_path), Clock()
    bench.monkeypatch = monkeypatch
    monkeypatch.setattr(game_mod.Game, "launch", bench.launch)
    monkeypatch.setattr(game_mod, "find_exe", lambda: tmp_path / "ck3.exe")
    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)
    monkeypatch.setattr(game_mod, "detect_ocr_language", lambda folder: "en")
    monkeypatch.setattr(try_events, "missing_screen_modules", list)
    monkeypatch.setattr(try_events, "time", clock)
    monkeypatch.setattr(event_windows, "time", clock)
    monkeypatch.setattr("puppetking.mouse.client_size", lambda hwnd: SIZE)
    monkeypatch.setattr("puppetking.mouse.cursor_position", lambda: bench.pointer)
    monkeypatch.setattr("puppetking.mouse.client_to_screen", lambda hwnd, x, y: (x, y))
    monkeypatch.setattr("puppetking.mouse.MouseHooks", lambda: bench.hooks)
    monkeypatch.setattr(
        "puppetking.mouse.set_cursor_position", lambda x, y: setattr(bench, "pointer", (x, y))
    )
    return bench


def test_a_window_is_captured_and_closed(bench):
    event = bench.one({"window": window("The Old Mill", "It is quiet.")})
    assert event["state"] == "fired" and not event["to_check"]
    assert event["reply"] == "Fired Event: town.1"
    assert event["windows"] == [
        {
            "image": "captures/001_0001_town_1_1.jpg",
            "closed": True,
            "from_click": False,
            "problem": None,
        }
    ]
    assert event["notes"] == [] and event["errors"] == []
    image = bench.output / event["windows"][0]["image"]
    assert bench.games[0].recorded == [(image, "capture")]
    assert bench.clicks == [(492, 560)]
    assert bench.games[0].closed


def on_map(*texts: str, at: tuple[int, int] = (790, 470)) -> dict:
    """Text that is not an event window, as a name on the map."""
    lines = [(text, (at[0], at[1] + 30 * row, 230, 60)) for row, text in enumerate(texts)]
    return {"lines": lines, "then": STAYS}


@pytest.mark.parametrize("at", [(790, 470), (568, 470), (382, 500), (300, 200)])
def test_a_name_on_the_map_is_not_a_window(bench, at):
    bench.events("town.1 = { }\ntown.2 = { }")
    # The map scrolls: the name comes to the middle once the window is closed.
    bench.actions["town.1"] = {"window": window("The Old Mill", then=on_map("ISLAND", at=at))}
    code, data, _ = bench.run()
    first, second = data["events"]
    assert code == 0 and [one["closed"] for one in first["windows"]] == [True]
    assert second["state"] == "fired" and len(bench.clicks) == 1


@pytest.mark.parametrize(
    "first_line", [(380, 199, 200, 20), (326, 236, 300, 20), (609, 265, 150, 20)]
)
def test_a_window_whose_option_is_not_read_is_closed_all_the_same(bench, first_line):
    lines = [("The Old Mill", first_line)]  # its option is "...", for example
    event = bench.one({"window": {"lines": lines, "then": None}})
    assert [one["closed"] for one in event["windows"]] == [True]
    assert event["other_screens"] == [] and bench.clicks == [(497, 557)]


@pytest.mark.parametrize("misses", [1, 9])
def test_a_line_missed_once_does_not_lose_the_window(bench, misses):
    whole = {"lines": [("Low", (700, 200, 90, 20)), ("Leave", OPTION)], "then": None}
    partial = {**whole, "lines": whole["lines"][:1]}
    bench.events("town.1 = { }")

    def prepare(game):
        run = game.run

        def fire(command):
            run(command)
            game.shown = [None, whole, *[partial] * misses, whole]

        game.run = fire

    bench.prepare = prepare
    _, data, _ = bench.run()
    (event,) = data["events"]
    assert [one["closed"] for one in event["windows"]] == [True]
    assert event["other_screens"] == []


def test_a_window_misread_after_a_click_is_not_taken_for_closed(bench):
    whole = {"lines": [("Low", (700, 200, 90, 20)), ("Leave", OPTION)], "then": STAYS}
    partial = {**whole, "lines": whole["lines"][:1]}
    bench.events("town.1 = { }")
    bench.actions["town.1"] = {"window": whole}

    def prepare(game):
        def click(x, y):
            bench.clicks.append((x, y))
            game.shown = [whole, partial, whole]

        game.click = click

    bench.prepare = prepare
    _, data, _ = bench.run()
    (window_1,) = data["events"][0]["windows"]
    assert not window_1["closed"] and "still there after" in window_1["problem"]


@pytest.mark.parametrize(
    ("before", "at_launch", "at_closing", "used_at", "expected"),
    [
        (FROM, None, None, None, FROM),  # another screen, on the left of the main one
        ((700, -400), None, None, None, (700, -400)),  # a screen above it
        (FROM, (683, 384), None, None, FROM),  # put in the game by the launch
        (FROM, (2000, 50), None, None, (2000, 50)),  # moved by the player during the launch
        (FROM, None, (683, 384), None, FROM),  # moved by the closing, not by the player
        (FROM, None, (5, 5), "closing", (5, 5)),
        (FROM, None, None, "run", REST),
    ],
)
def test_the_pointer_goes_back(bench, before, at_launch, at_closing, used_at, expected):
    bench.events("town.1 = { }")
    bench.pointer = before

    def prepare(game):
        bench.pointer = at_launch or bench.pointer
        game.mouse.used = used_at == "run"
        close = game.close

        def closing():
            bench.pointer = at_closing or bench.pointer
            if used_at == "closing":
                bench.hooks.last_activity = float("inf")
            return close()

        game.close = closing

    bench.prepare = prepare
    bench.run()
    assert bench.pointer == expected and bench.games[0].closed


def test_the_game_is_closed_when_the_pointer_cannot_be_given_back(bench, monkeypatch):
    def fail(place):
        raise KeyboardInterrupt

    monkeypatch.setattr("puppetking.mouse.return_cursor", fail)
    assert bench.one({})["state"] == "fired" and bench.games[0].closed


@pytest.mark.parametrize("error", [OSError("refused"), KeyboardInterrupt()])
def test_the_results_are_shown_when_the_pointer_cannot_be_checked(bench, monkeypatch, error):
    def fail():
        raise error

    def prepare(game):
        close = game.close

        def closing():
            monkeypatch.setattr("puppetking.mouse.cursor_position", fail)
            return close()

        game.close = closing

    bench.prepare = prepare
    assert bench.one({})["state"] == "fired" and bench.games[0].closed


def test_the_game_is_closed_and_the_pointer_given_back_without_a_log(bench):
    def full(text):
        if "given back" in text:
            raise OSError("no space left on device")

    bench.events("town.1 = { }")
    bench.pointer = (-1500, -40)
    bench.prepare = lambda game: setattr(game, "_log", full)
    bench.run()
    assert bench.games[0].closed and bench.pointer == (-1500, -40)


@pytest.mark.parametrize("error", [RuntimeError("broken"), KeyboardInterrupt()])
def test_the_pointer_goes_back_to_a_screen_on_the_left_after_a_stop(bench, error):
    def prepare(game):
        def flush(timeout):
            if bench.fired:
                raise error

        game._error_probe.flush = flush

    bench.events("town.1 = { }")
    bench.pointer = (-1500, -40)
    bench.prepare = prepare
    try:
        bench.run()
    except type(error):
        pass
    assert bench.fired and bench.pointer == (-1500, -40)
    assert all(game.closed for game in bench.games)


WHOLE = (150, 170, 1210, 600)  # what a window covers


def test_a_tooltip_left_by_a_click_does_not_reload_the_save(bench):
    bench.events("\n".join(f"town.{number} = {{ }}" for number in range(1, 5)))
    tooltip = on_map("ID: 974 bay", "X: 839", at=(520, 560)) | {"covers": [(500, 550, 740, 607)]}
    for number in (1, 2, 3):
        then = tooltip if number < 3 else None
        bench.actions[f"town.{number}"] = {"window": window(f"Mill {number}", then=then)}
    code, data, _ = bench.run()
    assert code == 0 and bench.reloads == 0 and len(bench.fired) == 4
    assert all(event["state"] == "fired" for event in data["events"])
    assert [len(event["windows"]) for event in data["events"]] == [1, 1, 1, 0]
    assert [len(event["other_screens"]) for event in data["events"]] == [1, 0, 0, 0]


@pytest.mark.parametrize("texts", [("Strange", "layout"), ()])
def test_a_large_window_that_is_not_recognised_reloads_the_save(bench, texts):
    bench.events("town.1 = { }\ntown.2 = { }")
    strange = on_map(*texts) | {"covers": [WHOLE]}
    bench.actions["town.1"] = {"window": window("The Old Mill", then=strange)}
    _, data, _ = bench.run()
    first, second = data["events"]
    assert bench.reloads == 1 and second["state"] == "fired" and second["other_screens"] == []
    (other,) = first["other_screens"]
    assert (bench.output / other["image"]).is_file()
    assert ("does not look like" if texts else "no text was read") in other["why"]


def test_a_large_window_that_opens_late_is_not_taken_for_the_map(bench):
    bench.events("town.1 = { }\ntown.2 = { }")
    late = on_map("Strange", "layout") | {"covers": [WHOLE]}

    def prepare(game):
        def flush(timeout):
            if bench.fired == ["town.1"] and not bench.reloads:
                game.shown = [late]

        game._error_probe.flush = flush

    bench.prepare = prepare
    _, data, _ = bench.run()
    assert bench.reloads == 1 and bench.fired == ["town.1", "town.2"]
    assert data["events"][1]["state"] == "fired"


def test_a_question_of_the_game_is_never_answered(bench):
    """Seen once after a launch: the save is loaded again, and nothing is clicked."""
    question = {
        "lines": [
            ("Account login", (621, 325, 120, 18)),
            ("Do you want to use Steam account to login", (560, 366, 240, 16)),
            ("automatically?", (640, 384, 80, 16)),
            ("No", (560, 427, 20, 14)),
            ("Yes", (788, 427, 24, 14)),
        ],
        "then": STAYS,
        "covers": [(490, 310, 875, 458)],
    }
    bench.events("town.1 = { }")
    bench.prepare = lambda game: setattr(game, "shown", [question])
    code, data, _ = bench.run()
    (event,) = data["events"]
    assert code == 0 and event["state"] == "fired" and event["windows"] == []
    assert bench.clicks == [] and bench.reloads == 1
    assert "Account login" in event["other_screens"][0]["why"]
    # Opened after an event, it could be taken for its window: no click would reach a button.
    seen = event_windows.EventWindow(Image.new("RGB", SIZE), tuple(question["lines"]))
    for x, y in event_windows.option_places(seen):
        assert not (421 <= y <= 446 and (507 <= x <= 630 or 735 <= x <= 857))


def test_a_name_that_moves_is_not_the_window_of_a_hidden_event(bench):
    event = bench.one({"window": on_map("ISLAND")}, "town.1 = { hidden = yes }")
    assert event["windows"] == [] and bench.clicks == [] and event["state"] == "fired"
    (other,) = event["other_screens"]
    assert "does not look like an event window: ISLAND" in other["why"]
    assert (bench.output / other["image"]).is_file()


def test_names_that_the_save_shows_do_not_stop_the_events(bench):
    bench.events("town.1 = { }\ntown.2 = { }")
    names = [("MUNSTER", (420, 200, 90, 30))]
    window_1 = window("The Old Mill", "It is quiet.")
    window_1["lines"] += names
    window_1["then"] = {"lines": names, "then": STAYS}
    bench.actions["town.1"] = {"window": window_1}
    bench.prepare = lambda game: setattr(game, "shown", [{"lines": names, "then": STAYS}])
    code, data, text = bench.run()
    first, second = data["events"]
    assert code == 0 and bench.reloads == 0 and len(bench.launches) == 1
    assert [one["closed"] for one in first["windows"]] == [True]
    assert [one["why"] for one in first["other_screens"]] == [
        "Text was already in the middle of the screen before this event: MUNSTER."
    ]
    assert second["state"] == "fired" and second["other_screens"] == []


def test_a_tooltip_left_by_the_pointer_goes_away_with_it(bench):
    def prepare(game):
        def flush(timeout):
            if bench.fired == [] and not game.after_rest and game._pointer_rest:
                game.shown = [on_map("Rite", "Church of", at=(160, 380))]
                game.after_rest = [None]

        game._pointer_rest = None
        game._error_probe.flush = flush

    bench.events("town.1 = { }")
    bench.actions["town.1"] = {"window": window("The Old Mill")}
    bench.prepare = prepare
    rest = try_events._Run.open

    def open_then_move(run):
        rest(run)
        run.flush()  # the player moves the pointer over the map

    bench.monkeypatch.setattr(try_events._Run, "open", open_then_move)
    _, data, _ = bench.run()
    (event,) = data["events"]
    assert event["other_screens"] == [] and event["windows"][0]["closed"]
    assert bench.reloads == 0


@pytest.mark.parametrize("captures", [True, False])
def test_an_image_is_kept_when_a_window_is_open_before_the_event(bench, captures):
    bench.events("town.1 = { }")
    left = window("The Old Mill", "It is quiet.", then=STAYS)

    def prepare(game):
        game.shown, game.after_reload = [left], left

    bench.prepare = prepare
    _, data, _ = bench.run(captures=captures)
    (event,) = data["events"]
    assert event["state"] == "not_fired" and bench.fired == [] and event["windows"] == []
    assert "already in the middle of the screen: The Old Mill" in event["reason"]
    assert len(event["other_screens"]) == 2 and bench.reloads == 1  # one for each try
    for screen in event["other_screens"]:
        assert "before this event: The Old Mill" in screen["why"]
        assert bool(screen["image"]) == captures
        assert not captures or (bench.output / screen["image"]).is_file()
    text = (bench.output / "events-001.md").read_text(encoding="utf-8")
    assert ("[See the screen](<captures/001_0001_town_1_other1.jpg>)" in text) == captures


def test_the_launch_uses_the_mod_the_save_and_the_order_of_the_others(bench):
    bench.events("town.1 = { }")
    (bench.user_dir / "mod" / "base.mod").write_text('path="mod/base"\n', encoding="utf-8")
    (bench.user_dir / "mod" / "base").mkdir()
    code, data, text = bench.run(always_load=["mod/base.mod"], console_scancode=0x2B)
    launch = bench.launches[0]
    assert code == 0 and data["complete"]
    assert launch["save"] == "demo" and launch["mods"] == ("mod/base.mod", MOD)
    assert launch["console_scancode"] == 0x2B and "ai" not in launch
    assert "1 event to fire: about 30" in text


def test_windows_opened_one_by_the_other_are_all_kept(bench):
    last = window("The Miller Leaves", "He will not come back.")
    event = bench.one({"window": window("The Old Mill", "It is quiet.", then=last)})
    assert [one["from_click"] for one in event["windows"]] == [False, True]
    assert all(one["closed"] for one in event["windows"])
    assert len({one["image"] for one in event["windows"]}) == 2


@pytest.mark.parametrize(
    ("then", "clicks", "problem"),
    [
        (STAYS, 3, "it was still there after 3 clicks"),
        (AGAIN, 1, "it came back after a click"),
    ],
)
def test_a_window_that_does_not_close_is_given_up(bench, then, clicks, problem):
    bench.events("town.1 = { }\ntown.2 = { }")
    bench.actions["town.1"] = {"window": window("The Menu", "Choose again.", then=then)}
    code, data, text = bench.run()
    first, second = data["events"]
    assert code == 0 and len(bench.clicks) == clicks
    assert first["state"] == "fired" and not first["to_check"]
    assert first["windows"][0]["problem"] == problem and not first["windows"][0]["closed"]
    assert "town.1: 1 window, not closed" in text
    assert bench.reloads == 1 and second["state"] == "fired"  # nothing is left on the screen


def test_a_menu_that_goes_round_through_another_window_is_given_up(bench):
    menu = window("Harvest", "Choose what to do.")
    menu["then"] = window("Steward", "Nothing was found there.", then=menu)
    event = bench.one({"window": menu})
    assert len(event["windows"]) == 2
    assert event["windows"][1]["problem"] == "it came back after a click"


def test_a_chain_without_end_is_stopped(bench):
    chain = None
    for name in "ABCDEFGHIJ":
        chain = window(name * 9, f"text {name * 9}", then=chain)
    event = bench.one({"window": chain})
    assert len(event["windows"]) == try_events.MAX_WINDOWS
    assert "8 windows opened" in event["windows"][-1]["problem"]


def test_a_hidden_event_that_opens_a_window_says_that_another_one_did(bench):
    event = bench.one({"window": window("News", "From afar.")}, "town.1 = { hidden = yes }")
    assert "opened by another event" in event["notes"][0]


def test_a_hidden_event_without_window_has_nothing_to_say(bench):
    event = bench.one({}, "town.1 = { hidden = yes }")
    assert event["state"] == "fired" and event["windows"] == [] and event["notes"] == []


def test_a_visible_event_without_window_says_it(bench):
    assert "not hidden" in bench.one({})["notes"][0]


def test_an_event_without_valid_option(bench):
    line = "[10:00:00][E][event.cpp:9]: Event town.1 triggered but has no valid options"
    event = bench.one({"errors": [line]})
    assert "none of its options" in event["notes"][0]
    assert event["to_check"]


def test_error_text_in_a_window_is_explained_and_is_not_an_error(bench):
    event = bench.one({"window": window("Dear ERROR:[scope]", "Come home.")})
    assert "often missing" in event["notes"][0]
    assert not event["to_check"]


def test_errors_are_grouped_and_those_of_the_loading_are_apart(bench):
    old = "[09:00:00][E][file.cpp:1]: Error in file: 'events/a.txt' line: 3"
    new = "[10:00:0{}][E][effect.cpp:2]: Unknown scope 'miller' in file: 'events/a.txt' line: 9"
    bench.loading = [old]
    event = bench.one({"errors": [new.format(1), new.format(2), old]})
    assert event["to_check"] and event["state"] == "fired"
    assert [one["count"] for one in event["errors"]] == [2]
    assert "Unknown scope 'miller'" in event["errors"][0]["text"]


def test_an_event_that_the_game_does_not_know_is_not_fired(bench):
    event = bench.one({"reply": "Event town.1 not a valid ID"})
    assert event["state"] == "not_fired" and "does not know" in event["reason"]


def test_a_silent_debug_log(bench):
    bench.silent = True
    bench.events("town.1 = { }\ntown.2 = { }")
    bench.actions["town.1"] = {"window": window("The Old Mill")}
    _, data, _ = bench.run()
    assert [event["state"] for event in data["events"]] == ["fired", "not_fired"]
    assert "did not answer" in data["events"][1]["reason"]


def test_another_scope_is_said(bench):
    event = bench.one({}, "town.1 = { scope = landed_title hidden = yes }")
    assert "scope of type landed_title" in event["notes"][0]


def test_the_death_of_the_character_reloads_the_save(bench):
    bench.events("town.1 = { }\ntown.2 = { }")
    bench.actions["town.1"] = {"window": window("You may continue playing as", "Robert")}
    _, data, _ = bench.run()
    assert data["events"][0]["windows"][0]["problem"] == "the played character died"
    assert bench.clicks == [] and bench.reloads == 1


def test_the_save_is_reloaded_from_time_to_time(bench):
    count = try_events.SAVE_EVERY * 2 + 1
    bench.events("\n".join(f"town.{number} = {{ }}" for number in range(1, count + 1)))
    code, _, _ = bench.run()
    assert code == 0 and bench.reloads == 2 and len(bench.fired) == count


def test_an_event_that_fails_is_tried_again_on_a_fresh_save(bench):
    event = bench.one([{"raises": game_mod.PilotError("not typed")}, {}])
    assert event["state"] == "fired" and bench.reloads == 1


def test_a_crash_is_reported_and_the_game_is_launched_again(bench):
    bench.events("town.1 = { }\ntown.2 = { }")
    bench.actions["town.1"] = {"crash": True}
    code, data, _ = bench.run()
    assert code == 0 and len(bench.launches) == 2
    assert "The game closed" in data["events"][0]["reason"]
    assert data["events"][1]["state"] == "fired"
    assert all(game.closed for game in bench.games)


def test_three_failures_in_a_row_end_the_run_and_keep_the_results(bench):
    bench.events("\n".join(f"town.{number} = {{ }}" for number in range(1, 6)))
    for number in range(1, 6):
        bench.actions[f"town.{number}"] = {"raises": game_mod.PilotError("no console")}
    code, data, _ = bench.run()
    assert code == 1 and not data["complete"]
    assert "3 events in a row" in data["stopped"]
    assert [event["state"] for event in data["events"]] == ["not_fired"] * 3 + ["not_reached"] * 2


def test_the_run_waits_for_a_mouse_in_use(bench):
    bench.prepare = lambda game: game.mouse.refusals.append("in use")
    bench.one({"window": window("The Old Mill")})
    assert bench.games[0].mouse.waited == 1


@pytest.mark.parametrize(("refusal", "free"), [("pause", True), ("in use", False)])
def test_the_player_keeps_the_mouse(bench, refusal, free):
    bench.events("town.1 = { }\ntown.2 = { }")

    def click(x, y):
        game = bench.games[0]
        game.mouse.refusals, game.mouse.free = [refusal], free
        game.shown = [None]

    def prepare(game):
        game.click = click

    bench.prepare = prepare
    bench.actions["town.1"] = {"window": window("The Old Mill")}
    bench.actions["town.2"] = {"window": window("The New Mill")}
    code, data, text = bench.run()
    assert code == 1 and "The run stopped" in text
    first, second = data["events"]
    assert first["windows"][0]["closed"]
    assert second["state"] == "fired" and "stopped during this event" in second["reason"]
    assert bench.games[0].closed


def test_pause_between_two_loans_ends_the_run(bench):
    bench.events("town.1 = { }\ntown.2 = { }")

    def prepare(game):
        run = game.run

        def press_pause(command):
            run(command)
            game.mouse.paused = True

        game.run = press_pause

    bench.prepare = prepare
    code, data, _ = bench.run()
    assert code == 1 and "Pause was pressed" in data["stopped"]
    assert [event["state"] for event in data["events"]] == ["fired", "not_reached"]
    assert bench.fired == ["town.1"] and bench.games[0].closed


def test_pause_while_the_save_is_loaded_does_not_launch_the_game_again(bench):
    bench.events("\n".join(f"town.{number} = {{ }}" for number in range(1, 12)))

    def prepare(game):
        def reload():
            game.date = None  # Load was already clicked
            raise MouseRefused("Pause pressed", "pause")

        game.reload = reload

    bench.prepare = prepare
    code, data, _ = bench.run()
    assert code == 1 and "Pause was pressed" in data["stopped"]
    assert len(bench.launches) == 1 and bench.games[0].closed


def test_ctrl_c_keeps_the_results_and_closes_the_game(bench):
    bench.events("town.1 = { }\ntown.2 = { }\ntown.3 = { }")
    bench.actions["town.2"] = {"raises": KeyboardInterrupt()}
    code, data, _ = bench.run()
    assert code == 130 and bench.games[0].closed
    assert data["stopped"] == "The run was stopped with Ctrl+C."
    assert [event["state"] for event in data["events"]] == ["fired", "not_fired", "not_reached"]


def test_a_game_that_does_not_start(bench):
    bench.events("town.1 = { }")
    bench.launch_errors = [game_mod.PilotError("no window")]
    code, data, text = bench.run()
    assert code == 1 and data == {} and "no window" in text


def test_no_captures(bench):
    bench.events("town.1 = { }")
    bench.actions["town.1"] = {"window": window("The Old Mill")}
    _, data, _ = bench.run(captures=False)
    assert data["events"][0]["windows"][0] == {
        "image": None,
        "closed": True,
        "from_click": False,
        "problem": None,
    }
    assert not (bench.output / "captures").exists()


def test_a_second_run_keeps_the_first_one(bench):
    bench.events("town.1 = { }")
    bench.actions["town.1"] = {"window": window("The Old Mill")}
    bench.run()
    bench.run()
    names = sorted(path.name for path in bench.output.glob("events-*"))
    assert names == [f"events-00{n}.{suffix}" for n in (1, 2) for suffix in ("html", "json", "md")]
    assert len(list((bench.output / "captures").iterdir())) == 2


def test_only_and_duplicates(bench):
    bench.events(
        "town.1 = { }\ntown.1 = { }\ntown.2 = { }\nfarm.1 = { }\nfarm.x = { option = { } }"
    )
    code, data, _ = bench.run(only=["town.1", "farm"])
    first, *others = data["events"]
    assert code == 0 and first["id"] == "town.1"
    assert "defined more than once: events/a.txt:1, events/a.txt:2" in first["notes"][0]
    assert [event["id"] for event in others] == ["farm.1", "farm.x"]
    assert others[1]["state"] == "not_fired"
    assert bench.fired == ["town.1", "farm.1"]  # farm.x is never typed in the console


def test_markdown_says_what_happened_without_a_verdict(bench):
    bench.events("town.1 = { }\ntown.2 = { hidden = yes }\ntown.3 = { }")
    bench.actions["town.1"] = {"window": window("The Menu", "Again.", then=STAYS)}
    bench.actions["town.2"] = {"errors": ["[10:00:00][E][a.cpp:1]: Unknown scope"]}
    bench.actions["town.3"] = {"reply": "Event town.3 not a valid ID"}
    bench.run()
    text = (bench.output / "events-001.md").read_text(encoding="utf-8")
    assert "does not say if an event is good or broken" in text
    assert "## To check (1)" in text and "## Not fired (1)" in text
    assert "[window](<captures/001_0001_town_1_1.jpg>), not closed" in text


def refused(bench: Bench, said: str, **kwargs) -> None:
    code, _, text = bench.run(**kwargs)
    assert code == 2 and said in text
    assert bench.launches == [] and not bench.output.exists()


def test_markdown_shows_the_words_of_the_mod_as_they_are(bench):
    bench.one({}, 'town.1 = { scope = "<img src=x>" }')
    text = (bench.output / "events-001.md").read_text(encoding="utf-8")
    assert "<img" not in text.replace("\\<img", "") and "img src=x" in text


def test_what_is_refused_before_the_launch(bench, monkeypatch):
    refused(bench, "no event to fire")
    bench.events("town.1 = { }")
    refused(bench, "no event of the mod", only=["village"])
    refused(bench, "missing.mod", always_load=["mod/missing.mod"])
    monkeypatch.setattr(game_mod, "detect_ocr_language", lambda folder: "fr")
    refused(bench, "game in English")
    monkeypatch.setattr(try_events, "missing_screen_modules", lambda: ["pillow"])
    refused(bench, "pillow")


def test_the_files_of_a_stopped_run_are_put_back_first(bench, monkeypatch):
    def leftovers(folder):
        raise game_mod.PilotError("run restore first")

    bench.events("town.1 = { }")
    monkeypatch.setattr(game_mod, "refuse_leftovers", leftovers)
    refused(bench, "run restore first")


def test_a_missing_save_or_an_output_inside_the_mod_is_refused(bench):
    bench.events("town.1 = { }")
    bench.output = bench.mod / "results"
    refused(bench, "inside a mod")
    (bench.user_dir / "save games" / "demo.ck3").unlink()
    refused(bench, "demo")


def test_a_game_still_in_use(bench, monkeypatch):
    def busy(*args, **kwargs):
        raise game_mod.GameBusy("another program plays")

    bench.events("town.1 = { }")
    monkeypatch.setattr(game_mod, "game_turn", busy)
    code, _, text = bench.run()
    assert code == 3 and "another program plays" in text and bench.launches == []


def test_command_line(monkeypatch):
    calls = []
    monkeypatch.setattr(
        try_events, "try_events", lambda *args, **kwargs: calls.append((args, kwargs)) or 0
    )
    command = ["try-events", "--mod", MOD, "--save", "demo", "--only", "town", "--no-captures"]
    assert cli.main(command) == 0
    args, kwargs = calls[0]
    assert args == (MOD, "demo")
    assert kwargs == {
        "only": ["town"],
        "always_load": [],
        "captures": False,
        "output": try_events.DEFAULT_OUTPUT,
        "options": [],
        "user_dir": None,
        "console_scancode": 0x29,
        "wait": 3600.0,
    }
