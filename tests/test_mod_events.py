"""Offline unit tests for ``python -m puppetking events``. No file comes from the game."""

from __future__ import annotations

import argparse
import io
import json
from pathlib import Path

import pytest

from puppetking import mod_events
from puppetking.mod_events import ModEvent, read_events


@pytest.fixture
def mod(tmp_path) -> Path:
    folder = tmp_path / "user" / "mod" / "my mod"
    (folder / "events").mkdir(parents=True)
    (folder.parent / "my_mod.mod").write_text(
        'name="My mod"\npath="mod/my mod"\n', encoding="utf-8"
    )
    return folder


def _write(mod: Path, text: str | bytes, name: str = "a.txt") -> None:
    path = mod / "events" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8") if isinstance(text, str) else text)


def _run(mod: Path, *options: str) -> tuple[int, str, str]:
    parser = argparse.ArgumentParser()
    mod_events.add_command(parser.add_subparsers(dest="command"))
    args = parser.parse_args(
        ["events", "--mod", "mod/my_mod.mod", "--user-dir", str(mod.parent.parent), *options]
    )
    out, err = io.StringIO(), io.StringIO()
    return mod_events.run_command(args, out, err), out.getvalue(), err.getvalue()


def test_what_is_read_of_each_event(mod):
    _write(
        mod,
        "namespace = town\n"
        "\n"
        "town.1 = {\n\ttype = letter_event\n\ttitle = town.1.t\n}\n"
        "town.2 = { hidden = yes }\n"
        "town.3 = { scope = landed_title hidden = no }\n",
    )
    assert read_events(mod).events == [
        ModEvent("town.1", "events/a.txt", 3, type="letter_event", title="town.1.t"),
        ModEvent("town.2", "events/a.txt", 7, hidden=True),
        ModEvent("town.3", "events/a.txt", 8, scope="landed_title"),
    ]


def test_comments_quotes_nested_blocks_and_byte_order_mark(mod):
    _write(
        mod,
        "\ufeff# town.8 = { }\r\n"
        'namespace = "town"\r\n'
        "town.1 = { # } not the end\r\n"
        '\tdesc = "a } and town.9 = {"\r\n'
        "\toption = {\r\n"
        "\t\ttype = letter_event hidden = yes scope = province\r\n"
        "\t\ttrigger_event = { id = town.7 days = 3 }\r\n"
        "\t}\r\n"
        "}\r\n"
        "town.2={type=court_event}\r\n",
    )
    found = read_events(mod)
    assert found.problems == []
    assert found.events == [
        ModEvent("town.1", "events/a.txt", 3),
        ModEvent("town.2", "events/a.txt", 10, type="court_event"),
    ]


def test_several_namespaces_in_one_file(mod):
    _write(mod, "namespace = a\nnamespace = b\na.1 = { }\nb.1 = { }\n")
    assert [event.id for event in read_events(mod).events] == ["a.1", "b.1"]


def test_blocks_that_are_not_events(mod):
    _write(
        mod,
        "namespace = town\n"
        "@size = 3\n"
        "@town.4 = 5\n"
        "scripted_trigger town_ok = { always = yes }\n"
        "scripted_effect town.5 = { immediate = { } }\n"
        "scripted_effect\n\ttown.6 = { }\n"
        "helper = { add_gold = 1 }\n"
        "town.1 = { }\n",
    )
    found = read_events(mod)
    assert [event.id for event in found.events] == ["town.1"]
    assert found.problems == []


def test_same_identifier_twice(mod):
    _write(mod, "town.1 = { }\ntown.2 = { }\n")
    _write(mod, "\ntown.1 = { }\n", "more/b.txt")
    code, out, _ = _run(mod)
    assert code == 0
    assert "Defined more than once:\n  town.1  events/a.txt:1, events/more/b.txt:2\n" in out


@pytest.mark.parametrize(
    ("written", "shown"),
    [
        ("my event.1", "my event.1"),
        ('"my event.1"', "my event.1"),
        ("town.1;quit", "town.1;quit"),
        ("town.1a", "town.1a"),
        ("town.", "town."),
        ("town.1.2", "town.1.2"),
        ("töwn.1", "töwn.1"),
        ("town.\u0661", "town.\u0661"),  # a digit, but not one of 0 to 9
        ("town1", "town1"),
        ('"town.1\nquit"', "town.1\nquit"),
    ],
)
def test_unusable_identifiers(mod, written, shown):
    _write(mod, f"namespace = town\n{written} = {{ type = character_event }}\ntown.2 = {{ }}\n")
    events = read_events(mod).events
    assert [(event.id, event.usable) for event in events] == [(shown, False), ("town.2", True)]
    code, out, _ = _run(mod)
    assert code == 0
    assert "Unusable" in out and "events/a.txt:2" in out
    assert "town.1\nquit" not in out


def test_a_file_cut_in_the_middle(mod):
    _write(mod, "town.1 = { }\ntown.2 = {\n\toption = {\n\t\tname = x\n\t}\n")
    _write(mod, "town.3 = { }\n", "b.txt")
    found = read_events(mod)
    assert [event.id for event in found.events] == ["town.1", "town.3"]
    assert [(p.file, p.message) for p in found.problems] == [
        ("events/a.txt", "line 2: '{' never closed")
    ]
    code, out, err = _run(mod)
    assert code == 1
    assert "2 events." in out
    assert "warning: events/a.txt: line 2" in err


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("town.1 = { }\n}\n", "line 2: '}' without its '{'"),
        ('town.1 = { }\nx = "abc\n', "line 2: quote never closed"),
        ("town.1 = { }\nx =", "line 2: nothing after '='"),
        ("town.1 = { }\nx = = 3", "line 2: unexpected '=' after '='"),
        ("town.1 = { }\n= 3", "line 2: unexpected '='"),
    ],
)
def test_other_mistakes_keep_the_events_before_them(mod, text, message):
    _write(mod, text)
    found = read_events(mod)
    assert [event.id for event in found.events] == ["town.1"]
    assert [problem.message for problem in found.problems] == [message]


def test_a_file_that_cannot_be_opened(mod, monkeypatch):
    _write(mod, "town.1 = { }\n")
    _write(mod, "town.2 = { }\n", "b.txt")
    read_bytes = Path.read_bytes

    def refuse(path):
        if path.name == "a.txt":
            raise PermissionError(13, "Permission denied", str(path))
        return read_bytes(path)

    monkeypatch.setattr(Path, "read_bytes", refuse)
    found = read_events(mod)
    assert [event.id for event in found.events] == ["town.2"]
    assert [(p.file, p.message) for p in found.problems] == [("events/a.txt", "Permission denied")]


def test_a_file_in_another_encoding_is_named(mod):
    _write(mod, "town.1 = { }\n".encode("utf-16"))
    _write(mod, "town.2 = { }\n", "b.txt")
    found = read_events(mod)
    assert [event.id for event in found.events] == ["town.2"]
    assert [(p.file, p.message) for p in found.problems] == [
        ("events/a.txt", "not a UTF-8 text file")
    ]


def test_a_mod_without_events(mod):
    (mod / "events").rmdir()
    assert _run(mod) == (0, "\n0 events.\n", "")
    code, out, _ = _run(mod, "--json")
    assert (code, json.loads(out)) == (
        0,
        {"mod": "mod/my_mod.mod", "events": [], "problems": []},
    )


def test_json_holds_the_same_list(mod):
    _write(mod, "town.1 = { hidden = yes }\nöld.2 = { }\nx.3 = {")
    code, out, _ = _run(mod, "--json")
    data = json.loads(out)
    assert code == 1
    assert out.isascii()
    assert data["events"][0] == {
        "id": "town.1",
        "file": "events/a.txt",
        "line": 1,
        "type": "character_event",
        "hidden": True,
        "scope": "character",
        "usable": True,
        "title": None,
    }
    assert [event["usable"] for event in data["events"]] == [True, False]
    assert data["problems"] == [{"file": "events/a.txt", "message": "line 3: '{' never closed"}]


def test_other_files_are_left_alone(mod):
    _write(mod, "town.1 = { }\n", "notes.md")
    (mod / "common").mkdir()
    (mod / "common" / "b.txt").write_text("town.2 = { }", encoding="utf-8")
    assert read_events(mod).events == []


def test_the_mod_folder_is_only_read(mod):
    _write(mod, "town.1 = { }\ntown.2 = {")

    def state():
        return {p: (p.stat().st_mtime_ns, p.stat().st_size) for p in mod.parent.rglob("*")}

    before = state()
    _run(mod)
    assert state() == before


@pytest.mark.parametrize("name", ["mod/absent.mod", "my_mod.mod", "../mod/my_mod.mod"])
def test_an_unknown_mod_is_refused(mod, name):
    code, out, err = _run(mod, "--mod", name)
    assert (code, out) == (2, "")
    assert err.startswith("error: ")


def test_an_unknown_user_folder_is_refused(mod, tmp_path):
    code, out, err = _run(mod, "--user-dir", str(tmp_path / "absent"))
    assert (code, out) == (2, "")
    assert "CK3 user folder not found" in err


def test_titles_come_from_the_localization_of_the_mod(mod):
    _write(
        mod,
        "town.1 = { title = town.1.t }\n"
        "town.2 = { type = letter_event opening = town.2.o }\n"
        "town.3 = { title = { first_valid = { desc = town.3.a } } }\n"
        "town.4 = { title = base_game_key }\n"
        "town.5 = { }\n",
    )
    texts = mod / "localization" / "english" / "town_l_english.yml"
    texts.parent.mkdir(parents=True)
    texts.write_text(
        'l_english:\n town.1.t:0 "The #high Old#! Mill" # note\n town.2.o: "Dear lord,"\n'
        ' town.3.a:0 "One of several"\n',
        encoding="utf-8-sig",
    )
    (texts.parent / "town_l_french.yml").write_text('l_french:\n town.1.t:0 "Le moulin"\n')
    events = read_events(mod).events
    assert [event.title for event in events] == [
        "town.1.t",
        "town.2.o",
        None,
        "base_game_key",
        None,
    ]
    assert mod_events.read_titles(mod, events) == {"town.1": "The Old Mill", "town.2": "Dear lord,"}
