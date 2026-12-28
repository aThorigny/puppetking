"""Offline tests for ``python -m puppetking selfcheck``: the game is a fake, not the guardian."""

from __future__ import annotations

import io
import shutil
import types
from contextlib import contextmanager
from pathlib import Path

import pytest

pytest.importorskip("winreg", reason="the game module needs Windows")

from puppetking import __main__ as cli
from puppetking import game as game_mod
from puppetking import selfcheck
from puppetking.dates import add_days
from puppetking.guardian import Guardian
from scenario_fakes import fixture_save

SAVE = "pk_throwaway"
START = "1066.9.15"


class FakeImage:
    size = (1280, 720)

    def __init__(self, colours=((0, 255), (0, 255), (0, 255))) -> None:
        self.colours = colours

    def getextrema(self):
        return self.colours

    def save(self, path) -> None:
        Path(path).write_bytes(b"png")


class FakeScreen:
    def __init__(self, game: FakeGame) -> None:
        self.game = game

    def capture(self) -> FakeImage:
        self.game.act("capture")
        return self.game.image

    def read(self, image=None) -> list[str]:
        self.game.act("text")
        assert image is self.game.image
        return self.game.lines


class FakeGame:
    """Does what each step expects, unless ``broken`` holds an error for that action."""

    def __init__(self, user_dir: Path, output: Path) -> None:
        self.guardian = Guardian(user_dir, output / "_guardian_backup")
        self.guardian.protect(user_dir / "save games" / f"{SAVE}.ck3")
        # What the game does by itself: it rewrites a file, and an autosave appears.
        (user_dir / "continue_game.json").write_text("changed by the game", encoding="utf-8")
        (user_dir / "save games" / "autosave.ck3").write_bytes(b"new")
        self.user_dir, self.output = user_dir, output
        self.date: str | None = START
        self.save_date = START
        self.real_date = START
        self.broken: dict[str, BaseException] = {}
        self.calls: list[str] = []
        self.labels: list[str] = []
        self.exit_code: int | None = None
        self.process = types.SimpleNamespace(poll=lambda: self.exit_code)
        self.image = FakeImage()
        self.lines = ["Haus Berengar"]
        self.screen = FakeScreen(self)
        self.reply = "Game ticked 1 days."
        self.saved_date: str | None = None
        self.report = None
        self._silent_from: int | None = None

    def act(self, name: str) -> None:
        self.calls.append(name)
        if name in self.broken:
            raise self.broken[name]

    @contextmanager
    def step(self, name: str):
        self.labels.append(name)
        yield

    def _ensure_alive(self) -> None:
        pass

    def _record_output(self, path: Path, kind: str) -> None:
        assert path.is_file() and kind == "capture"

    def run(self, command: str) -> None:
        self.act("run")

    def advance(self, days: int) -> None:
        self.act("command")
        self.real_date = add_days(self.real_date, days)
        self.date = add_days(self.date, days)

    def response(self, command: str) -> str:
        self.act("reply")
        return self.reply

    def _read_date(self, timeout: float, expected: str | None = None) -> str:
        self.act("date")
        return self.real_date

    def advance_to(self, date: str) -> None:
        self.act("advance")
        self.real_date = self.date = date

    def save(self, name: str) -> Path:
        self.act("save")
        self.output.mkdir(parents=True, exist_ok=True)
        path = self.output / f"{name}.ck3"
        date = (self.saved_date or self.real_date).encode()
        path.write_bytes(_save_dated(date))
        return path

    def is_true(self, condition: str) -> bool:
        self.act("question")
        return condition == "always = yes"

    def shortcut(self, name: str) -> None:
        self.act("shortcut")

    def reload(self) -> None:
        self.act("reload")
        self.real_date = self.date = self.save_date

    def close(self):
        if self.report is None:
            self.act("close")
            self.exit_code = 1
            self.report = self.guardian.restore(self.output)
            shutil.rmtree(self.guardian.backup_dir)
        return self.report


def _save_dated(date: bytes) -> bytes:
    data = fixture_save()
    header, _, rest = data.partition(b"\n")
    old = b"meta_date=1066.9.15"
    assert old in rest
    length = int(header[-8:], 16) + len(date) - len(b"1066.9.15")
    return header[:-8] + f"{length:08x}".encode() + b"\n" + rest.replace(old, b"meta_date=" + date)


class Bench:
    """The player's folder, and the launch that the command will find."""

    def __init__(self, tmp_path: Path) -> None:
        self.user_dir = tmp_path / "Jane Doe" / "Crusader Kings III"
        self.output = tmp_path / "results"
        (self.user_dir / "save games").mkdir(parents=True)
        (self.user_dir / "save games" / f"{SAVE}.ck3").write_bytes(fixture_save())
        (self.user_dir / "save games" / "campaign.ck3").write_bytes(b"mine")
        (self.user_dir / "continue_game.json").write_text("mine", encoding="utf-8")
        self.prepare = lambda game: None
        self.launch_error: BaseException | None = None
        self.launches: list[dict] = []
        self.game: FakeGame | None = None

    def launch(self, save: str, **kwargs) -> FakeGame:
        self.launches.append({"save": save, **kwargs})
        if self.launch_error is not None:
            raise self.launch_error
        self.game = FakeGame(self.user_dir, self.output)
        self.prepare(self.game)
        return self.game

    def run(self, **kwargs) -> tuple[int, dict[str, str], str]:
        """Return the exit code, the line of each step by key, and the whole text."""
        out = io.StringIO()
        code = selfcheck.run_selfcheck(SAVE, output=self.output, out=out, **kwargs)
        text = out.getvalue()
        lines = {
            step.key: line
            for step in selfcheck.STEPS
            for line in text.splitlines()
            if line.startswith("[") and f"] {step.title}: " in line
        }
        return code, lines, text


@pytest.fixture
def bench(tmp_path, monkeypatch) -> Bench:
    bench = Bench(tmp_path)
    monkeypatch.setattr(game_mod.Game, "launch", bench.launch)
    monkeypatch.setattr(game_mod, "default_user_dir", lambda: bench.user_dir)
    monkeypatch.setattr(
        game_mod, "find_exe", lambda: tmp_path / "Jane Doe" / "game" / "binaries" / "ck3.exe"
    )
    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)
    monkeypatch.setattr(selfcheck, "missing_screen_modules", list)
    monkeypatch.setattr(selfcheck.time, "sleep", lambda seconds: None)
    return bench


def _states(lines: dict[str, str]) -> dict[str, str]:
    return {key: line[1:].partition("]")[0].strip() for key, line in lines.items()}


def _not_passed(lines: dict[str, str]) -> dict[str, str]:
    return {key: state for key, state in _states(lines).items() if state != "passed"}


def test_all_steps_pass(bench):
    code, lines, text = bench.run()
    assert code == 0, text
    assert list(lines) == [step.key for step in selfcheck.STEPS]
    assert _not_passed(lines) == {}
    assert text.splitlines()[-1] == "13 passed, 0 failed, 0 not tried"
    for name in ("Puppet King: ", "Crusader Kings III: ", "Windows: ", "Python: "):
        assert any(line.startswith(name) for line in text.splitlines())
    assert "pk_selfcheck.ck3, dated 1066.10.16" in lines["save"]
    assert "back on 1066.9.15" in lines["reload"]
    assert (bench.output / "captures" / "selfcheck.png").is_file()
    assert (bench.user_dir / "continue_game.json").read_text(encoding="utf-8") == "mine"
    assert bench.game.labels == [s.title for s in selfcheck.STEPS if s.key != "launch"][:-2]
    assert bench.launches[0]["mouse_policy"] == "shared"


def test_a_failure_does_not_hide_the_next_steps(bench):
    def prepare(game):
        game.broken["question"] = game_mod.PilotError("no clear answer")

    bench.prepare = prepare
    code, lines, text = bench.run()
    assert code == 1
    assert _not_passed(lines) == {"question": "failed"}
    assert "no clear answer" in lines["question"]
    assert "12 passed, 1 failed, 0 not tried" in text


def test_a_step_waits_for_the_one_it_needs(bench):
    bench.prepare = lambda game: game.broken.update(command=game_mod.PilotError("not received"))
    code, lines, _ = bench.run()
    assert code == 1
    assert _not_passed(lines) == {"command": "failed", "reply": "not tried"}
    assert "needs the step 'send a command'" in lines["reply"]


def test_an_unexpected_error_is_a_failure_with_its_type(bench):
    bench.prepare = lambda game: game.broken.update(capture=KeyError("frame"))
    code, lines, _ = bench.run()
    assert code == 1
    assert _not_passed(lines) == {"capture": "failed", "text": "not tried"}
    assert "KeyError" in lines["capture"]


def test_save_is_not_typed_while_the_console_does_not_work(bench):
    lost = game_mod.PilotError("command not received by the game")
    bench.prepare = lambda game: game.broken.update(command=lost, date=lost, run=lost)
    code, lines, _ = bench.run()
    assert code == 1
    assert _states(lines)["save"] == "not tried"
    assert "save" not in bench.game.calls


def test_a_wrong_date_is_a_failure_and_the_next_steps_use_the_real_one(bench):
    def prepare(game):
        game.real_date = "1066.12.1"

    bench.prepare = prepare
    code, lines, _ = bench.run()
    assert code == 1
    assert _not_passed(lines) == {"date": "failed"}
    assert "the game is on 1066.12.2, expected 1066.9.16" in lines["date"]


def test_a_date_that_cannot_be_read_is_not_kept(bench):
    error = game_mod.PilotError("no DATE line")
    bench.prepare = lambda game: game.broken.update(date=error)
    code, lines, _ = bench.run()
    assert code == 1
    assert _not_passed(lines) == {"date": "failed", "advance": "failed"}
    assert "the date in the game is not known" in lines["save"]


@pytest.mark.parametrize(
    ("key", "change", "said"),
    [
        ("reply", {"reply": "Unknown command"}, "'Unknown command'"),
        ("save", {"saved_date": "1066.9.15"}, "expected 1066.10.16"),
        ("capture", {"image": FakeImage(((7, 7), (7, 7), (7, 7)))}, "single colour"),
        ("text", {"lines": ["", "  "]}, "no text read"),
        ("question", {"is_true": lambda condition: True}, "'always = no' was answered True"),
        ("reload", {"save_date": "1066.9.14", "reload": lambda: None}, "expected 1066.9.14"),
    ],
)
def test_a_wrong_result_is_a_failure(bench, key, change, said):
    bench.prepare = lambda game: vars(game).update(change)
    code, lines, _ = bench.run()
    assert code == 1
    assert _states(lines)[key] == "failed"
    assert said in lines[key]


def test_launch_failure(bench):
    bench.launch_error = game_mod.PilotError(f"save file not found: {bench.user_dir / 'x.ck3'}")
    code, lines, text = bench.run()
    assert code == 1
    states = _states(lines)
    assert states.pop("launch") == "failed"
    assert states.pop("files") == "passed"
    assert set(states.values()) == {"not tried"}
    assert "the game did not start" in lines["close"]
    assert "1 passed, 1 failed, 11 not tried" in text


def test_player_files_are_not_judged_while_a_game_is_open(bench, monkeypatch):
    bench.launch_error = game_mod.PilotError("CK3 is already running")
    answers = iter([False])  # free when its turn comes, then open
    monkeypatch.setattr(game_mod, "is_game_running", lambda: next(answers, True))
    _, lines, _ = bench.run()
    assert _states(lines)["files"] == "not tried"


def test_a_game_still_in_use_has_its_own_exit_code(bench, monkeypatch):
    monkeypatch.setattr(game_mod, "is_game_running", lambda: True)
    err = io.StringIO()
    code, lines, _ = bench.run(wait=0, err=err)
    assert code == 3
    assert "nothing was launched" in err.getvalue()
    assert lines == {}
    assert bench.launches == []


def test_missing_screen_extra(bench, monkeypatch):
    monkeypatch.setattr(selfcheck, "missing_screen_modules", lambda: ["winocr"])
    code, lines, _ = bench.run()
    assert code == 0
    assert _not_passed(lines) == dict.fromkeys(("capture", "text", "reload"), "not tried")
    assert 'winocr not installed (pip install "puppetking[screen]")' in lines["reload"]


def test_no_mouse(bench):
    code, lines, _ = bench.run(use_mouse=False)
    assert code == 0
    assert _not_passed(lines) == {"reload": "not tried"}
    assert "--no-mouse" in lines["reload"]
    assert "reload" not in bench.game.calls
    assert bench.launches[0]["mouse_policy"] == "keyboard_only"


def test_only_the_reload_borrows_the_mouse():
    assert [step.key for step in selfcheck.STEPS if step.mouse] == ["reload"]


def test_reload_is_not_tried_in_another_language(bench):
    (bench.user_dir / "pdx_settings.txt").write_text(
        '"System"={ "language"={ version=0 value="l_french" } }', encoding="utf-8"
    )
    code, lines, _ = bench.run()
    assert code == 0
    assert _not_passed(lines) == {"reload": "not tried"}


def test_ctrl_c_closes_the_game_and_restores_the_files(bench):
    bench.prepare = lambda game: game.broken.update(advance=KeyboardInterrupt())
    code, lines, text = bench.run()
    assert code == 130
    states = _states(lines)
    assert [key for key, state in states.items() if state == "passed"] == [
        "launch",
        "command",
        "reply",
        "date",
        "close",
        "files",
    ]
    assert "interrupted" in lines["advance"]
    assert "Interrupted: closing the game" in text


def test_ctrl_c_during_the_launch(bench):
    bench.launch_error = KeyboardInterrupt()
    code, lines, _ = bench.run()
    assert code == 130
    assert _states(lines)["files"] == "passed"


def test_a_second_ctrl_c_does_not_stop_the_restoration(bench):
    def prepare(game):
        close = game.close
        presses = [KeyboardInterrupt(), KeyboardInterrupt()]

        def interrupted_close():
            if presses:
                raise presses.pop()
            return close()

        game.close = interrupted_close

    bench.prepare = prepare
    code, lines, _ = bench.run()
    assert code == 0
    assert _not_passed(lines) == {}


def test_a_game_that_stops_by_itself_is_a_failure(bench):
    def prepare(game):
        game.shortcut = lambda name: setattr(game, "exit_code", 3)

    bench.prepare = prepare
    code, lines, _ = bench.run()
    assert code == 1
    assert _states(lines)["capture"] == "not tried"
    assert _states(lines)["close"] == "failed"
    assert "stopped by itself before (code 3)" in lines["close"]
    assert _states(lines)["files"] == "passed"


def test_a_close_that_fails_is_tried_once_and_the_files_are_still_compared(bench):
    bench.prepare = lambda game: game.broken.update(close=game_mod.PilotError("did not exit"))
    code, lines, _ = bench.run()
    assert code == 1
    assert bench.game.calls.count("close") == 1
    assert "did not exit" in lines["close"]
    assert "autosave.ck3 (new), continue_game.json (changed)" in lines["files"]


def test_a_save_of_the_player_that_disappeared_is_a_failure(bench):
    bench.prepare = lambda game: (game.user_dir / "save games" / "campaign.ck3").unlink()
    code, lines, _ = bench.run()
    assert code == 1
    assert _not_passed(lines) == {"close": "failed", "files": "failed"}
    assert "campaign.ck3 (missing)" in lines["files"]


def test_no_personal_path_in_the_summary(bench):
    def prepare(game):
        game.broken["question"] = OSError(2, "No such file", str(bench.user_dir / "run" / "q.txt"))
        game.broken["shortcut"] = game_mod.PilotError(
            f"see {bench.output / 'captures'}\nand {game_mod.find_exe()}"
        )
        game.broken["capture"] = OSError(13, "Denied", r"D:\John Smith\other\file.txt")
        game.broken["reload"] = game_mod.PilotError(f"in {Path.home() / 'Documents'}")

    bench.prepare = prepare
    _, lines, text = bench.run()
    assert "<CK3 user folder>" in lines["question"] and "q.txt" in lines["question"]
    assert "<output>" in lines["shortcut"] and "<game folder>" in lines["shortcut"]
    assert "'<abs>/file.txt'" in lines["capture"]
    for private in ("Jane", "Smith", str(bench.output), str(Path.home() / "Documents")):
        assert private not in text


def test_silent_debug_log_is_mentioned(bench):
    bench.prepare = lambda game: setattr(game, "_silent_from", 10)
    _, lines, _ = bench.run()
    assert "debug.log is silent" in lines["date"]


def test_command_line(monkeypatch):
    calls = []
    monkeypatch.setattr(
        selfcheck, "run_selfcheck", lambda save, **kwargs: calls.append((save, kwargs)) or 1
    )
    assert cli.main(["selfcheck", "--save", SAVE]) == 1
    options = ["--output", "out", "--option=-userdir=C:/ck3/", "--no-mouse"]
    cli.main(["selfcheck", "--save", SAVE, *options])
    cli.main(["selfcheck", "--save", SAVE, "--user-dir", "C:/ck3", "--console-scancode", "0x2B"])
    usual = {
        "output": selfcheck.DEFAULT_OUTPUT,
        "options": [],
        "use_mouse": True,
        "user_dir": None,
        "console_scancode": 0x29,
        "wait": 3600.0,
    }
    assert calls == [
        (SAVE, usual),
        (SAVE, usual | {"output": "out", "options": ["-userdir=C:/ck3/"], "use_mouse": False}),
        (SAVE, usual | {"user_dir": "C:/ck3", "console_scancode": 0x2B}),
    ]


def test_another_user_folder_and_console_key(bench, monkeypatch, tmp_path):
    documents = tmp_path / "Documents of Jane"
    documents.mkdir()
    monkeypatch.setattr(game_mod, "default_user_dir", lambda: documents)
    bench.prepare = lambda game: (game.user_dir / "save games" / "campaign.ck3").unlink()
    code, lines, text = bench.run(user_dir=bench.user_dir, console_scancode=0x2B)
    assert code == 1
    assert bench.launches[0]["user_dir"] == bench.user_dir
    assert bench.launches[0]["console_scancode"] == 0x2B
    assert "campaign.ck3 (missing)" in lines["files"]  # that folder is the one compared
    assert "Jane" not in text


def test_ctrl_c_while_another_program_plays(bench, monkeypatch):
    def interrupted(*args, **options):
        raise KeyboardInterrupt

    monkeypatch.setattr(game_mod, "game_turn", interrupted)
    code, _, text = bench.run()
    assert code == 130 and "was not launched" in text
    assert bench.launches == []


def test_a_refused_user_folder_launches_nothing(bench, monkeypatch, tmp_path):
    err = io.StringIO()
    code, lines, text = bench.run(user_dir=tmp_path / "missing", err=err)
    assert (code, lines, text) == (2, {}, "")
    assert "user folder not found" in err.getvalue()
    monkeypatch.setenv("CK3_USER_DIR", str(tmp_path))
    assert bench.run(err=err)[0] == 2
    assert "the game does not read this variable" in err.getvalue()
    assert bench.launches == []
