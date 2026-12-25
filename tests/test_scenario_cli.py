"""``python -m puppetking run`` with a fake game."""

from __future__ import annotations

import io
import json
import re
import sys
import types
from pathlib import Path

import pytest
from scenario_fakes import FakeGame, fixture_save

import puppetking.scenario_cli as cli
from puppetking.guardian import Report
from puppetking.user_folder import UserFolderError, choose_user_folder

PASSING = """\
name = "Gold event"
save = "start"
mods = ["mod/my_mod.mod"]
[[step]]
save = "before"
[[step]]
run = "effect add_gold = 100"
[[step]]
save = "after"
expect = [{ character = "player", field = "gold", change_from = "before", equals = 100 }]
"""
FAILING = PASSING.replace("equals = 100 }", "equals = 50 }")


class Launcher:
    """Stands for the ``Game`` class: keeps the launched games."""

    def __init__(self) -> None:
        self.games: list[FakeGame] = []
        self.launches: list[dict] = []
        self.launch_error: Exception | None = None
        self.close_error: Exception | None = None
        self.anomalies: list[str] = []
        self.fail_on: dict[str, BaseException] = {}
        self.exit_code: int | None = None

    def launch(self, save, *, output, ai, mods, options, series, user_dir, console_scancode):
        self.launches.append(
            {
                "save": save,
                "output": output,
                "ai": ai,
                "mods": mods,
                "options": options,
                "user_dir": user_dir,
                "console_scancode": console_scancode,
            }
        )
        assert series.current_scenario is not None
        if self.launch_error is not None:
            raise self.launch_error
        game = FakeGame(output)
        game.log = ["error while loading"]
        game.fail_on = self.fail_on
        game.process = types.SimpleNamespace(poll=lambda: self.exit_code)
        game.closed = 0

        def close():
            game.closed += 1
            if self.close_error is not None:
                raise self.close_error
            return Report(anomalies=self.anomalies)

        game.close = close
        self.games.append(game)
        return game


@pytest.fixture
def launcher(tmp_path, monkeypatch) -> Launcher:
    user_dir = tmp_path / "user"
    for folder in ("save games", "mod"):
        (user_dir / folder).mkdir(parents=True)
    (user_dir / "save games" / "start.ck3").write_bytes(fixture_save())
    (user_dir / "mod" / "my_mod.mod").write_text('path="x"', encoding="utf-8")
    fake = Launcher()
    module = types.ModuleType("puppetking.game")
    module.Game = fake
    module.PilotError = UserFolderError
    module.launch_user_dir = lambda wanted, options: choose_user_folder(
        wanted, options, find=lambda: user_dir, default=lambda: user_dir
    )
    monkeypatch.setitem(sys.modules, "puppetking.game", module)
    monkeypatch.setattr(cli, "missing_screen_modules", list)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "appdata"))
    monkeypatch.chdir(tmp_path)
    return fake


def _write(name: str, source: str) -> str:
    file = Path("tests") / f"{name}.ck3test.toml"
    file.parent.mkdir(exist_ok=True)
    file.write_text(source, encoding="utf-8")
    return str(file)


def _run(*paths: str, **kwargs) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = cli.run_files(paths, out=out, err=err, **kwargs)
    return code, out.getvalue(), err.getvalue()


def test_a_passing_scenario(launcher, tmp_path):
    code, out, err = _run(_write("gold", PASSING), options=["-debug_mode"])
    assert (code, err) == (0, "")
    folder = Path("puppetking-results") / "gold"
    assert launcher.launches == [
        {
            "save": "start",
            "output": folder,
            "ai": False,
            "mods": ("mod/my_mod.mod",),
            "options": ("-debug_mode",),
            "user_dir": None,
            "console_scancode": 0x29,
        }
    ]
    assert launcher.games[0].closed == 1
    assert "PASSED Gold event\n  [passed ] step 1: save before" in out
    assert out.endswith("1 passed, 0 failed\n")
    assert (folder / "gold_after.ck3").is_file()
    report = (folder / "report.md").read_text(encoding="utf-8")
    assert re.search(r"^- Date: \d{4}-\d\d-\d\d ", report, re.M)
    assert "- Series: scenarios\n- Game version: 1.21.1.1\n" in report
    assert "Results: 1 passed, 0 failed" in report
    assert "- `effect add_gold = 100` (step: step 2: run effect" in report
    assert "error while loading" in report
    assert str(tmp_path) not in report
    status = json.loads(Path("puppetking-results/status.json").read_text(encoding="utf-8"))
    assert (status["state"], status["done"], status["failed"]) == ("finished", 1, 0)


def test_a_failing_scenario_keeps_a_save_and_the_next_one_runs(launcher):
    code, out, _ = _run(_write("a", FAILING), _write("b", PASSING))
    assert code == 1
    assert "1 of 1 checks failed:" in out
    assert "expected about 50, got 100.0 (a.ck3test.toml:10)" in out
    assert out.endswith("1 passed, 1 failed\n")
    save_call = launcher.games[0].calls[-1]
    assert save_call == ("save", "failure_a", {"timeout": 120, "check_date": False})
    report = Path("puppetking-results/a/report.md").read_text(encoding="utf-8")
    assert "Failure save: [failure_a.ck3]" in report
    assert len(launcher.launches) == 2


def test_no_failure_save(launcher):
    code, _, _ = _run(_write("a", FAILING), failure_save=False)
    assert code == 1
    assert launcher.games[0].calls[-1][1] == "a_after"


def test_failure_save_notes(launcher):
    launcher.fail_on = {"advance": RuntimeError("stuck"), "save": RuntimeError("disk full")}
    source = 'save = "start"\n[[step]]\nadvance = 1\n'
    _run(_write("a", source))
    report = Path("puppetking-results/a/report.md")
    assert "No failure save: saving failed: RuntimeError: disk full" in report.read_text("utf-8")
    launcher.exit_code = 3
    _run(_write("a", source))
    assert "the game process had exited" in report.read_text("utf-8")


def test_an_invalid_file_launches_nothing(launcher):
    code, out, err = _run(_write("a", PASSING), _write("b", '[[step]]\nadvance = "1"\n'))
    assert code == 2
    assert out == ""
    assert "b.ck3test.toml:2:" in err
    assert "fix: advance = 1" in err
    assert err.endswith("The game was not launched.\n")
    assert launcher.launches == []


def test_a_missing_file_of_the_player_launches_nothing(launcher):
    code, _, err = _run(_write("a", PASSING), _write("b", PASSING.replace("my_mod", "mymod")))
    assert code == 2
    assert 'did you mean "my_mod.mod"?' in err
    assert launcher.launches == []


def test_missing_screen_extra(launcher, monkeypatch):
    monkeypatch.setattr(cli, "missing_screen_modules", lambda: ["winocr"])
    assert _run(_write("a", PASSING))[0] == 0
    code, _, err = _run(_write("b", 'save = "start"\n[[step]]\nreload = true\n'))
    assert code == 2
    assert "winocr" in err


def test_save_option_replaces_the_save_of_the_file(launcher):
    file = _write("a", PASSING.replace('save = "start"\n', "", 1))
    assert _run(file)[0] == 2
    assert _run(file, save="start")[0] == 0
    assert launcher.launches[0]["save"] == "start"


def test_check_only_needs_no_game(launcher, monkeypatch):
    monkeypatch.setitem(sys.modules, "puppetking.game", None)
    file = _write("a", PASSING)
    code, out, _ = _run(file, check_only=True)
    assert code == 0
    assert out == f"OK {file}: 3 step(s)\n"


def test_a_folder_stands_for_its_files(launcher):
    _write("b", PASSING)
    _write("a", PASSING)
    Path("tests/other.toml").write_text("x = 1", encoding="utf-8")
    assert [path.name for path in cli.find_files(["tests", "tests/a.ck3test.toml"])] == [
        "a.ck3test.toml",
        "b.ck3test.toml",
    ]
    Path("empty").mkdir()
    code, _, err = _run("empty")
    assert code == 2
    assert "no scenario in this folder" in err


def test_two_files_with_the_same_name_do_not_share_a_folder(launcher):
    first = _write("a", PASSING)
    Path("more").mkdir()
    second = Path("more/a.ck3test.toml")
    second.write_text(PASSING, encoding="utf-8")
    assert _run(first, str(second))[0] == 0
    assert [launch["output"].name for launch in launcher.launches] == ["a", "a_2"]


def test_launch_failure_stops_the_run(launcher):
    launcher.launch_error = RuntimeError("CK3 is already running")
    code, out, _ = _run(_write("a", PASSING), _write("b", PASSING))
    assert code == 1
    assert "the game did not start: CK3 is already running" in out
    assert out.endswith("0 passed, 1 failed, 1 not run\n")
    report = Path("puppetking-results/a/report.md").read_text(encoding="utf-8")
    assert "Launch error: RuntimeError: CK3 is already running" in report


def test_close_failure_stops_the_run(launcher):
    launcher.close_error = RuntimeError("player files not restored")
    code, out, _ = _run(_write("a", PASSING), _write("b", PASSING))
    assert code == 1
    assert "WARNING: player files not restored" in out
    assert len(launcher.launches) == 1


def test_guardian_anomalies_are_shown(launcher):
    launcher.anomalies = ["autosave.ck3 changed"]
    code, out, _ = _run(_write("a", PASSING))
    assert code == 0
    assert "WARNING: player files: autosave.ck3 changed" in out


def test_ctrl_c_closes_the_game(launcher):
    launcher.fail_on = {"advance": KeyboardInterrupt()}
    with pytest.raises(KeyboardInterrupt):
        _run(_write("a", 'save = "start"\n[[step]]\nadvance = 1\n'))
    assert launcher.games[0].closed == 1


def test_command_line(monkeypatch, capsys):
    main = pytest.importorskip("puppetking.__main__")
    seen: dict = {}

    def fake_run_files(paths, **kwargs):
        seen.update(kwargs, paths=paths)
        return 7

    monkeypatch.setattr(cli, "run_files", fake_run_files)
    command = "run a.ck3test.toml b --save s --option=-x --no-failure-save --check --output o"
    command += " --user-dir u --console-scancode 43"
    assert main.main(command.split()) == 7
    assert seen == {
        "paths": ["a.ck3test.toml", "b"],
        "output": "o",
        "save": "s",
        "options": ["-x"],
        "series_name": "scenarios",
        "check_only": True,
        "failure_save": False,
        "user_dir": "u",
        "console_scancode": 43,
    }

    def interrupted(paths, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "run_files", interrupted)
    assert main.main(["run", "a"]) == 130
    assert "Interrupted" in capsys.readouterr().err


def test_report_says_from_which_step_debug_log_was_silent(launcher, monkeypatch):
    launch = launcher.launch

    def silent_launch(save, **kwargs):
        game = launch(save, **kwargs)
        # The log got the first command only; the game noticed the silence at the next one.
        written = "[00:00:01][D][console.cpp:1]: Running console command: "
        reply = "[00:00:01][D][console.cpp:2]: console_success: "
        game.debug_log = types.SimpleNamespace(lines=[], read=lambda: [])
        run = game.run

        def logged_run(command, **options):
            run(command, **options)
            if len(game.history) == 1:
                game.debug_log.lines += [written + command, f"{reply}done"]
            else:
                game._silent_from = 1

        game.run = logged_run
        return game

    monkeypatch.setattr(launcher, "launch", silent_launch)
    source = PASSING.replace('save = "after"', 'run = "observe"\n[[step]]\nsave = "after"')
    assert _run(_write("gold", source))[0] == 0
    report = Path("puppetking-results/gold/report.md").read_text(encoding="utf-8")
    (line,) = [line for line in report.splitlines() if line.startswith("- debug.log: ")]
    assert line.startswith("- debug.log: silent from `step 3: run observe` to the end.")


def test_the_chosen_user_folder_is_used(launcher, tmp_path):
    other = (tmp_path / "user").rename(tmp_path / "other")
    (tmp_path / "user").mkdir()
    file = _write("gold", PASSING)
    assert _run(file)[0] == cli.EXIT_INVALID  # the save is not in the usual folder
    assert _run(file, user_dir=str(other))[0] == 0
    assert [launch["user_dir"] for launch in launcher.launches] == [str(other)]


@pytest.mark.parametrize("kwargs", [{"user_dir": "missing"}, {"options": ["-userdir=x/"]}])
def test_a_user_folder_that_cannot_be_used_launches_nothing(launcher, kwargs):
    code, _, err = _run(_write("gold", PASSING), **kwargs)
    assert code == cli.EXIT_INVALID and "The game was not launched" in err
    assert launcher.launches == []


def test_the_chosen_console_key_is_used(launcher):
    assert _run(_write("gold", PASSING), console_scancode=0x2B)[0] == 0
    assert launcher.launches[0]["console_scancode"] == 0x2B
