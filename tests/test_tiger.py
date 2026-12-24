"""``python -m puppetking tiger``, with a small fake program instead of ck3-tiger."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import time
from pathlib import Path

import pytest
from fake_tiger import remark

from puppetking import __main__ as main_mod
from puppetking import game
from puppetking import tiger as tiger_mod

MOD = "mod/mon été 1.mod"


@pytest.fixture
def player(tmp_path, monkeypatch) -> Path:
    player = tmp_path / "Jane é Doe" / "CK3"
    for name in ("mon été 1", "two"):
        (player / "mod" / name).mkdir(parents=True)
        (player / "mod" / f"{name}.mod").write_text(
            f'name="Mod {name}"\npath="mod/{name}"\n', encoding="utf-8"
        )
    ck3 = tmp_path / "ck3"
    (ck3 / "game").mkdir(parents=True)
    (ck3 / "launcher").mkdir()
    (ck3 / "launcher" / "launcher-settings.json").write_text(
        '{"rawVersion": "v1.21.2"}', encoding="utf-8"
    )
    temporary = tmp_path / "temporary"
    temporary.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temporary))
    monkeypatch.setattr(game, "find_user_dir", lambda: player)
    monkeypatch.setattr(game, "find_exe", lambda: ck3 / "binaries" / "ck3.exe")
    monkeypatch.chdir(tmp_path)
    yield player
    assert list(temporary.iterdir()) == []


@pytest.fixture
def check(player, capsys):
    def run(*args: str, mods: tuple[str, ...] = (MOD,)) -> tuple[int, str, str]:
        named = [part for name in mods for part in ("--mod", name)]
        code = main_mod.main(["tiger", *named, *args])
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    return run


# --- Finding the program


def test_found_in_path(check, tiger, monkeypatch, tmp_path):
    program = tiger.program
    if os.name == "nt":
        program = program.rename(program.with_suffix(".exe"))
    monkeypatch.delenv("PUPPETKING_TIGER")
    monkeypatch.setenv("PATH", os.pathsep.join([str(tmp_path / "none"), str(program.parent)]))
    assert check()[0] == 0
    assert len(tiger.checks) == 1


@pytest.mark.parametrize("path", ["", ".", os.pathsep])
def test_never_the_current_folder(check, tiger, monkeypatch, path):
    (tiger.program.parent / "ck3-tiger.exe").write_text("", encoding="utf-8")
    monkeypatch.delenv("PUPPETKING_TIGER")
    monkeypatch.setenv("PATH", path)
    monkeypatch.chdir(tiger.program.parent)
    code, _, err = check()
    assert code == 2
    assert "https://github.com/amtep/tiger/releases" in err and "PUPPETKING_TIGER" in err
    assert tiger.checks == []


@pytest.mark.parametrize(
    ("name", "message"),
    [
        ("missing.exe", "does not exist"),
        ("", "names a folder"),
        ("run.bat", "batch file"),
        ("ck3-tiger-auto.exe", "give ck3-tiger instead"),
    ],
)
def test_wrong_variable(check, tmp_path, monkeypatch, name, message):
    folder = tmp_path / "wrong"
    folder.mkdir()
    for file in ("run.bat", "ck3-tiger-auto.exe"):
        (folder / file).write_text("", encoding="utf-8")
    monkeypatch.setenv("PUPPETKING_TIGER", str(folder / name))
    code, _, err = check()
    assert code == 2 and message in err and "PUPPETKING_TIGER" in err


def test_relative_variable(check, monkeypatch):
    monkeypatch.setenv("PUPPETKING_TIGER", "ck3-tiger.exe")
    code, _, err = check()
    assert code == 2 and "must be a full path" in err


# --- Running it


def test_the_call(check, tiger, player, tmp_path):
    code, out, err = check()
    assert (code, err) == (0, "")
    assert "Mod mon été 1 (mod/mon été 1.mod): no remark" in out
    assert "ck3-tiger 1.21.0, with CK3 1.21.2" in out and "can be wrong" in out
    assert "some remarks may be wrong" not in out
    (call,) = tiger.checks
    ck3 = str(tmp_path / "ck3")
    assert call["args"] == ["--json", "--game", ck3, "--paradox", str(player), str(player / MOD)]


def test_another_user_folder(check, tiger, tmp_path):
    other = tmp_path / "other"
    (other / "mod" / "x").mkdir(parents=True)
    (other / "mod" / "x.mod").write_text('path="mod/x"', encoding="utf-8")
    assert check("--user-dir", "other", mods=("mod/x.mod",))[0] == 0
    assert tiger.checks[0]["args"][4:] == [str(other), str(other / "mod" / "x.mod")]
    code, _, err = check("--user-dir", "nowhere")
    assert code == 2 and "user folder not found" in err


def test_missing_descriptor_and_missing_folder(check, tiger, player):
    code, _, err = check(mods=(MOD, "mod/none.mod"))
    assert code == 2 and "mod/none.mod" in err
    (player / "mod" / "lost.mod").write_text('path="mod/lost"', encoding="utf-8")
    code, _, err = check(mods=("mod/lost.mod",))
    assert code == 2 and "is not a directory" in err
    assert tiger.checks == []


@pytest.mark.parametrize(
    ("name", "content", "message"),
    [
        ("descriptor.mod", 'path="mod/two"', "Rename"),
        ("x.mod", 'path="mod/two"\npath="mod/lost"', "several path"),
        ("x.mod", 'path="mod/two"\ntags={ "a" } path=mod/lost', "several path"),
    ],
)
def test_never_the_whole_user_folder(check, tiger, player, name, content, message):
    """ck3-tiger would find no mod folder there, and check the folder above it."""
    (player / "mod" / name).write_text(content, encoding="utf-8")
    code, _, err = check(mods=(f"mod/{name}",))
    assert code == 2 and message in err
    with pytest.raises(tiger_mod.ModDescriptorError):
        tiger_mod.read_checked_mod(player, f"mod/{name}")
    result = tiger_mod.check_mods(tiger.program, player, [f"mod/{name}"])
    assert message in result.mods[0].problem
    assert tiger.checks == []


def test_a_path_in_a_name_or_a_comment_is_not_another_path(check, tiger, player):
    (player / "mod" / "x.mod").write_text(
        'name="the path = mine"\npath="mod/two" # path="mod/lost"\nreplace_path="history"\n',
        encoding="utf-8",
    )
    assert check(mods=("mod/x.mod",))[0] == 0


def test_the_mod_folder_in_another_case(check, tiger, player):
    if not (player / "Mod").exists():
        (player / "Mod").symlink_to(player / "mod")
    assert check(mods=("Mod/two.mod",))[0] == 0
    assert tiger.checks[0]["args"][-1] == str(player / "mod" / "two.mod")


def test_game_not_found(check, tiger, monkeypatch, tmp_path):
    monkeypatch.setattr(game, "find_exe", lambda: tmp_path / "no" / "binaries" / "ck3.exe")
    code, _, err = check()
    assert code == 2 and "set CK3_EXE" in err


def test_remarks_the_most_severe_first(check, tiger):
    found = [
        remark("small", "tips"),
        remark("odd", "catastrophe", surprise=1),
        remark("nowhere", "warning", locations=[]),
        remark("no-line", "error", place={"linenr": None, "line": None}),
        remark("crash", "fatal", message="two\nlines \x1b[31m"),
    ]
    tiger.answers(remarks={"mon été 1.mod": found})
    code, out, _ = check()
    assert code == 0
    assert "5 remarks (catastrophe: 1, fatal: 1, error: 1, warning: 1, tips: 1)" in out
    keys = ["odd", "crash", "no-line", "nowhere", "small"]
    places = [out.index(f"] {key}: ") for key in keys]
    assert places == sorted(places)
    assert "  [fatal, strong] crash: two lines ?[31m\n      events/a.txt line 3\n" in out
    assert "no-line: made-up message about no-line\n      events/a.txt\n" in out
    assert "Jane Doe" not in out and "Made-up note" not in out


def test_long_list_is_cut_after_20_for_all_the_mods(check, tiger):
    small = [remark(f"small-{n}", "tips") for n in range(25)]
    tiger.answers(remarks={"mon été 1.mod": small, "two.mod": [remark("big")]})
    out = check(mods=(MOD, "mod/two.mod"))[1]
    assert out.count("  [") == 20 and "] big: " in out
    assert out.endswith("\n... and 6 more.\n")
    out = check("--all", mods=("mod/two.mod", MOD, "mod/two.mod"))[1]
    assert out.index("two.mod") < out.index(MOD) and len(tiger.checks) == 4
    assert out.count("  [") == 26 and "more." not in out


@pytest.mark.parametrize(
    ("plan", "message"),
    [
        ({"exit": 1, "stderr": "note\nError: no \u00e9\n\n"}, "exit code 1: Error: no é"),
        ({"exit": 2, "stderr": ""}, "exit code 2\n"),
        ({"exit": 1, "raw": "[]"}, "exit code 1"),
        ({"raw": ""}, "expected JSON"),
        ({"raw": "[{"}, "expected JSON"),
        ({"raw": "{}"}, "expected JSON"),
        ({"raw": "[1]"}, "expected JSON"),
        ({"raw": '["text"]'}, "expected JSON"),
        ({"raw": '[{"severity": "error"}]'}, "expected JSON"),
        ({"raw": json.dumps([remark(locations=None)])}, "expected JSON"),
        ({"raw": json.dumps([remark(message=None)])}, "expected JSON"),
        ({"raw": "[" * 200_000}, "expected JSON"),
        ({"raw": "\xff"}, "expected JSON"),
    ],
)
def test_failures(check, tiger, plan, message):
    tiger.answers(**plan)
    code, out, err = check("--save-baseline", "record.json")
    assert code == 2
    assert message in out and "not checked" in out
    assert "no record was saved" in err and not Path("record.json").exists()


def test_a_failed_mod_does_not_stop_the_others(check, tiger, monkeypatch):
    ask = tiger_mod._ask

    def fails_first(program, game_dir, user_dir, descriptor, known, timeout):
        if descriptor == MOD:
            raise tiger_mod.TigerError("made-up failure")
        return ask(program, game_dir, user_dir, descriptor, known, timeout)

    monkeypatch.setattr(tiger_mod, "_ask", fails_first)
    code, out, _ = check("--save-baseline", "record.json", mods=(MOD, "mod/two.mod"))
    assert code == 2 and "not checked, made-up failure" in out
    assert "Mod two (mod/two.mod): no remark" in out
    assert not Path("record.json").exists()


@pytest.fixture
def processes(monkeypatch) -> list[subprocess.Popen]:
    started = []
    popen = subprocess.Popen

    def start(*args, **kwargs):
        started.append(popen(*args, **kwargs))
        return started[-1]

    monkeypatch.setattr(tiger_mod.subprocess, "Popen", start)
    return started


@pytest.mark.parametrize("limit", ["0.01", "0.5"])
def test_time_limit_stops_the_program(check, tiger, processes, limit):
    tiger.answers(sleep=60)
    started = time.monotonic()
    code, out, _ = check("--timeout", limit)
    assert code == 2 and f"gave no answer after {limit} s" in out
    assert time.monotonic() - started < 30
    assert all(process.poll() is not None for process in processes)


def test_ctrl_c_stops_the_program(check, tiger, processes, monkeypatch, player):
    check("--save-baseline", "record.json")
    tiger.answers(sleep=60, remarks={"mon été 1.mod": [remark()]})
    check_time = tiger_mod.time.monotonic

    def interrupted():
        if len(tiger.checks) > 1:  # the second check is running
            raise KeyboardInterrupt
        return check_time()

    monkeypatch.setattr(tiger_mod.time, "monotonic", interrupted)
    code, _, err = check("--baseline", "record.json")
    monkeypatch.undo()
    assert (code, err) == (130, "Stopped.\n")
    assert all(process.poll() is not None for process in processes)


def test_a_large_answer_is_read_whole(check, tiger):
    many = [remark(f"key-{n}", message="x" * 1000) for n in range(1000)]
    tiger.answers(remarks={"mon été 1.mod": many}, stderr="y" * 300_000)
    code, out, _ = check()
    assert code == 0 and "1000 remarks" in out


def test_not_a_program(check, tmp_path, monkeypatch):
    file = tmp_path / "ck3-tiger.txt"
    file.write_text("hello", encoding="utf-8")
    monkeypatch.setenv("PUPPETKING_TIGER", str(file))
    code, out, _ = check()
    assert code == 2 and "could not be started" in out


@pytest.mark.parametrize(
    ("version", "note"),
    [("1.19.3", "ck3-tiger is version 1.19.3 and CK3 is 1.21.2"), ("", "of ck3-tiger could not")],
)
def test_versions(check, tiger, version, note):
    tiger.answers(version=version)
    code, out, _ = check()
    assert code == 0 and note in out and "some remarks may be wrong" in out


def test_version_of_the_game_unknown(check, tiger, tmp_path):
    (tmp_path / "ck3" / "launcher" / "launcher-settings.json").unlink()
    out = check()[1]
    assert "The version of CK3 could not be read: some remarks may be wrong" in out


# --- The record


def test_only_new_remarks(check, tiger):
    old = remark("old")
    tiger.answers(remarks={"mon été 1.mod": [old]})
    code, out, _ = check("--save-baseline", "folder/record.json")
    assert code == 0 and "Record saved: folder/record.json" in out
    code, out, _ = check("--baseline", "folder/record.json")
    assert code == 0 and "(mod/mon été 1.mod): no new remark" in out
    call = tiger.checks[-1]
    assert not Path(call["suppress"]).exists()
    assert not call["content"].startswith("\ufeff")
    assert json.loads(call["content"]) == [
        {
            "key": "old",
            "message": "made-up message about old",
            "locations": [{"path": "events/a.txt", "line": "  word = é", "tag": None}],
        }
    ]

    tiger.answers(remarks={"mon été 1.mod": [old, remark("small", "warning")]})
    code, out, _ = check("--baseline", "folder/record.json")
    assert code == 0 and "1 new remark (warning: 1)" in out and "] old: " not in out
    for severity in ("error", "fatal"):
        tiger.answers(remarks={"mon été 1.mod": [old, remark("new", severity)]})
        assert check("--baseline", "folder/record.json")[0] == 1


def test_the_record_keeps_the_mods_apart(check, tiger):
    same = [remark("same")]
    tiger.answers(remarks={"mon été 1.mod": same, "two.mod": []})
    check("--save-baseline", "record.json", mods=(MOD, "mod/two.mod"))
    tiger.answers(remarks={"mon été 1.mod": same, "two.mod": same})
    code, out, _ = check("--baseline", "record.json", mods=(MOD, "mod\\two.mod"))
    assert code == 1
    assert "(mod/mon été 1.mod): no new remark" in out and "two.mod): 1 new remark" in out


def test_a_mod_that_is_not_in_the_record(check, tiger):
    check("--save-baseline", "record.json")
    tiger.answers(remarks={"two.mod": [remark()]})
    code, out, _ = check("--baseline", "record.json", mods=("mod/two.mod",))
    assert code == 0
    assert "1 remark (error: 1)\n  This mod is not in the record" in out
    assert tiger.checks[-1]["suppress"] is None


def test_the_record_has_no_full_path_and_no_line_number(check, tiger):
    tiger.answers(remarks={"mon été 1.mod": [remark()]})
    check("--save-baseline", "record.json")
    content = Path("record.json").read_bytes()
    assert not content.startswith(b"\xef\xbb\xbf")
    assert b"fullpath" not in content and b"Jane" not in content and b"linenr" not in content


def test_a_record_is_not_replaced_by_mistake(check, tiger):
    Path("record.json").write_text("mine", encoding="utf-8")
    code, _, err = check("--save-baseline", "record.json")
    assert code == 2 and "--overwrite" in err
    assert Path("record.json").read_text(encoding="utf-8") == "mine" and tiger.checks == []
    assert check("--save-baseline", "record.json", "--overwrite")[0] == 0
    assert check("--baseline", "record.json")[0] == 0


@pytest.mark.parametrize(
    "content",
    [
        None,
        "",
        "[]",
        '{"format": 1, "errors": []}',
        '{"format": 2, "kind": "ck3-tiger remarks", "mods": {}}',
        '{"format": 1, "kind": "ck3-tiger remarks", "mods": []}',
        '{"format": 1, "kind": "ck3-tiger remarks", "mods": {"mod/x.mod": 1}}',
        '{"format": 1, "kind": "ck3-tiger remarks", "mods": {"mod/x.mod": [{"key": "a"}]}}',
    ],
)
def test_a_record_that_cannot_be_read(check, tiger, content):
    if content is not None:
        Path("record.json").write_text(content, encoding="utf-8")
    code, _, err = check("--baseline", "record.json")
    assert code == 2 and "record.json" in err
    assert tiger.checks == []


def test_a_record_saved_by_an_editor_with_a_bom(check, tiger):
    check("--save-baseline", "record.json")
    text = Path("record.json").read_text(encoding="utf-8")
    Path("record.json").write_text(text, encoding="utf-8-sig")
    assert check("--baseline", "record.json")[0] == 0


def test_a_record_made_with_other_versions(check, tiger):
    tiger.answers(version="1.21.9")
    check("--save-baseline", "record.json")
    tiger.answers(version="1.21.0")
    out = check("--baseline", "record.json")[1]
    assert "The record was made with ck3-tiger 1.21.9, this is 1.21.0" in out
    data = json.loads(Path("record.json").read_text(encoding="utf-8"))
    data["tiger_version"] = "\x1b[31m1.0"
    Path("record.json").write_text(json.dumps(data), encoding="utf-8")
    assert "\x1b" not in check("--baseline", "record.json")[1]


def test_a_record_that_cannot_be_written(check, tiger):
    Path("file").write_text("", encoding="utf-8")
    code, _, err = check("--save-baseline", "file/record.json")
    assert code == 2 and "cannot write the record" in err


def test_refused_options(check, capsys):
    for wrong in (
        ["--baseline", "a", "--save-baseline", "b"],
        ["--baseline", ""],
        ["--timeout", "0"],
    ):
        with pytest.raises(SystemExit) as stopped:
            check(*wrong)
        assert stopped.value.code == 2


def test_a_very_long_number_is_not_a_slow_version():
    start = time.perf_counter()
    assert tiger_mod._VERSION_RE.search("1" * 40_000) is None  # took more than 10 s
    assert time.perf_counter() - start < 2
    assert tiger_mod._VERSION_RE.search("ck3-tiger 1.19.0")[0] == "1.19.0"
