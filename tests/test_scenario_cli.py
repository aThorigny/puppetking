"""``python -m puppetking run`` with a fake game."""

from __future__ import annotations

import io
import json
import re
import sys
import types
from pathlib import Path

import pytest
from fake_tiger import remark
from scenario_fakes import FakeGame, fixture_save

import puppetking.scenario_cli as cli
from puppetking import tiger as tiger_mod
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


class GameBusy(RuntimeError):
    pass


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

    def launch(self, save, *, output, ai, mods, options, series, user_dir, console_scancode, wait):
        self.launches.append(
            {
                "save": save,
                "output": output,
                "ai": ai,
                "mods": mods,
                "options": options,
                "user_dir": user_dir,
                "console_scancode": console_scancode,
                "wait": wait,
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
    module.GameBusy = GameBusy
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
            "wait": 3600.0,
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


def test_a_game_still_in_use_is_not_a_failure(launcher):
    launcher.launch_error = GameBusy("not free after 60 min")
    code, out, _ = _run(_write("a", PASSING), _write("b", PASSING))
    assert code == 3
    assert "NOT RUN Gold event: the game did not start: not free after 60 min" in out
    assert out.endswith("0 passed, 0 failed, 2 not run\n")
    assert len(launcher.launches) == 1


def test_a_failure_before_a_game_in_use_is_still_a_failure(launcher, monkeypatch):
    launch = launcher.launch

    def busy_after_one(save, **kwargs):
        launcher.launch_error = GameBusy("in use") if launcher.launches else None
        return launch(save, **kwargs)

    monkeypatch.setattr(launcher, "launch", busy_after_one)
    launcher.fail_on = {"advance": RuntimeError("no")}
    code, out, _ = _run(
        _write("a", 'save = "start"\n[[step]]\nadvance = 1\n'), _write("b", PASSING)
    )
    assert code == 1
    assert out.endswith("0 passed, 1 failed, 1 not run\n")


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
    command += " --user-dir u --console-scancode 43 --wait 1.5 --tiger-baseline r --tiger-stop"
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
        "wait": 90.0,
        "tiger": True,
        "tiger_baseline": "r",
        "tiger_stop": True,
    }
    main.main(["run", "a", "--no-tiger"])
    assert seen["tiger"] is False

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


# --- The mod files, checked by ck3-tiger before the launch


@pytest.fixture
def modded(launcher, tiger, tmp_path):
    """The launcher, with an installed game, two real mods and the fake ck3-tiger."""
    ck3 = tmp_path / "ck3"
    (ck3 / "game").mkdir(parents=True)
    module = sys.modules["puppetking.game"]
    module.find_exe = lambda: ck3 / "binaries" / "ck3.exe"
    module.installed_version = lambda exe: "1.21.2"
    for name in ("my_mod", "other"):
        folder = tmp_path / "user" / "mod" / name
        folder.mkdir()
        folder.with_suffix(".mod").write_text(f'path="mod/{name}"', encoding="utf-8")
    launch = launcher.launch

    def after_the_check(save, **kwargs):
        launcher.checks_before = len(tiger.checks)
        return launch(save, **kwargs)

    launcher.launch = after_the_check
    return launcher


def _save_record(*mods: str) -> str:
    check = tiger_mod.TigerCheck(mods=tuple(tiger_mod.ModCheck(mod, mod) for mod in mods))
    tiger_mod.write_record("record.json", check, created="today", overwrite=True)
    return "record.json"


def _report(name: str) -> str:
    return (Path("puppetking-results") / name / "report.md").read_text(encoding="utf-8")


def test_mods_are_checked_before_the_launch(modded, tiger):
    tiger.answers(remarks={"my_mod.mod": [remark()]})
    code, out, err = _run(_write("gold", PASSING))
    assert (code, err) == (0, "")
    assert modded.checks_before == 1
    assert out.index("Checking the mod files with ck3-tiger...") < out.index("PASSED")
    assert "1 remark (error: 1)" in out and "1 new" not in out
    assert "tiger --mod mod/my_mod.mod --save-baseline tiger-record.json" in out
    report = _report("gold")
    section = report[report.index("## Mod files checked by ck3-tiger") :]
    assert section.index("] made-up: ") < section.index("## Game errors during loading")


def test_one_check_for_each_mod_and_its_own_report(modded, tiger):
    tiger.answers(remarks={"other.mod": [remark("elsewhere")]})
    both = PASSING.replace('"mod/my_mod.mod"', '"mod/other.mod"')
    none = PASSING.replace('mods = ["mod/my_mod.mod"]\n', "")
    files = [_write("a", PASSING), _write("b", both), _write("c", PASSING), _write("d", none)]
    assert _run(*files)[0] == 0
    assert [Path(call["args"][-1]).name for call in tiger.checks] == ["my_mod.mod", "other.mod"]
    assert "elsewhere" not in _report("a") and "elsewhere" in _report("b")
    assert "ck3-tiger" not in _report("d")


def test_without_ck3_tiger_the_game_starts(launcher):
    code, out, err = _run(_write("gold", PASSING))
    assert (code, err, len(launcher.launches)) == (0, "", 1)
    (line,) = [line for line in out.splitlines() if "ck3-tiger" in line]
    assert "https://github.com/amtep/tiger/releases" in line and "--no-tiger" in line
    assert "ck3-tiger" not in _report("gold")


def test_no_mod_and_no_tiger_say_nothing(modded, tiger):
    none = PASSING.replace('mods = ["mod/my_mod.mod"]\n', "")
    assert "tiger" not in _run(_write("none", none))[1]
    assert "tiger" not in _run(_write("gold", PASSING), tiger=False)[1]
    assert "OK" in _run(_write("gold", PASSING), check_only=True)[1]
    assert tiger.checks == [] and len(modded.launches) == 2


@pytest.mark.parametrize("plan", [{"exit": 1}, {"raw": "?"}])
def test_a_failed_check_does_not_stop_the_game(modded, tiger, plan):
    tiger.answers(**plan)
    code, out, _ = _run(_write("gold", PASSING))
    assert (code, len(modded.launches)) == (0, 1)
    assert "not checked" in out and "not checked" in _report("gold")


@pytest.mark.parametrize("problem", ["variable", "game", "surprise"])
def test_a_check_that_cannot_start_does_not_stop_the_game(modded, monkeypatch, problem):
    if problem == "variable":
        monkeypatch.setenv("PUPPETKING_TIGER", "ck3-tiger")
    elif problem == "game":
        sys.modules["puppetking.game"].find_exe = lambda: Path("nowhere/binaries/ck3.exe")
    else:
        monkeypatch.setattr(tiger_mod, "check_mods", lambda *a, **k: 1 / 0)
    code, out, _ = _run(_write("gold", PASSING))
    assert (code, len(modded.launches)) == (0, 1)
    assert out.count("WARNING: Not checked by ck3-tiger") == 1


def test_only_the_new_remarks_with_a_record(modded, tiger):
    tiger.answers(remarks={"my_mod.mod": [remark("late", "warning")]})
    record = _save_record("mod/my_mod.mod")
    code, out, _ = _run(_write("gold", PASSING), tiger_baseline=record, tiger_stop=True)
    assert code == 0 and "1 new remark (warning: 1)" in out and "--save-baseline" not in out


def test_a_new_error_does_not_stop_by_default(modded, tiger):
    tiger.answers(remarks={"my_mod.mod": [remark()]})
    record = _save_record("mod/my_mod.mod")
    assert _run(_write("gold", PASSING), tiger_baseline=record)[0] == 0


@pytest.mark.parametrize(
    ("reason", "message"),
    [
        ("error", "mod/my_mod.mod has 1 new remark"),
        ("fatal", "mod/my_mod.mod has 1 new remark"),
        ("unknown mod", "mod/my_mod.mod is not in the record"),
        ("failure", "mod/my_mod.mod was not checked"),
        ("missing", "ck3-tiger not found"),
    ],
)
def test_reasons_to_stop(modded, tiger, monkeypatch, tmp_path, reason, message):
    record = _save_record("mod/other.mod" if reason == "unknown mod" else "mod/my_mod.mod")
    if reason in ("error", "fatal"):
        tiger.answers(remarks={"my_mod.mod": [remark("bad", reason)]})
    elif reason == "failure":
        tiger.answers(exit=1)
    elif reason == "missing":
        monkeypatch.delenv("PUPPETKING_TIGER")
    before = sorted((tmp_path / "user").rglob("*"))
    code, _, err = _run(_write("gold", PASSING), tiger_baseline=record, tiger_stop=True)
    assert code == cli.EXIT_INVALID
    assert message in err and err.endswith("The game was not launched.\n")
    assert modded.launches == [] and sorted((tmp_path / "user").rglob("*")) == before


@pytest.mark.parametrize(
    ("options", "message"),
    [
        ({"tiger_stop": True}, "--tiger-stop needs --tiger-baseline"),
        ({"tiger_stop": True, "tiger_baseline": "r", "tiger": False}, "cannot be used together"),
        ({"tiger_baseline": "missing.json"}, "cannot read the record missing.json"),
    ],
)
def test_refused_tiger_options(modded, tiger, options, message):
    code, _, err = _run(_write("gold", PASSING), **options)
    assert code == cli.EXIT_INVALID and message in err
    assert modded.launches == [] and tiger.checks == []


def test_ctrl_c_during_the_check_launches_nothing(modded, monkeypatch):
    def interrupted(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(tiger_mod, "_call", interrupted)
    with pytest.raises(KeyboardInterrupt):
        _run(_write("gold", PASSING))
    assert modded.launches == []
