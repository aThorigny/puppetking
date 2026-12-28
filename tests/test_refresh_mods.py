"""``Game.refresh_mods`` with a fake game that reads the files of the mod again."""

from __future__ import annotations

import os
import re
import time

import pytest
from refresh_fakes import (
    EFFECT,
    EVENT,
    FILES,
    ON_ACTION,
    TEXT,
    WINDOW,
    ReadingGame,
    make_mod,
    write_file,
)

from puppetking.debug_log import LogSilent
from puppetking.game import PilotError
from puppetking.mod_refresh import ModFiles, bracket_problem
from puppetking.mods import mod_errors, named_file

UNKNOWN_EFFECT = (
    '[E][pdx_persistent_reader.cpp:216]: Error: "Unknown effect: nothing, near line: 3" '
    'in file: "{file}" near line: 3'
)


@pytest.fixture
def game(tmp_path, monkeypatch) -> ReadingGame:
    make_mod(tmp_path / "ck3")
    return ReadingGame(tmp_path, monkeypatch)


def change(game: ReadingGame, file: str, text: str = "# changed\n") -> None:
    write_file(game.folder / file, FILES.get(file, "") + text)


def names(files) -> list[str]:
    return [item.file for item in files]


def lists(found) -> dict[str, list[str]]:
    groups = ("used", "unconfirmed", "needs_restart", "not_known", "mistakes")
    return {name: names(getattr(found, name)) for name in groups if getattr(found, name)}


def test_nothing_changed(game):
    found = game.refresh_mods()
    assert (lists(found), found.errors, found.ready) == ({}, [], True)
    assert game.typed == []


@pytest.mark.parametrize("file", [EVENT, ON_ACTION, TEXT, WINDOW])
def test_a_file_that_the_game_says_it_read(game, file):
    change(game, file)
    found = game.refresh_mods()
    assert lists(found) == {"used": [file]}
    assert found.ready
    assert found.used[0].mod == "mod/my_mod.mod"
    assert lists(game.refresh_mods()) == {}  # already said


@pytest.mark.parametrize("folder", ["scripted_effects", "scripted_triggers", "decisions"])
def test_a_file_read_without_a_word_is_not_called_used(game, folder):
    file = next(name for name in FILES if folder in name)
    change(game, file)
    before = game.now
    found = game.refresh_mods()
    assert lists(found) == {"unconfirmed": [file]}
    assert found.ready
    assert game.now - before >= 8  # more than the longest time measured
    assert lists(game.refresh_mods()) == {}


def test_all_kinds_at_once(game):
    for file in FILES:
        change(game, file)
    found = game.refresh_mods()
    assert lists(found) == {
        "used": [ON_ACTION, EVENT, WINDOW, TEXT],
        "unconfirmed": [
            "common/decisions/my_decisions.txt",
            EFFECT,
            "common/scripted_triggers/my_triggers.txt",
        ],
        "needs_restart": ["descriptor.mod"],
        "not_known": ["common/traits/my_traits.txt"],
    }
    assert not found.ready


def test_a_kind_not_measured_stays_not_known_until_a_restart(game):
    file = "common/traits/my_traits.txt"
    before = (game.folder / file).stat()
    change(game, file)
    assert lists(game.refresh_mods()) == {"not_known": [file]}
    write_file(game.folder / file, FILES[file])
    os.utime(game.folder / file, ns=(before.st_atime_ns, before.st_mtime_ns))
    # The game may have read the version in between.
    assert lists(game.refresh_mods()) == {"not_known": [file]}


@pytest.mark.parametrize("which", ["mod/my_mod.mod", "descriptor.mod"])
def test_a_changed_descriptor_needs_a_restart(game, which):
    folder = game.user if which.startswith("mod/") else game.folder
    write_file(folder / which, 'name="Other"\npath="mod/my_mod"\n')
    found = game.refresh_mods()
    assert lists(found) == {"needs_restart": [which]}
    assert "descriptor" in str(found.needs_restart[0])


def test_new_renamed_and_deleted_files_need_a_restart(game):
    write_file(game.folder / "events/new.txt", "namespace = new\n")
    (game.folder / EFFECT).rename(game.folder / "common/scripted_effects/other.txt")
    (game.folder / ON_ACTION).unlink()
    found = game.refresh_mods()
    assert lists(found) == {
        "needs_restart": [
            ON_ACTION, EFFECT, "common/scripted_effects/other.txt", "events/new.txt"
        ]
    }
    (game.folder / "events/new.txt").unlink()  # the game may have read it
    assert "events/new.txt" in names(game.refresh_mods().needs_restart)


def test_a_file_missing_for_a_moment(game):
    """Some editors delete the file, then give its name to the new one."""
    text = (game.folder / EVENT).read_text()
    (game.folder / EVENT).unlink()
    write_file(game.folder / "events/4913", "x")

    def end_of_the_save():
        (game.folder / "events/4913").unlink()
        write_file(game.folder / EVENT, text + "# changed\n")

    game.during_wait = [end_of_the_save]
    assert lists(game.refresh_mods()) == {"used": [EVENT]}


def test_a_broken_new_file(game):
    write_file(game.folder / "events/new.txt", "namespace = new\nnew.1 = {\n")
    assert lists(game.refresh_mods()) == {"mistakes": ["events/new.txt"]}
    assert lists(game.refresh_mods()) == {"mistakes": ["events/new.txt"]}
    write_file(game.folder / "events/new.txt", "namespace = new\nnew.1 = { }\n")
    assert lists(game.refresh_mods()) == {"needs_restart": ["events/new.txt"]}


def test_a_broken_new_file_that_is_deleted(game):
    write_file(game.folder / "events/new.txt", "new.1 = {\n")
    game.refresh_mods()
    (game.folder / "events/new.txt").unlink()
    assert lists(game.refresh_mods()) == {"needs_restart": ["events/new.txt"]}


def test_a_copy_put_back_with_its_old_date(game):
    write_file(game.folder / EVENT, FILES[EVENT] + "# older\n")
    old = time.time_ns() - 3 * 24 * 3600 * 10**9
    os.utime(game.folder / EVENT, ns=(old, old))
    found = game.refresh_mods()
    assert lists(found) == {"not_known": [EVENT]}
    assert "older than the change" in found.not_known[0].reason


def test_files_changed_while_the_game_starts(game):
    for file in (EVENT, EFFECT, TEXT):
        change(game, file)
    game._mod_files.loaded()
    found = game.refresh_mods()
    assert lists(found) == {"used": [EVENT], "not_known": [EFFECT, TEXT]}
    assert "while the game was starting" in found.not_known[0].reason


def test_lines_that_come_late_leave_more_time_to_the_other_files(game):
    change(game, EVENT)
    change(game, EFFECT)
    game.deaf = {EVENT}
    late = "[jomini_eventmanager.cpp:621]: Loaded [2] events from '" + EVENT + "' "
    game.during_wait = [lambda: None] * 20 + [lambda: game.debug(late)]
    before = game.now
    assert lists(game.refresh_mods()) == {"used": [EVENT], "unconfirmed": [EFFECT]}
    assert game.now - before >= 8 + 4 + 8


def test_files_that_the_game_never_reads_are_ignored(game):
    for file in (
        ".git/index",
        ".vscode/settings.json",
        "events/.my_events.txt.swp",
        "events/my_events.txt~",
        "events/notes.md",
        "events/desktop.ini",
        "gfx/Thumbs.db",
        "tests/my_test.ck3test.toml",
        "README.md",
        "thumbnail.png",
    ):
        write_file(game.folder / file, "changed")
    assert lists(game.refresh_mods()) == {}


def test_the_output_folder_of_the_run_is_ignored(tmp_path, monkeypatch):
    folder = make_mod(tmp_path / "ck3")
    files = ModFiles(tmp_path / "ck3", ["mod/my_mod.mod"], skip=[folder / "results" / "run"])
    write_file(folder / "results/run/report.txt", "x")
    assert files.changed(files.scan()) == []


def test_without_the_line_of_the_game_it_raises(game):
    game.deaf = {EVENT}
    change(game, EVENT)
    before = game.now
    with pytest.raises(PilotError, match=rf"says that the game read {EVENT} again.*old version"):
        game.refresh_mods(timeout=20)
    assert 20 <= game.now - before < 30
    game.deaf = set()  # the file is still to be read
    (game.folder / EVENT).touch()
    assert lists(game.refresh_mods()) == {"used": [EVENT]}


def test_the_line_of_an_older_version_is_no_proof(game):
    change(game, EVENT)
    game.read_again()
    game.deaf = {EVENT}
    lines = (game.user / "logs/debug.log").read_text().splitlines()
    assert len(lines) == 1
    stamp = time.strftime("[%H:%M:%S]", time.localtime(time.time() - 5))
    (game.user / "logs/debug.log").write_text(stamp + lines[0][10:] + "\n")
    with pytest.raises(PilotError, match="no line in debug.log"):
        game.refresh_mods(timeout=10)


def test_a_log_a_little_behind_the_disk_is_still_a_proof(game):
    """The second of the line can be the one before when both clocks do not tick together."""
    second = int(time.time())
    write_file(game.folder / EVENT, FILES[EVENT] + "# changed\n")
    os.utime(game.folder / EVENT, ns=(second * 10**9, second * 10**9 + 4_000_000))
    game._read = game._times()  # its line is written here
    loaded = f"[D][jomini_eventmanager.cpp:621]: Loaded [2] events from '{EVENT}' "
    game.write_log("debug.log", loaded, at=second - 1)
    assert lists(game.refresh_mods()) == {"used": [EVENT]}


def test_the_line_of_another_file_is_no_proof(game):
    game.deaf = {EVENT}
    change(game, EVENT)
    game.debug("[jomini_eventmanager.cpp:621]: Loaded [2] events from 'events/other.txt' ")
    with pytest.raises(PilotError, match="no line in debug.log"):
        game.refresh_mods(timeout=10)


def test_a_line_written_before_the_call_is_a_proof(game):
    change(game, EVENT)
    game.read_again()  # the game reads the file as soon as it is saved
    game.deaf = {EVENT}
    assert lists(game.refresh_mods()) == {"used": [EVENT]}


def test_a_silent_debug_log_raises(game):
    game.silent = True
    change(game, EVENT)
    with pytest.raises(LogSilent, match="debug.log is silent"):
        game.refresh_mods()


def test_a_silent_debug_log_does_not_matter_for_the_other_files(game):
    game.silent = True
    change(game, EFFECT)
    assert lists(game.refresh_mods()) == {"unconfirmed": [EFFECT]}


def test_a_file_changed_again_during_the_wait(game):
    change(game, EVENT)
    game.during_wait = [
        lambda: None,
        lambda: change(game, EVENT, "# again\n"),
        lambda: None,
        lambda: change(game, EFFECT),
    ]
    found = game.refresh_mods()
    assert lists(found) == {"used": [EVENT], "unconfirmed": [EFFECT]}
    assert lists(game.refresh_mods()) == {}


def test_files_that_never_stop_changing(game):
    change(game, EVENT)
    game.during_wait = [
        lambda n=n: change(game, EVENT, "#" * n + "\n") for n in range(200)
    ]
    with pytest.raises(PilotError, match="still changing after 30 s"):
        game.refresh_mods(timeout=30)


def test_a_closed_game_raises(game):
    change(game, EVENT)
    game.process.returncode = 0
    with pytest.raises(PilotError, match="exited"):
        game.refresh_mods()


@pytest.mark.parametrize("file", [EVENT, EFFECT, WINDOW])
def test_a_missing_bracket_is_found_although_the_game_says_nothing(game, file):
    write_file(game.folder / file, FILES[file].rstrip()[:-1])
    found = game.refresh_mods()
    assert lists(found) == {"mistakes": [file]}
    assert not found.ready
    assert re.fullmatch(r"line \d+: '\{' never closed", found.mistakes[0].reason)
    assert lists(game.refresh_mods()) == {"mistakes": [file]}  # still there
    write_file(game.folder / file, FILES[file])  # back to the version of the launch
    group = "unconfirmed" if file == EFFECT else "used"
    assert lists(game.refresh_mods()) == {group: [file]}
    assert lists(game.refresh_mods()) == {}


def test_a_mistake_that_the_game_reports(game):
    line = UNKNOWN_EFFECT.format(file=EVENT)
    game.mistakes = {"nothing = yes": line}
    game.write_log("error.log", "[E][x.cpp:1]: while loading")
    game.write_log("error.log", UNKNOWN_EFFECT.format(file="events/other.txt"))
    change(game, EVENT, "my.2 = { immediate = { nothing = yes } }\n")
    found = game.refresh_mods()
    assert lists(found) == {"used": [EVENT]}
    assert [error[10:] for error in found.errors] == [line]
    game.write_log("error.log", "[E][x.cpp:1]: written by the test that follows")
    change(game, EVENT)
    assert game.refresh_mods().errors == []


def test_an_error_written_as_soon_as_the_file_is_saved(game):
    """The test that was running wrote errors too: they are not those of the files."""
    line = UNKNOWN_EFFECT.format(file=EVENT)
    game.mistakes = {"nothing = yes": line}
    change(game, EVENT, "my.2 = { immediate = { nothing = yes } }\n")
    game.read_again()
    game.write_log("error.log", "[E][x.cpp:1]: written by the test")
    found = game.refresh_mods()
    assert [error[10:] for error in found.errors] == [line]


def test_an_error_held_back_by_the_game_is_not_one_of_the_files(game):
    """The last error of the test before is only written with the next command."""
    held = "[E][x.cpp:307]: Script system error! file: events/a.txt line: 3 (a.1)"
    run = game._run

    def write_held(command, timeout=15, probe=False):
        nonlocal held
        if held:
            game.write_log("error.log", held)
            held = ""
        run(command, timeout, probe)

    game._run = write_held
    change(game, EVENT)
    assert game.refresh_mods().errors == []
    assert held == ""


def test_an_error_that_only_says_where_the_script_is(game):
    line = f"[E][x.cpp:1]: Script system error!\n  Script location: file: {EVENT} line: 3 (my.1)"
    game.mistakes = {"# changed": line}
    change(game, EVENT)
    assert [error[10:] for error in game.refresh_mods().errors] == [line]


def test_an_error_of_an_older_version_is_left_out(game):
    line = UNKNOWN_EFFECT.format(file=EVENT)
    game.write_log("error.log", line, at=time.time() - 5)
    change(game, EVENT)
    assert game.refresh_mods().errors == []


def test_a_file_replaced_by_the_editor(game):
    """Some editors write a new file and give it the name of the old one ("safe write")."""
    for file in (EVENT, EFFECT):
        new = game.folder / file
        write_file(new.with_suffix(".tmp"), FILES[file] + "# changed\n")
        os.replace(new.with_suffix(".tmp"), new)
    assert lists(game.refresh_mods()) == {"used": [EVENT], "unconfirmed": [EFFECT]}


def test_a_file_that_another_mod_replaces(tmp_path, monkeypatch):
    make_mod(tmp_path / "ck3")
    make_mod(tmp_path / "ck3", "second", {EVENT: "namespace = my\n"})
    game = ReadingGame(tmp_path, monkeypatch, ("mod/my_mod.mod", "mod/second.mod"))
    change(game, EVENT)
    found = game.refresh_mods()
    assert lists(found) == {"not_known": [EVENT]}
    assert "mod/second.mod" in found.not_known[0].reason


def test_the_mod_folder_is_only_read(game):
    change(game, EVENT)
    change(game, EFFECT)
    before = {path: path.stat().st_mtime_ns for path in game.folder.rglob("*")}
    game.refresh_mods()
    assert {path: path.stat().st_mtime_ns for path in game.folder.rglob("*")} == before


def test_a_game_without_mods(game):
    game._mod_files = None
    with pytest.raises(PilotError, match="needs a game started by Game.launch with mods"):
        game.refresh_mods()


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ('a = { b = "}" } # }\n', None),
        ("\ufeffa = { b = { } }", None),
        ("a = {\n b = {\n }\n", "line 1: '{' never closed"),
        ("a = { }\n}\n", "line 2: '}' without its '{'"),
        ('a = {\n b = "x }\n', "line 2: quote never closed"),
        ("a = @[ 1 + 2 ]\nb = { c >= 1 d ?= e }\n", None),
        ("", None),
        ('a = "\\"}" # "\r\nb = { "x\ny" }\r\n', None),
        ("a = { é = 1 } # œ {\n", None),
        ("a = {\0", "not a UTF-8 text file"),
    ],
)
def test_bracket_problem(text, problem):
    assert bracket_problem(text.encode()) == problem


def test_a_missing_bracket_reported_by_the_game_names_its_file(tmp_path):
    line = (
        "[13:44:25][E][jomini_script_argument.cpp:27]: Missing closing bracket in "
        f"{EFFECT} starting at line 1"
    )
    assert named_file(line) == EFFECT
    folder = make_mod(tmp_path)
    assert mod_errors([line], [folder]) == [line]


def test_launch_notes_the_files_before_the_game_starts(tmp_path, monkeypatch):
    from puppetking import game as game_mod

    user = tmp_path / "ck3"
    folder = make_mod(user)
    write_file(user / "save games/start.ck3", "meta_date=1066.9.15\n")
    monkeypatch.setattr(game_mod, "default_user_dir", lambda: user)
    monkeypatch.setenv("CK3_EXE", str(tmp_path / "ck3.exe"))
    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)
    noted = []
    launched = game_mod.Game.__init__

    def init(self, *args, **kwargs):
        launched(self, *args, **kwargs)
        noted.append(self)

    monkeypatch.setattr(game_mod.Game, "__init__", init)

    def start(*args, **kwargs):
        write_file(folder / EVENT, "changed while the game loads\n")
        return type("Stopped", (), {"pid": 1, "returncode": 3, "poll": lambda self: 3})()

    monkeypatch.setattr(game_mod.subprocess, "Popen", start)
    with pytest.raises(PilotError, match="exited"):
        game_mod.Game.launch("start", output=tmp_path / "out", mods=("mod/my_mod.mod",))
    files = noted[0]._mod_files
    assert [key.file for key in files.changed(files.scan())] == [EVENT]
