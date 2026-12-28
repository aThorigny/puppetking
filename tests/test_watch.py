"""``python -m puppetking watch`` with a fake game and a mod in a temporary folder."""

from __future__ import annotations

import io
import re
import sys
import types
from pathlib import Path

import pytest
from refresh_fakes import EFFECT, EVENT, FILES, make_mod, write_file
from scenario_fakes import FakeGame, fixture_save

import puppetking.watch_cli as cli
from puppetking.__main__ import main
from puppetking.guardian import Report
from puppetking.mod_refresh import ModFiles
from puppetking.user_folder import UserFolderError, choose_user_folder

SCENARIO = """\
name = "Gold event"
save = "start"
mods = ["mod/my_mod.mod"]
[[step]]
run = "effect add_gold = 100"
[[step]]
save = "after"
expect = [
  { character = "player", field = "gold", equals = 215.5 },
  { no_mod_errors = true },
]
"""
TRAIT = "common/traits/my_traits.txt"


def reading_error(file: str) -> str:
    return f'[10:00:00][E][x.cpp:1]: Error: "Unknown effect: BAD, near line: 3" in file: "{file}"'


class Refused(Exception):
    def __init__(self, refusal: str) -> None:
        super().__init__(f"mouse refused ({refusal})")
        self.refusal = refusal


class WatchedGame(FakeGame):
    """Uses the changed files at once, and writes an error for a file that holds ``BAD``."""

    def __init__(self, bench: Bench, output: Path, mods) -> None:
        super().__init__(output, user_dir=bench.user)
        self.bench = bench
        self._mod_files = ModFiles(bench.user, mods, skip=[output])
        self.code: int | None = None
        self.process = types.SimpleNamespace(poll=lambda: self.code)
        self.mouse = types.SimpleNamespace(wait_until_free=self._wait_until_free)
        self.closed = 0
        self._error_probe = types.SimpleNamespace(flush=lambda timeout: None)
        self.read_files(bench.launch_scan())

    def read_files(self, files: list[str]) -> list[str]:
        folder = self.bench.folder
        found = [
            reading_error(file)
            for file in files
            if (folder / file).is_file() and "BAD" in (folder / file).read_text(encoding="utf-8")
        ]
        second = len(self.log) % 60  # never the same time
        found += [f"[10:00:{second:02d}]{remark}" for remark in self.bench.remarks if files]
        self.log += found
        return found

    def refresh_mods(self):
        self._act("refresh")
        files = self._mod_files
        scan = files.scan()
        sorted_out = {key: files.sort_out(key, scan) for key in files.changed(scan)}
        errors = self.read_files([key.file for key in sorted_out])
        files.settle(scan, sorted_out, (0, len(self.log)))
        return files.result(sorted_out, errors)

    def run(self, command: str, **kwargs) -> None:
        super().run(command, **kwargs)
        for action in self.bench.during_run[:1]:
            self.bench.during_run.pop(0)
            action()

    def reload(self, **kwargs) -> None:
        self.calls.append(("reload",))
        if self.bench.reload_errors:
            error = self.bench.reload_errors.pop(0)
            if error is not None:
                raise error
        for action in self.bench.during_reload[:1]:
            self.bench.during_reload.pop(0)
            action()
        self.gold = 115.5

    def _wait_until_free(self, timeout, idle, *, stop):
        self.calls.append(("mouse", idle))
        answer = self.bench.mouse_answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer and not stop()

    def close(self) -> Report:
        self.closed += 1
        if self.bench.close_errors:
            raise self.bench.close_errors.pop(0)
        return Report()


class GameBusy(RuntimeError):
    pass


class Bench:
    """What happens while the command waits: one action each time it sleeps, then Ctrl+C."""

    def __init__(self, tmp_path: Path, monkeypatch) -> None:
        self.user = tmp_path / "user"
        self.folder = make_mod(self.user)
        for name in ("start", "other"):
            save = self.user / "save games" / f"{name}.ck3"
            save.parent.mkdir(exist_ok=True)
            save.write_bytes(fixture_save())
        self.file = tmp_path / "gold.ck3test.toml"
        write_file(self.file, SCENARIO)
        self.results = tmp_path / "puppetking-results" / "gold"
        self.games: list[WatchedGame] = []
        self.launches: list[dict] = []
        self.launch_error: Exception | None = None
        self.actions: list = []
        self.during_run: list = []
        self.during_reload: list = []
        self.during_launch: list = []
        self.reload_errors: list = []
        self.mouse_answers: list = []
        self.close_errors: list = []
        self.remarks: list[str] = []  # written each time that the game reads any file
        self.enters = 0
        self.now = 1000.0
        monkeypatch.setattr(cli.time, "monotonic", lambda: self.now)
        monkeypatch.setattr(cli.time, "sleep", self.sleep)

    def sleep(self, seconds: float) -> None:
        self.now += seconds
        if not self.actions:
            raise KeyboardInterrupt
        action = self.actions.pop(0)
        if action is not None:
            action()

    def launch_scan(self) -> list[str]:
        return [path.relative_to(self.folder).as_posix() for path in self.folder.rglob("*.txt")]

    def launch(self, save, *, output, ai, mods, options, user_dir, console_scancode,
               wait):
        self.launches.append({"save": save, "ai": ai, "mods": mods, "options": options,
                              "user_dir": user_dir, "console_scancode": console_scancode,
                              "wait": wait})
        if self.launch_error is not None:
            raise self.launch_error
        self.games.append(WatchedGame(self, output, mods))
        for action in self.during_launch[:1]:
            self.during_launch.pop(0)
            action()
        self.games[-1]._mod_files.loaded()
        return self.games[-1]

    def change(self, file: str = EVENT, text: str = "# changed\n") -> None:
        write_file(self.folder / file, FILES.get(file, "") + text)

    def write(self, source: str) -> None:
        write_file(self.file, source)

    def then(self, *actions, rest: int = 6) -> None:
        """Add actions, each one followed by enough quiet time for a run."""
        for action in actions:
            self.actions += [action, *[None] * rest]

    def pressed(self):
        self.enters += 1
        return types.SimpleNamespace(pressed=lambda wait: self.sleep(wait) or True)

    def watch(self, **options) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        code = cli.watch(self.file, out=out, err=err, enter=self.pressed, **options)
        assert [game.closed for game in self.games] == [1] * len(self.games)
        return code, out.getvalue(), err.getvalue()


@pytest.fixture
def bench(tmp_path, monkeypatch) -> Bench:
    made = Bench(tmp_path, monkeypatch)
    module = types.ModuleType("puppetking.game")
    module.Game = made
    module.PilotError = UserFolderError
    module.GameBusy = GameBusy
    module.launch_user_dir = lambda wanted, options: choose_user_folder(
        wanted, options, find=lambda: made.user, default=lambda: made.user
    )
    monkeypatch.setitem(sys.modules, "puppetking.game", module)
    monkeypatch.setattr(cli, "missing_screen_modules", list)
    monkeypatch.setattr(cli, "game_files", lambda: None)
    monkeypatch.chdir(tmp_path)
    return made


def runs(text: str) -> list[str]:
    return re.findall(r"^(?:PASSED|FAILED) .*$", text, re.M)


def calls(game: WatchedGame) -> list[str]:
    return [call[0] for call in game.calls if call[0] in ("refresh", "reload", "save", "mouse")]


def test_a_change_runs_the_scenario_again_in_the_same_game(bench):
    bench.then(bench.change)
    code, out, err = bench.watch(options=["-debug_mode"], console_scancode=0x2B)
    assert (code, err) == (0, "")
    assert bench.launches == [
        {
            "save": "start",
            "ai": False,
            "mods": ("mod/my_mod.mod",),
            "options": ("-debug_mode",),
            "user_dir": None,
            "console_scancode": 0x2B,
            "wait": 3600.0,
        }
    ]
    assert runs(out) == ["PASSED Gold event (run 1)", "PASSED Gold event (run 2)"]
    # No reload before the first run; the files first, then the save.
    assert calls(bench.games[0]) == ["refresh", "save", "refresh", "reload", "save"]
    assert "the mouse is borrowed for a moment" in out.splitlines()[0]
    assert f"Read again by the game: {EVENT}" in out
    assert re.search(r"^Result [\d.]+ s after the change\.$", out, re.M)
    assert out.endswith("putting your files back...\nStopped.\n")


def test_each_run_has_its_own_saves_and_report(bench):
    bench.then(bench.change)
    bench.watch()
    bench.games.clear()
    bench.watch()  # another day, same folder
    files = bench.results.rglob("*.*")
    names = sorted(path.relative_to(bench.results).as_posix() for path in files)
    assert names == [
        "gold_r001_after.ck3",
        "gold_r002_after.ck3",
        "gold_r003_after.ck3",
        "run-001/report.md",
        "run-002/report.md",
        "run-003/report.md",
    ]
    report = (bench.results / "run-002/report.md").read_text(encoding="utf-8")
    assert "Results: 1 passed, 0 failed" in report
    assert report.count("`effect add_gold = 100`") == 1  # not those of the first run
    assert "your files come back when watch ends" in report


def test_quick_changes_in_a_row_give_one_run(bench):
    bench.actions = [lambda n=n: bench.change(EVENT, "#" * n + "\n") for n in range(1, 8)]
    bench.then(None)
    _code, out, _err = bench.watch()
    assert len(runs(out)) == 2


def test_changes_during_a_run_give_one_more_run(bench):
    bench.during_run = [lambda: (bench.change(EVENT), bench.change(EFFECT))]
    bench.then(None, rest=20)
    _code, out, _err = bench.watch()
    assert len(runs(out)) == 2
    assert f"Changed: {EFFECT} (the game reads such files again, but does not write" in out


def test_files_of_editors_and_git_run_nothing(bench):
    bench.then(
        lambda: write_file(bench.folder / ".git/index", "x"),
        lambda: write_file(bench.folder / ".vscode/settings.json", "x"),
        lambda: write_file(bench.folder / "events/my_events.txt~", "x"),
    )
    _code, out, _err = bench.watch()
    assert len(runs(out)) == 1


def test_a_changed_scenario(bench):
    bench.then(lambda: bench.write(SCENARIO.replace("equals = 215.5", "equals = 1")))
    _code, out, _err = bench.watch()
    assert [line.split()[0] for line in runs(out)] == ["PASSED", "FAILED"]
    assert calls(bench.games[0]) == ["refresh", "save", "refresh", "reload", "save"]


def test_a_mistake_in_the_scenario_keeps_the_game_open(bench):
    bench.then(
        lambda: bench.write(SCENARIO.replace("run =", "rum =")),
        bench.change,  # waits for a scenario that can be run
        lambda: bench.write(SCENARIO),
    )
    _code, out, err = bench.watch()
    assert len(bench.games) == 1
    assert err.count('unknown key "rum"') == 1
    assert out.count("The game stays open. Correct the scenario file and save it.") == 1
    assert len(runs(out)) == 2
    assert f"Read again by the game: {EVENT}" in out


@pytest.mark.parametrize(
    ("old", "new", "what"),
    [
        ('save = "start"', 'save = "other"', "the starting save"),
        ('save = "start"', 'save = "start"\nai = true', "ai"),
        ('["mod/my_mod.mod"]', '["mod/my_mod.mod", "mod/second.mod"]', "the list of mods"),
    ],
)
def test_another_setting_of_the_scenario_needs_a_launch(bench, old, new, what):
    make_mod(bench.user, "second", {EVENT: "namespace = second\n"})
    bench.then(lambda: bench.write(SCENARIO.replace(old, new, 1)))
    _code, out, _err = bench.watch(restart=True)
    assert f"  gold.ck3test.toml: {what} changed, which needs a new launch" in out
    assert len(bench.launches) == 2
    assert bench.launches[0] != bench.launches[1]
    assert len(runs(out)) == 2


@pytest.mark.parametrize("restart", [True, False])
def test_a_file_that_needs_a_restart(bench, restart):
    bench.then(lambda: bench.change("events/new.txt"))
    _code, out, _err = bench.watch(restart=restart)
    assert "The game must be launched again:\n  events/new.txt: new since the launch\n" in out
    assert len(bench.games) == 2
    assert bench.enters == (0 if restart else 1)
    assert ("Press Enter" in out) is not restart
    assert calls(bench.games[0]) == ["refresh", "save", "refresh"]  # no result on the old files
    assert calls(bench.games[1]) == ["refresh", "save"]


def test_a_kind_of_file_not_measured_needs_a_restart(bench):
    bench.then(lambda: bench.change(TRAIT))
    _code, out, _err = bench.watch(restart=True)
    assert f"  {TRAIT}: nobody measured if the game reads such a file again" in out
    assert len(bench.games) == 2


def test_waiting_for_enter_ends_with_the_game(bench):
    def close_game():
        bench.games[0].code = 0

    bench.pressed = lambda: types.SimpleNamespace(pressed=lambda wait: bench.sleep(wait))
    bench.then(lambda: bench.change(TRAIT), close_game)
    code, out, _err = bench.watch()
    assert code == 0
    assert out.endswith("Stopped: the game was closed.\n")
    assert len(bench.games) == 1


def test_without_a_keyboard_enter_is_not_waited_for(monkeypatch):
    monkeypatch.setattr(cli.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(cli.sys, "stdin", io.StringIO(""))
    with pytest.raises(cli._End, match="add --restart"):
        cli._Enter().pressed(5)
    monkeypatch.setattr(cli.sys, "stdin", io.StringIO("\n"))
    assert cli._Enter().pressed(5)


def test_files_that_the_game_did_not_read_need_a_restart(bench):
    def change():
        bench.games[0].fail_on["refresh"] = TimeoutError("debug.log is silent")
        bench.change()

    bench.then(change)
    _code, out, _err = bench.watch(restart=True)
    assert "The game must be launched again:\n  debug.log is silent\n" in out
    assert len(bench.games) == 2


def test_a_missing_bracket_runs_nothing_until_it_is_corrected(bench):
    bench.then(
        lambda: write_file(bench.folder / EVENT, FILES[EVENT].rstrip()[:-1]),
        lambda: bench.change(EFFECT),
        lambda: write_file(bench.folder / EVENT, FILES[EVENT]),
    )
    _code, out, _err = bench.watch()
    assert out.count(f"MISTAKE in {EVENT}: line 2: '{{' never closed") == 2
    assert len(runs(out)) == 2
    assert len(bench.games) == 1


def broken(file: str = EVENT) -> str:
    return FILES[file].rstrip()[:-1]


def test_a_missing_bracket_is_not_forgotten_by_a_new_launch(bench):
    def two_files():
        write_file(bench.folder / EVENT, broken())
        write_file(bench.folder / "events/new.txt", "namespace = new\n")

    bench.then(two_files, lambda: write_file(bench.folder / EVENT, FILES[EVENT]))
    _code, out, _err = bench.watch(restart=True)
    assert len(bench.games) == 2
    assert calls(bench.games[1])[:2] == ["refresh", "refresh"]  # no run before the correction
    assert out.count(f"MISTAKE in {EVENT}") == 1
    assert [line.split()[0] for line in runs(out)] == ["PASSED", "PASSED"]


def test_a_missing_bracket_saved_while_the_game_is_launched_again(bench):
    bench.then(
        lambda: (
            bench.during_launch.append(lambda: None),
            bench.change(TRAIT),
        ),
    )
    real = WatchedGame.close

    def close(game):  # the user goes on while the game closes
        if len(bench.games) == 1:
            write_file(bench.folder / EVENT, broken())
        return real(game)

    bench_close = pytest.MonkeyPatch()
    with bench_close.context() as patch:
        patch.setattr(WatchedGame, "close", close)
        _code, out, _err = bench.watch(restart=True)
    assert f"MISTAKE in {EVENT}" in out
    assert len(runs(out)) == 1


def test_a_missing_bracket_from_before_the_watch_is_shown(bench):
    write_file(bench.folder / EVENT, broken())
    bench.then(lambda: bench.change(EFFECT))
    _code, out, _err = bench.watch()
    assert out.count(f"WARNING: {EVENT}: line 2: '{{' never closed") == 1
    assert len(runs(out)) == 2
    for number in (1, 2):
        report = (bench.results / f"run-00{number}/report.md").read_text(encoding="utf-8")
        assert "never closed" in report


def test_a_file_saved_during_the_reload_is_looked_at_before_the_run(bench):
    bench.during_reload = [lambda: write_file(bench.folder / EVENT, broken())]
    bench.then(lambda: bench.change(EFFECT), lambda: write_file(bench.folder / EVENT, FILES[EVENT]))
    _code, out, _err = bench.watch()
    assert calls(bench.games[0]) == [
        "refresh", "save", "refresh", "reload", "refresh", "refresh", "save"
    ]
    assert "Files were saved meanwhile" in out
    assert out.count(f"MISTAKE in {EVENT}") == 1
    assert len(runs(out)) == 2


def test_a_temporary_file_during_the_reload_does_not_stop_the_run(bench):
    new = bench.folder / "events/4913"  # what vim makes and deletes
    bench.during_reload = [lambda: (write_file(new, "x"), bench.actions.insert(0, new.unlink))]
    bench.then(lambda: bench.change(EFFECT), rest=10)
    _code, out, _err = bench.watch()
    assert len(runs(out)) == 2
    assert len(bench.games) == 1


def test_a_result_that_mixes_two_versions_is_said(bench):
    bench.during_run = [bench.change]
    bench.then(None, rest=20)
    _code, out, _err = bench.watch()
    assert out.count("it may mix two versions. Do not trust this result.") == 1
    assert len(runs(out)) == 2
    report = (bench.results / "run-001/report.md").read_text(encoding="utf-8")
    assert "it may mix two versions" in report


def test_a_file_changed_while_the_game_starts(bench):
    bench.during_launch = [lambda: bench.change(EFFECT)]
    _code, out, _err = bench.watch(restart=True)
    assert f"  {EFFECT}: changed while the game was starting" in out
    assert len(bench.games) == 2
    assert len(runs(out)) == 1


def test_an_error_holds_until_its_file_is_corrected(bench):
    bench.then(
        lambda: bench.change(EVENT, "# BAD\n"),
        lambda: bench.change(EFFECT),  # the game does not write the error again
        lambda: bench.change(EVENT, "# good\n"),
    )
    _code, out, _err = bench.watch()
    assert [line.split()[0] for line in runs(out)] == ["PASSED", "FAILED", "FAILED", "PASSED"]
    assert out.count("The game wrote 1 error(s) while reading them:") == 1


def test_a_remark_about_the_whole_mod_is_shown_once(bench):
    """Measured: the game writes it again each time it reads a script, without a file."""
    remark = "[E][jomini_effect.cpp:1181]: Variable '{}' is used but is never set."
    bench.remarks = [remark.format("old_1")]

    def new_remark():
        bench.remarks.append(remark.format("old_2"))
        bench.change(EVENT, "# again\n")

    bench.then(bench.change, new_remark, lambda: bench.change(EFFECT))
    _code, out, _err = bench.watch()
    assert len(runs(out)) == 4
    assert (out.count("'old_1' is used"), out.count("'old_2' is used")) == (0, 1)
    report = (bench.results / "run-004/report.md").read_text(encoding="utf-8")
    assert (report.count("'old_1' is used"), report.count("'old_2' is used")) == (1, 1)


def test_a_remark_that_was_gone_and_comes_back_is_shown_again(bench):
    remark = "[E][jomini_effect.cpp:1181]: Variable 'gone' is used but is never set."

    def change(remarks, file=EVENT):
        bench.remarks = remarks
        bench.change(file)

    bench.then(
        lambda: change([remark]),
        lambda: change([remark], EFFECT),
        lambda: change([]),
        lambda: change([remark]),
    )
    _code, out, _err = bench.watch()
    assert len(runs(out)) == 5
    assert out.count("'gone' is used") == 2
    report = (bench.results / "run-005/report.md").read_text(encoding="utf-8")
    assert report.count("'gone' is used") == 1


def test_an_error_of_the_launch_holds_too(bench):
    bench.change(EVENT, "# BAD\n")
    bench.then(lambda: bench.change(EFFECT), lambda: bench.change(EVENT, "# good\n"))
    _code, out, _err = bench.watch()
    assert [line.split()[0] for line in runs(out)] == ["FAILED", "FAILED", "PASSED"]


def test_an_error_of_a_script_that_does_not_come_back(bench):
    line = f"[10:00:01][E][x.cpp:1]: Script location: file: {EVENT} line: 3 (my.1)"
    bench.during_run = [lambda: bench.games[0].log.append(line)]
    bench.then(bench.change, bench.change)
    _code, out, _err = bench.watch()
    assert runs(out)[0].startswith("FAILED")
    assert runs(out)[1].startswith("PASSED")
    assert out.count("1 error(s) of the last run were not written this time:") == 1


def test_the_mouse_in_use_is_waited_for(bench):
    bench.reload_errors = [Refused("in use"), Refused("in use"), None]
    bench.mouse_answers = [True, True]
    bench.then(bench.change)
    _code, out, _err = bench.watch()
    assert calls(bench.games[0])[2:] == [
        "refresh", "reload", "mouse", "reload", "mouse", "reload", "save"
    ]
    assert out.count("The mouse is in use.") == 1
    assert len(runs(out)) == 2


def test_the_mouse_in_use_for_too_long_ends_the_watch(bench):
    bench.reload_errors = [Refused("in use")]
    bench.mouse_answers = [False]
    bench.then(bench.change)
    code, out, _err = bench.watch()
    assert code == 0
    assert out.endswith("Stopped: the mouse was in use for 30 min 0 s.\n")


@pytest.mark.parametrize("during_wait", [True, False])
def test_pause_skips_a_run(bench, during_wait):
    bench.reload_errors = [Refused("in use" if during_wait else "pause")]
    bench.mouse_answers = [Refused("pause")]
    bench.then(bench.change, lambda: bench.change(EVENT, "# more\n"))
    _code, out, _err = bench.watch()
    assert out.count("Pause was pressed: nothing was run.") == 1
    assert len(runs(out)) == 2
    assert len(bench.games) == 1


def test_a_failed_reload_shows_no_result(bench):
    bench.reload_errors = [RuntimeError("Load was not found")]
    bench.then(bench.change)
    _code, out, _err = bench.watch(restart=True)
    assert "  the starting save was not reloaded: Load was not found" in out
    assert calls(bench.games[0]) == ["refresh", "save", "refresh", "reload"]
    assert len(bench.games) == 2
    assert len(runs(out)) == 2


def test_pause_after_the_click_on_load_is_a_failed_reload(bench):
    def change():
        bench.games[0].date = None  # what reload does once Load was clicked
        bench.change()

    bench.reload_errors = [Refused("pause")]
    bench.then(change)
    _code, out, _err = bench.watch(restart=True)
    assert "the starting save was not reloaded" in out
    assert len(bench.games) == 2


def test_it_ends_when_the_game_is_closed(bench):
    def close_game():
        bench.games[0].code = 0

    bench.then(close_game)
    code, out, _err = bench.watch()
    assert code == 0
    assert out.endswith("Stopped: the game was closed.\n")


def test_a_game_that_crashes_during_a_run(bench):
    def crash():
        bench.games[0].code = 1
        bench.games[0].fail_on["save"] = RuntimeError("game process exited (code 1)")

    bench.during_run = [crash]
    _code, out, _err = bench.watch()
    assert runs(out) == ["FAILED Gold event (run 1)"]
    assert out.endswith("Stopped: the game was closed.\n")


def test_it_ends_after_30_minutes_without_a_change(bench):
    bench.actions = [None] * 1000 + [bench.change] + [None] * 5000
    code, out, _err = bench.watch()
    assert code == 0
    assert out.endswith("Stopped: no change for 30 min 0 s.\n")
    assert len(runs(out)) == 2
    assert 1000 + 500 + 1800 <= bench.now < 1000 + 500 + 1800 + 10


def test_ctrl_c_twice_still_restores_the_files(bench):
    bench.close_errors = [KeyboardInterrupt()]
    out = io.StringIO()
    assert cli.watch(bench.file, out=out, err=out, enter=bench.pressed) == 0
    assert bench.games[0].closed == 2


def test_a_game_that_does_not_close_is_a_failure(bench):
    bench.close_errors = [RuntimeError("game did not exit")]
    code, out, _err = bench.watch()
    assert code == 1
    assert "WARNING: game did not exit" in out


def test_a_game_that_does_not_start(bench):
    bench.launch_error = RuntimeError("no window")
    code, out, _err = bench.watch()
    assert code == 1
    assert out.endswith("Stopped: the game did not start: no window.\n")


def test_a_game_still_in_use_has_its_own_exit_code(bench):
    bench.launch_error = GameBusy("not free after 60 min")
    code, out, _err = bench.watch()
    assert code == 3
    assert out.endswith("Stopped: the game did not start: not free after 60 min.\n")


@pytest.mark.parametrize(
    ("source", "message"),
    [
        (SCENARIO.replace("run =", "rum ="), 'unknown key "rum"'),
        (SCENARIO.replace("my_mod.mod", "none.mod"), "mod mod/none.mod not found"),
        (SCENARIO.replace('mods = ["mod/my_mod.mod"]\n', "").replace(
            "  { no_mod_errors = true },\n", ""), "watch needs a mod"),
        (SCENARIO.replace('"start"', '"none"'), 'starting save "none" not found'),
    ],
)
def test_nothing_is_launched_when_the_scenario_is_refused(bench, source, message):
    bench.write(source)
    code, _out, err = bench.watch()
    assert code == 2
    assert message in err
    assert err.endswith("The game was not launched.\n")
    assert bench.launches == []


def test_the_screen_extra_is_needed(bench, monkeypatch):
    monkeypatch.setattr(cli, "missing_screen_modules", lambda: ["winocr"])
    code, _out, err = bench.watch()
    assert code == 2
    assert 'winocr: pip install "puppetking[screen]"' in err
    assert bench.launches == []


def test_a_changed_run_file_runs_the_scenario_again(bench):
    file = bench.user / "run" / "gold.txt"
    write_file(file, "add_gold = 100\n")
    bench.write(SCENARIO.replace("effect add_gold = 100", "run gold.txt"))
    bench.then(lambda: write_file(file, "add_gold = 200\n"))
    _code, out, _err = bench.watch()
    assert len(runs(out)) == 2


def test_command_line(monkeypatch, tmp_path):
    asked = {}
    monkeypatch.setattr(cli, "watch", lambda file, **options: asked.update(options, file=file) or 0)
    line = ["watch", "a.ck3test.toml", "--restart", "--output", "o", "--option=-x"]
    line += ["--save", "s", "--user-dir", str(tmp_path), "--console-scancode", "0x2B"]
    line += ["--wait", "1.5"]
    assert main(line) == 0
    assert asked == {
        "file": "a.ck3test.toml",
        "restart": True,
        "output": "o",
        "options": ["-x"],
        "save": "s",
        "user_dir": str(tmp_path),
        "console_scancode": 0x2B,
        "wait": 90.0,
    }
