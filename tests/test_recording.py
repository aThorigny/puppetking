"""Typed commands found from console_history.txt and debug.log, without the game."""

from __future__ import annotations

import subprocess
import sys

import pytest

from puppetking.recording import (
    Entry,
    HistoryFollower,
    Loaded,
    LogFollower,
    Note,
    _added,
    check_dates,
    days_of,
    expected_date,
    merge,
    save_name_of,
    without_probes,
)

PROBE = "effect debug_log_date = yes"


def commands(items):
    return [item.command for item in items if isinstance(item, Entry)]


def notes(items):
    return [item.text for item in items if isinstance(item, Note)]


def log(*texts):
    return [Loaded() if text is None else Entry(text, reply="ok") for text in texts]


@pytest.mark.parametrize(
    ("command", "days"),
    [
        ("tick_day 30", 30),
        ("TICK_DAY  1", 1),
        ("tick_day", None),
        ("tick_day 0", None),
        ("tick_day -3", None),
        ("tick_day 1.5", None),
        ("tick_day 3 4", None),
        ("observe", None),
    ],
)
def test_days_of(command, days):
    assert days_of(command) == days


def test_save_name_of():
    assert save_name_of("save my game") == "my game"
    assert save_name_of("save") is None
    assert save_name_of("savegame x") is None


@pytest.mark.parametrize(
    ("old", "new", "added"),
    [
        (["a"], ["a", "b", "c"], ["b", "c"]),
        ([], ["a"], ["a"]),
        (["a", "b", "a"], ["a", "b", "a", "b"], ["b"]),
        (["a", "b", "c"], ["b", "c", "d"], ["d"]),  # oldest line dropped
        (["a", "b", "a", "b"], ["b", "a", "b", "a"], ["a"]),
        (["x", "a", "b"], ["x", "b", "a"], ["a"]),  # identical line moved to the end
        (["a", "b"], ["x", "y"], [None, "y"]),  # replaced
        (["a", "b"], [], [None]),
        (["a", "b"], ["a"], [None]),
    ],
)
def test_added(old, new, added):
    assert _added(old, new) == added


def test_history_needs_two_equal_reads(tmp_path):
    path = tmp_path / "console_history.txt"
    path.write_text("old\nobserve\n", encoding="utf-8")
    follower = HistoryFollower(path)
    assert follower.last_before == "observe"
    path.write_text("old\n", encoding="utf-8")  # caught while the game writes it
    assert follower.poll() == []
    path.write_text("old\nobserve\ntick_day 3\n", encoding="utf-8")
    assert follower.poll() == []
    assert follower.poll() == ["tick_day 3"]
    assert follower.poll() == []
    assert follower.commands == ["tick_day 3"]


def test_history_created_by_the_first_command(tmp_path):
    path = tmp_path / "console_history.txt"
    follower = HistoryFollower(path)
    assert follower.last_before is None
    assert follower.poll() == []
    path.write_bytes(b"\xef\xbb\xbfobserve\r\n")
    follower.poll()
    assert follower.poll() == ["observe"]


def test_log_commands_replies_and_loads():
    follower = LogFollower()
    assert follower.feed(
        [
            "[10:00:00][D][x.cpp:1]: Setting idler 'In Game'",
            "[10:00:01][D][x.cpp:1]: console_success: reply of an earlier command",
            "[10:00:02][D][x.cpp:1]: Running console command: observe ",
            "[10:00:02][D][x.cpp:1]: something else",
            "[10:00:02][D][x.cpp:1]: console_success: Going to observe mode",
            "[10:00:03][D][x.cpp:1]: Running console command: observe",
        ]
    )
    assert follower.feed(["[10:00:03][E][x.cpp:1]: console_failure: Cannot leave"])
    assert follower.feed(["Setting idler 'Load Save'", "Setting idler 'Other'"])
    assert not follower.feed(["Setting idler 'In Game'", "nothing"])
    assert follower.events == [
        Entry("observe", reply="Going to observe mode"),
        Entry("observe", reply="Cannot leave", refused=True),
        Loaded(),
    ]


def test_both_files_agree_without_a_note():
    items = merge(["observe", "tick_day 3", "observe"], log("observe", "tick_day 3", "observe"))
    assert commands(items) == ["observe", "tick_day 3", "observe"]
    assert notes(items) == []


def test_repeated_commands_come_from_the_log():
    items = merge(["a", "b"], log("a", "a", "a", "b", "b"))
    assert commands(items) == ["a", "a", "a", "b", "b"]
    assert notes(items) == []


def test_first_command_equal_to_the_last_of_the_earlier_session():
    items = merge(["b"], log("a", "b"), last_before="a")
    assert commands(items) == ["a", "b"]
    assert notes(items) == []


def test_command_missing_from_the_log_is_flagged():
    items = merge(["a", "b", "a"], log("a", "a"))
    assert commands(items) == ["a", "b", "a"]
    assert isinstance(items[1], Note) and "maybe typed several times" in items[1].text
    assert len(notes(items)) == 1


def test_silent_log_gives_one_note_only():
    items = merge(["a", "b", "c"], [])
    assert commands(items) == ["a", "b", "c"]
    assert len(notes(items)) == 1 and "shows none of the commands" in notes(items)[0]


def _positions(items):
    """The commands, with the notes about a silence in between."""
    short = {"has no trace": "lost", "went silent before the reply": "no reply"}
    return [
        item.command
        if isinstance(item, Entry)
        else next(name for text, name in short.items() if text in item.text)
        for item in items
    ]


def test_log_silent_until_the_end():
    # The game confirmed the final date probe, which would have released held-back lines.
    items = merge(["a", "b"], log("a"), end_logged=False)
    assert _positions(items) == ["a", "lost", "b"]
    assert "no trace of the next command because it was silent" in notes(items)[0]
    assert "commands because it was silent" in notes(merge(["a"], [], end_logged=False))[0]


def test_log_silent_between_a_command_and_its_reply():
    items = merge(["a", "b", "c"], [Entry("a", reply="ok"), Entry("b")], end_logged=False)
    assert _positions(items) == ["a", "no reply", "b", "lost", "c"]
    items = merge(["a", "b"], [Entry("a", reply="ok"), Entry("b")], end_logged=False)
    assert _positions(items) == ["a", "no reply", "b"]


def test_log_that_comes_back():
    logged = [Entry("a"), Entry("c", reply="ok")]
    for end_logged in (True, None):
        items = merge(["a", "b", "c"], logged, end_logged=end_logged)
        assert _positions(items) == ["no reply", "a", "lost", "b", "c"]
        assert "because it was silent" in notes(items)[1]


def test_silence_is_not_claimed_without_proof():
    # The game may have been closed while it was holding these lines back.
    items = merge(["a", "b"], [Entry("a")])
    assert _positions(items) == ["a", "lost", "b"]
    assert "silent" not in " ".join(notes(items))
    assert "silent" not in " ".join(notes(merge(["a"], [])))
    assert notes(merge(["a"], [Entry("a")], end_logged=True)) == []


def test_silent_history_gives_one_note_only():
    items = merge([], log("a", "b"))
    assert commands(items) == ["a", "b"]
    assert len(notes(items)) == 1 and "could not confirm each other" in notes(items)[0]


def test_cut_history_and_load_keep_their_place():
    items = merge(["a", None, "b"], log("a", None, "b"))
    assert commands(items) == ["a", "b"]
    assert any(isinstance(item, Loaded) for item in items[1:-1])
    assert any("cut or replaced" in text for text in notes(items))


def test_probes_are_removed_only_at_their_place():
    events = log(PROBE, "a", PROBE, "b", PROBE)
    assert commands(without_probes(events, [PROBE], at_end=False)) == ["a", PROBE, "b", PROBE]
    assert commands(without_probes(events, [PROBE], at_end=True)) == [PROBE, "a", PROBE, "b"]
    assert without_probes(["a"], [PROBE], at_end=True) == ["a"]


def test_dates_that_match_add_nothing():
    items = [Entry("tick_day 30"), Entry("save x", saved_date="1066.10.15"), Entry("tick_day 1")]
    assert check_dates(items, "1066.9.15", "1066.10.16") == items
    assert expected_date(items, "1066.9.15") == "1066.10.16"


def test_days_without_a_command_are_flagged_before_the_save():
    items = [Entry("tick_day 30"), Entry("save x", saved_date="1066.10.20"), Entry("observe")]
    result = check_dates(items, "1066.9.15", "1066.10.21")
    assert "5 days passed before the next save" in result[1].text
    assert "1 day passed before the end" in result[-1].text
    assert len(notes(result)) == 2


def test_save_made_during_an_advance_is_not_unrecorded_time():
    items = [
        Entry("tick_day 528"),
        Entry("save early", saved_date="1067.7.9"),
        Entry("save late", saved_date="1068.2.25"),
    ]
    result = check_dates(items, "1066.9.15", "1068.2.25")
    assert len(notes(result)) == 1 and "before the typed days had all passed" in notes(result)[0]


def test_days_that_did_not_pass_are_flagged():
    result = check_dates([Entry("tick_day 30")], "1066.9.15", "1066.9.15")
    assert "30 days did not pass" in result[-1].text


@pytest.mark.parametrize("items", [[Entry("a")], [Entry("a"), Loaded()]])
def test_end_that_cannot_be_checked_is_flagged(items):
    end = None if len(items) == 1 else "1066.9.15"
    result = check_dates(items, "1066.9.15", end)
    assert not any(isinstance(item, Loaded) for item in result)
    assert "end of the recording could not be checked" in result[-1].text


def test_load_and_malformed_days_stop_the_date_check_until_a_save():
    items = [Loaded(), Entry("save x", saved_date="1100.1.1"), Entry("tick_day 1")]
    assert notes(check_dates(items, "1066.9.15", "1100.1.2")) == []
    assert expected_date([Entry("a")], None) is None


def test_end_that_cannot_be_compared_is_flagged():
    for items in ([Entry("tick_day x")], [Entry("tick_day 2"), Loaded(), Entry("a")]):
        found = notes(check_dates(items, "1066.9.15", "1100.1.2"))
        assert len(found) == 1
        assert "could not be compared" in found[0]
    assert notes(check_dates([Entry("tick_day x")], "1066.9.15", "1100.1.2", finished=False)) == []


def test_unfinished_recording_is_not_judged():
    assert check_dates([Entry("a")], "1066.9.15", None, finished=False) == [Entry("a")]


def test_no_windows_module_is_imported():
    code = (
        # Python itself may load winreg at startup on Windows
        "import sys; sys.modules.pop('winreg', None); import puppetking.recording; "
        "sys.exit(any(m in sys.modules for m in ('winreg', 'puppetking.game')))"
    )
    command = [sys.executable, "-c", code]
    assert subprocess.run(command, check=False).returncode == 0  # noqa: S603  fixed command
