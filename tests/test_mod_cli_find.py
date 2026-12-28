"""Offline unit tests for ``python -m puppetking find-mod`` (the game is replaced)."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from puppetking import __main__ as main_mod
from puppetking import game, load_check, mod_trials
from puppetking.guardian import Report
from puppetking.mod_search import SearchResult, Trial
from puppetking.mod_trials import Journal, TrialResult, describe_result, fewest_launches_left, judge

NAMES = [f"m{i}" for i in range(8)]
OUTPUT = Path("puppetking-results/find-mod")
ERROR = '[10:00:0%d][E][x.cpp:1]: Error: "Bad thing" in file: "common/a.txt" near line: %d'


def _result(**changes) -> load_check.LoadCheckResult:
    values = {
        "exit_code": 0,
        "duration": 60.0,
        "history_done": True,
        "missing_mods": [],
        "errors": [],
        "report": Report(),
    }
    return load_check.LoadCheckResult(**(values | changes))


class Loader:
    """Stands for ``load_separately``: the game crashes with all the mods of ``cause``."""

    def __init__(self, *cause: str):
        self.cause = {f"mod/{name}.mod" for name in cause}
        self.lists: list[list[str]] = []
        self.stop_at: int | None = None
        self.stop_with: BaseException = KeyboardInterrupt()
        self.bad = {"exit_code": 3, "history_done": False}

    def __call__(self, run_dir, *, player_dir, mods, disabled_dlcs, timeout, wait):
        if len(self.lists) == self.stop_at:
            self.stop_at = None
            raise self.stop_with
        names = [mod.descriptor for mod in mods]
        self.lists.append(names)
        Path(run_dir).mkdir(parents=True)
        return _result(**(self.bad if self.cause <= set(names) else {}))


@pytest.fixture
def player(tmp_path, monkeypatch) -> Path:
    player = tmp_path / "player"
    for name in NAMES:
        (player / "mod" / name).mkdir(parents=True)
        (player / "mod" / name / "file.txt").write_text("x", encoding="utf-8")
        (player / "mod" / f"{name}.mod").write_text(
            f'name="Mod {name}"\npath="mod/{name}"\n', encoding="utf-8"
        )
    playset = {"enabled_mods": [f"mod/{name}.mod" for name in NAMES], "disabled_dlcs": []}
    (player / "dlc_load.json").write_text(json.dumps(playset), encoding="utf-8")
    exe = tmp_path / "ck3.exe"
    exe.write_text("", encoding="utf-8")
    monkeypatch.setattr(game, "find_user_dir", lambda: player)
    monkeypatch.setattr(game, "find_exe", lambda: exe)
    monkeypatch.chdir(tmp_path)
    return player


def _use(monkeypatch, loader: Loader) -> Loader:
    monkeypatch.setattr(mod_trials, "load_separately", loader)
    return loader


def _run(capsys, *argv: str) -> tuple[int, str, str]:
    code = main_mod.main(["find-mod", *argv])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_finds_one_mod(player, monkeypatch, capsys):
    before = {p: p.read_bytes() for p in player.rglob("*") if p.is_file()}
    loader = _use(monkeypatch, Loader("m5"))
    code, out, _ = _run(capsys)

    assert code == 0
    assert loader.lists[0] == [f"mod/{name}.mod" for name in NAMES]
    assert loader.lists[1] == []
    assert "Launch 1: 8 mods, the full list (at best 6 launches left)" in out
    assert "Launch 2: 0 mods, no mod (at best 5 launches left, 5 min or more)" in out
    assert "problem (the game stopped before the end (exit code 3))" in out
    assert "The problem happens with this mod alone (seen twice):\n  - Mod m5 (mod/m5.mod)" in out
    assert "It does not happen with the rest of the list." in out
    assert "not whose fault it is" in out
    saved = (OUTPUT / "find-mod-result.txt").read_text(encoding="utf-8")
    assert saved.strip() in out
    assert {p: p.read_bytes() for p in player.rglob("*") if p.is_file()} == before


def test_finds_two_mods_and_says_that_another_cause_is_left(player, monkeypatch, capsys):
    loader = _use(monkeypatch, Loader("m1", "m6"))
    code, out, _ = _run(capsys)
    assert code == 0
    assert "these 2 mods loaded together" in out

    class Two(Loader):
        def __call__(self, run_dir, *, mods, **kwargs):
            self.cause = {"mod/m7.mod"} if "mod/m7.mod" in [m.descriptor for m in mods] else {"m"}
            result = super().__call__(run_dir, mods=mods, **kwargs)
            alone = "mod/m2.mod" in self.lists[-1]
            return _result(**self.bad) if alone else result

    loader = _use(monkeypatch, Two())
    _, out, _ = _run(capsys)
    assert "at least one other cause is left" in out
    _, out, _ = _run(capsys, "--without", "mod/m2.mod")
    assert "Mod m7 (mod/m7.mod)" in out
    assert all("mod/m2.mod" not in names for names in loader.lists[-3:])


@pytest.mark.parametrize(
    ("stop_with", "expected"),
    [
        (KeyboardInterrupt(), 130),
        (game.PilotError("CK3 is running"), 2),
        (game.GameBusy("CK3 is in use"), 3),
    ],
)
def test_goes_on_after_an_interruption(player, monkeypatch, capsys, stop_with, expected):
    whole = _use(monkeypatch, Loader("m1", "m6"))
    _run(capsys, "--output", "whole")

    loader = _use(monkeypatch, Loader("m1", "m6"))
    loader.stop_at, loader.stop_with = 5, stop_with
    code, _, err = _run(capsys)
    assert code == expected
    if code == 130:
        assert "Run the same command to go on." in err
    with open(OUTPUT / "find-mod.jsonl", "ab") as f:
        f.write(b'{"type": "trial", "mods": ["cut')

    code, out, _ = _run(capsys)
    assert code == 0
    assert "Going on with the search" in out
    assert "Already done: 8 mods, problem" in out
    assert loader.lists == whole.lists
    lines = (OUTPUT / "find-mod.jsonl").read_text(encoding="utf-8").splitlines()
    assert json.loads(lines[-1]) == {
        "type": "result",
        "status": "found",
        "mods": ["mod/m1.mod", "mod/m6.mod"],
    }


def test_a_changed_mod_starts_a_new_search(player, monkeypatch, capsys):
    loader = _use(monkeypatch, Loader("m1"))
    loader.stop_at = 4
    _run(capsys)
    (player / "mod" / "m1" / "file.txt").write_text("fixed", encoding="utf-8")
    loader = _use(monkeypatch, Loader("nothing"))
    code, out, _ = _run(capsys)
    assert code == 1
    assert "The earlier one is kept in" in out
    assert "No problem with the full list" in out
    assert (OUTPUT / "find-mod.1.jsonl").is_file()


def test_a_finished_search_is_not_used_again(player, monkeypatch, capsys):
    loader = _use(monkeypatch, Loader("m1"))
    _run(capsys)
    first = len(loader.lists)
    _run(capsys)
    assert len(loader.lists) == 2 * first
    _run(capsys)
    assert (OUTPUT / "find-mod.2.jsonl").is_file()


def test_timeout_is_not_a_crash(player, monkeypatch, capsys):
    loader = _use(monkeypatch, Loader("m1"))
    loader.stop_at, loader.stop_with = 0, load_check.LoadTimeout("late")
    code, out, _ = _run(capsys, "--timeout", "5")
    assert code == 1
    assert "no answer (still loading after 5 s)" in out
    assert "The search cannot start, no clear answer with the full list" in out


def test_search_for_an_error(player, monkeypatch, capsys):
    loader = _use(monkeypatch, Loader("m3"))
    loader.bad = {"errors": ["[10:00:01][E][x.cpp:1]: Other", ERROR % (1, 7)]}
    code, out, _ = _run(capsys, "--error", 'BAD thing" in file: "common/a.txt" near line: 9')
    assert code == 0
    assert "Looking for this error with 8 mods" in out
    assert "Mod m3" in out


def test_kept_mod_and_needed_mod(player, monkeypatch, capsys):
    with open(player / "mod" / "m4.mod", "a", encoding="utf-8") as f:
        f.write('dependencies={ "Mod m2" "Mod gone" }\n')
    loader = _use(monkeypatch, Loader("m4"))
    code, out, err = _run(capsys, "--always-load", "mod/m0.mod")
    assert code == 0
    assert "Mod m4 asks for 'Mod gone', which is not in the mod list" in err
    assert "Mod m0 (mod/m0.mod) [--always-load]" in out
    assert "Mod m2 (mod/m2.mod)" in out
    assert loader.lists[1] == ["mod/m0.mod"]


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (("--always-load", "mod/none.mod"), "not in the list"),
        (("--without", "mod/none.mod"), "not in the list"),
        (("--error", "[10:00:00] "), "needs a text"),
        (("--output", "player/mod"), "cannot be inside"),
    ],
)
def test_wrong_options(player, monkeypatch, capsys, argv, message):
    loader = _use(monkeypatch, Loader())
    code, _, err = _run(capsys, *argv)
    assert (code, loader.lists) == (2, [])
    assert message in err


def test_empty_mod_list(player, monkeypatch, capsys):
    (player / "dlc_load.json").unlink()
    code, _, err = _run(capsys)
    assert code == 2
    assert "no mod to test" in err


@pytest.mark.parametrize(
    ("changes", "error", "outcome"),
    [
        ({}, None, "good"),
        ({"exit_code": 1}, None, "bad"),
        ({"history_done": False}, None, "bad"),
        ({"history_done": False, "missing_mods": ["m"]}, None, "bad"),
        ({"missing_mods": ["m"]}, None, "unknown"),
        ({"log_written": False, "exit_code": 1}, None, "unknown"),
        ({}, "Bad thing", "good"),
        ({"exit_code": 1}, "Bad thing", "unknown"),
        ({"missing_mods": ["m"]}, "Bad thing", "unknown"),
        ({"errors": [ERROR % (1, 2)], "exit_code": 1}, "Bad thing", "bad"),
        ({"errors": [ERROR % (1, 2)]}, ERROR % (5, 9), "bad"),
    ],
)
def test_judge(changes, error, outcome):
    assert judge(_result(**changes), error)[0] == outcome


def test_unknown_trial_is_tried_again_with_another_time_limit(tmp_path):
    journal = Journal(tmp_path, {"mods": []})
    journal.open()
    trial = Trial(("a",), "search", 1)
    journal.add_trial({"purpose": "search", "mods": ["a"], "outcome": "unknown", "timeout": 5})
    again = Journal(tmp_path, {"mods": []})
    again.open()
    assert again.find(trial, 5) is not None
    assert again.find(trial, 9) is None
    assert again.find(Trial(("a",), "confirm", 1), 5) is None


def test_damaged_journal_is_set_aside(tmp_path):
    (tmp_path / "find-mod.jsonl").write_bytes(b"\xff\xfe not a journal\n[1]\n")
    journal = Journal(tmp_path, {"mods": []})
    journal.open()
    assert journal.trials == []
    assert (tmp_path / "find-mod.1.jsonl").is_file()


def test_estimate_of_the_launches_left():
    assert fewest_launches_left(Trial((), "all", 8)) == 6
    assert fewest_launches_left(Trial((), "all", 1)) == 3
    assert fewest_launches_left(Trial((), "confirm", 1)) == 1


def _text(result: SearchResult, **answers: TrialResult) -> str:
    results = [(Trial((), purpose, 1), answer) for purpose, answer in answers.items()]
    return "\n".join(
        describe_result(result, names={"a": "Mod A"}, problem="a crash", results=results)
    )


def test_result_sentences():
    crash = TrialResult("bad", "crash", exit_code=3, folder="004")
    good = TrialResult("good", "no problem", exit_code=0, folder="005")
    late = TrialResult("unknown", "still loading after 5 s", folder="006")

    text = _text(SearchResult("without-mods", stopped_by="none"))
    assert "also happens without any mod" in text
    text = _text(SearchResult("unclear", stopped_by="none"), none=late)
    assert "without any mod: still loading after 5 s (logs in 006)" in text
    text = _text(SearchResult("not-confirmed", ("a",)), confirm=good)
    assert "No sure answer" in text and "seen twice" not in text
    assert "but not when tried again" in text
    assert "Do not draw a conclusion" in text
    text = _text(SearchResult("not-confirmed", ("a",)), confirm=late)
    assert "but no clear answer when tried again: still loading after 5 s" in text
    text = _text(SearchResult("found", ("a",), False, "unknown"), others=late)
    assert "a smaller group may be enough" in text
    assert "With the rest of the list, no clear answer: still loading after 5 s" in text
    other = TrialResult("bad", "crash", exit_code=9)
    text = _text(SearchResult("found", ("a",), True), all=crash, confirm=other)
    assert "3 with the full list, 9 with this group" in text


def test_fingerprint_follows_the_files(player):
    from puppetking.separate_load import read_mod

    mod = read_mod(player, "mod/m1.mod")
    first = mod_trials.mod_fingerprint(player, mod)
    assert mod_trials.mod_fingerprint(player, mod) == first
    path = player / "mod" / "m1" / "file.txt"
    os.utime(path, ns=(1, 1))
    second = mod_trials.mod_fingerprint(player, mod)
    path.rename(path.with_name("other.txt"))
    assert len({first, second, mod_trials.mod_fingerprint(player, mod)}) == 3


def test_search_run_from_inside_a_mod_folder_goes_on(player, monkeypatch, capsys, tmp_path):
    mine = tmp_path / "dev" / "mine"
    (mine / "common").mkdir(parents=True)
    (mine / "common" / "a.txt").write_text("x", encoding="utf-8")
    (player / "mod" / "mine.mod").write_text(
        f'name="Mine"\npath="{mine.as_posix()}"\n', encoding="utf-8"
    )
    monkeypatch.chdir(mine)

    loader = _use(monkeypatch, Loader("mine"))
    loader.stop_at = 2
    args = ("--mod", "mod/m1.mod", "--mod", "mod/mine.mod")
    assert _run(capsys, *args)[0] == 130
    code, out, _ = _run(capsys, *args)
    assert code == 0
    assert "Going on with the search" in out
    assert not (mine / "puppetking-results" / "find-mod" / "find-mod.1.jsonl").exists()


def test_changed_settings_start_a_new_search(player, monkeypatch, capsys):
    (player / "pdx_settings.txt").write_text("language=l_english", encoding="utf-8")
    loader = _use(monkeypatch, Loader("m1"))
    loader.stop_at = 3
    _run(capsys)
    (player / "pdx_settings.txt").write_text("language=l_french", encoding="utf-8")
    _use(monkeypatch, Loader("m1"))
    code, out, err = _run(capsys)
    assert code == 0
    assert "The earlier one is kept in" in out
    assert "pdx_settings.txt" not in err + out


def test_result_names_what_differs_from_the_player(player, monkeypatch, capsys):
    playset = json.loads((player / "dlc_load.json").read_text(encoding="utf-8"))
    playset["enabled_mods"].append("mod/lost.mod")
    (player / "dlc_load.json").write_text(json.dumps(playset), encoding="utf-8")
    _use(monkeypatch, Loader("m5"))
    code, out, err = _run(capsys)
    assert code == 0
    assert "warning: pdx_settings.txt was not found" in err
    saved = (OUTPUT / "find-mod-result.txt").read_text(encoding="utf-8")
    assert "with these differences:" in saved
    assert "default settings, such as the language" in saved
    assert "1 mod of your list could not be read and was never loaded: mod/lost.mod" in saved
