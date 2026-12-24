"""Files written from a recording: always valid, never silent about a doubt."""

from __future__ import annotations

import random
import re
import tokenize
from pathlib import Path

import pytest

from puppetking.recording import Entry, Loaded, Note
from puppetking.recording_file import Header, check_text, count_steps, render, suffix_of
from puppetking.scenario import ScenarioFileError, parse_scenario

TOML = Path("gold.ck3test.toml")
SCRIPT = Path("gold.py")
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]+")
HEADER = Header("gold", "MySave", "1066.9.15", version="1.0", day="2026-12-22")


def steps(items, header=HEADER):
    text = render(TOML, header, items)
    return [(step.action, step.value) for step in parse_scenario(text, TOML).steps]


def test_scenario_uses_the_actions_of_puppet_king():
    items = [
        Entry("save before"),
        Entry("run my_event.txt", reply="Executing effect"),
        Entry("tick_day 30", reply="Game ticked 30 days."),
        Entry("save after"),
    ]
    text = render(TOML, HEADER, items)
    assert steps(items) == [
        ("save", "before"),
        ("run", "run my_event.txt"),
        ("advance", 30),
        ("save", "after"),
    ]
    assert "# reply: Executing effect" in text
    assert "ticked" not in text
    assert "CHECK" not in text
    assert "from the save MySave (1066.9.15)" in text
    assert "Mouse clicks" in text
    scenario = parse_scenario(text, TOML)
    assert scenario.name == "gold (recorded)"
    assert scenario.save == "MySave" and not scenario.ai and scenario.mods == ()


def test_header_options():
    header = Header("gold", "MySave", mods=("mod/a.mod", "mod/b.mod"), ai=True)
    scenario = parse_scenario(render(TOML, header, [Entry("observe")]), TOML)
    assert scenario.mods == ("mod/a.mod", "mod/b.mod") and scenario.ai


def test_doubts_are_visible_where_they_happened():
    items = [
        Entry("a"),
        Note("something is missing"),
        Entry("b", reply="Unknown command", refused=True),
        Loaded(),
        Entry("tick_day soon"),
        Entry("c\x07\ufffd"),
    ]
    text = render(TOML, HEADER, items)
    assert count_steps(items) == (3, 5)
    assert text.count("# CHECK: ") == 5
    assert "Places to check before you rely on this test: 5" in text
    assert parse_scenario(text, TOML).name == "gold (recorded, 5 to check)"
    assert text.index('run = "a"') < text.index("something is missing") < text.index('run = "b"')
    assert "not replayed: tick_day soon" in text
    assert "reload = true" in text


def test_save_names_are_valid_and_unique():
    items = [Entry("save my save"), Entry("save my_save"), Entry("save My_Save.ck3")]
    assert steps(items) == [
        ("save", "my_save"),
        ("save", "my_save_2"),
        ("save", "My_Save_3"),
    ]
    assert "# typed: save my save" in render(TOML, HEADER, items)


def test_commands_that_a_scenario_refuses_stay_visible():
    items = [Entry("save"), Entry("run ../other.txt"), Entry("run ok.txt")]
    assert steps(items) == [("run", "run ok.txt")]
    text = render(TOML, HEADER, items)
    assert "so this command is not replayed: save\n" in text
    assert "so this command is not replayed: run ../other.txt" in text


def test_unfinished_recording_says_so():
    header = Header("gold", "MySave", finished=False)
    text = render(TOML, header, [Entry("observe")])
    assert "CHECK: this recording was not finished" in text
    assert parse_scenario(text, TOML).name == "gold (recording not finished)"


def test_python_script(monkeypatch):
    header = Header("gold", 'My"Save', mods=("mod/a.mod",), ai=True)
    items = [Entry("tick_day 3"), Note("a doubt"), Entry('effect x = "é"', reply="ok"), Loaded()]
    text = render(SCRIPT, header, items)
    check_text(SCRIPT, text)
    calls = []

    class Game:
        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return None

        def __getattr__(self, name):
            return lambda *args, **kwargs: calls.append((name, args, kwargs)) or self

    text = text.replace("from puppetking import Game", "")
    exec(compile(text, "gold.py", "exec"), {"Game": Game()})  # noqa: S102
    output = "puppetking-results/gold"
    assert calls == [
        ("launch", ('My"Save',), {"output": output, "mods": ("mod/a.mod",), "ai": True}),
        ("advance", (3,), {}),
        ("run", ('effect x = "é"',), {}),
    ]
    assert "    # CHECK: a doubt" in text and "game.reload()" in text


def test_script_without_any_action_is_valid():
    check_text(SCRIPT, render(SCRIPT, HEADER, [Entry("tick_day x")]))


def test_scenario_without_any_action_is_refused():
    with pytest.raises(ScenarioFileError):
        check_text(TOML, render(TOML, HEADER, [Entry("tick_day x")]))


def test_long_reply_is_shortened():
    text = render(TOML, HEADER, [Entry("a", reply="x" * 5000 + "\n[[step]]")])
    assert max(len(line) for line in text.splitlines()) < 300


def test_any_command_gives_a_valid_file():
    rng = random.Random(1)  # noqa: S311
    alphabet = [*"\"\\'#[]{}= \t\n\r\x00\x7f\x85\u2028é\ufffda1"]
    alphabet += ['"""', "\U0001f600", "save ", "tick_day ", "run "]
    for _ in range(3000):
        words = ["".join(rng.choices(alphabet, k=rng.randint(1, 8))) for _ in range(3)]
        items = [Entry(word, reply=word) for word in words if word.strip()]
        items += [Note(words[0]), Entry("observe")]
        for path in (TOML, SCRIPT):
            check_text(path, render(path, HEADER, items))


def _calls(text):
    calls = []

    class Game:
        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return None

        def __getattr__(self, name):
            return lambda *args, **kwargs: calls.append((name, args)) or self

    text = text.replace("from puppetking import Game", "")
    exec(compile(text, "gold.py", "exec"), {"Game": Game()})  # noqa: S102
    return calls[1:]


def test_typed_text_never_becomes_more_than_one_command():
    rng = random.Random(2)  # noqa: S311
    alphabet = [*"\"\\'#[]{}=: \t\n\r\x00\x7f\x85\u2028+-é\ufffda1", '"""', "'''", "+AAo-"]
    for _ in range(500):
        typed = ["x " + "".join(rng.choices(alphabet, k=rng.randint(1, 12))) for _ in range(3)]
        items = [Entry(command, reply=command) for command in typed]
        kept = [_CONTROL.sub(" ", command).strip() for command in typed]
        assert steps(items) == [("run", command) for command in kept]
        assert _calls(render(SCRIPT, HEADER, items)) == [("run", (command,)) for command in kept]


def test_script_encoding_cannot_be_changed_by_a_name(tmp_path):
    header = Header("x coding=utf_7", "x coding=utf_7 y", "1066.9.15")
    path = tmp_path / "gold.py"
    text = render(path, header, [Entry('x "+ACI-+AAo-import os+AAo-+ACI-"')])
    path.write_text(text, encoding="utf-8")
    with path.open("rb") as f:
        assert tokenize.detect_encoding(f.readline)[0] == "utf-8"


@pytest.mark.parametrize(
    ("name", "suffix"),
    [
        ("a.ck3test.toml", ".ck3test.toml"),
        ("a.py", ".py"),
        ("a.toml", None),
        (".ck3test.toml", None),
        (".py", None),
        ("a", None),
    ],
)
def test_suffix_of(name, suffix):
    assert suffix_of(Path(name)) == suffix


def test_a_script_keeps_the_folder_and_the_key_of_this_computer_but_a_scenario_does_not():
    header = Header("gold", "MySave", user_dir="C:/my tests/user", console_scancode=0x2B)
    script = render(Path("gold.py"), header, [Entry("observe")])
    assert "user_dir='C:/my tests/user', console_scancode=0x2b) as game:" in script
    compile(script, "gold.py", "exec")
    scenario = render(TOML, header, [Entry("observe")])
    assert "user" not in scenario.split("[[step]]")[0].split("name =")[1]
    assert "scancode" not in scenario
    usual = render(Path("gold.py"), Header("gold", "MySave"), [Entry("observe")])
    assert "scancode" not in usual and "user_dir" not in usual
