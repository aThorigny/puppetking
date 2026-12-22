"""Offline unit tests for grouping error.log lines."""

from __future__ import annotations

from pathlib import Path

from puppetking.error_groups import group_errors, signature, split_entries
from puppetking.mods import named_file


def _line(time: str, file: str, number: int, source: int = 216) -> str:
    return (
        f'[{time}][E][reader.cpp:{source}]: Error: "Unknown effect: foo, near line: {number}" '
        f'in file: "{file}" near line: {number}'
    )


def _file(root: Path, rel: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("", encoding="utf-8")
    return root


def test_same_error_at_another_time_and_line_is_one_group():
    first = _line("10:00:01", "common/a.txt", 2)
    groups = group_errors([first, _line("10:00:09", "common/a.txt", 14, source=220)])

    assert len(groups) == 1
    assert groups[0].count == 2
    assert groups[0].example == first
    assert groups[0].file == "common/a.txt"


def test_other_numbers_and_other_files_stay_apart():
    lines = [
        "[10:00:01][E][x.cpp:1]: Duplicate id 100",
        "[10:00:01][E][x.cpp:1]: Duplicate id 200",
        _line("10:00:01", "common/a.txt", 2),
        _line("10:00:01", "common/b.txt", 2),
    ]
    assert [group.count for group in group_errors(lines)] == [1, 1, 1, 1]


def test_lines_without_a_time_belong_to_the_error_above():
    lines = ["[10:00:01][E][x.cpp:1]: Script error!", "  Error: one", "", "  Location: two"]
    assert split_entries([*lines, "[10:00:02][E][x.cpp:1]: Next"]) == [
        "[10:00:01][E][x.cpp:1]: Script error!\n  Error: one\n  Location: two",
        "[10:00:02][E][x.cpp:1]: Next",
    ]


def test_lines_before_the_first_time_are_separate():
    assert split_entries(["one", "two", "[10:00:01] three"]) == ["one", "two", "[10:00:01] three"]


def test_unknown_form_is_kept_whole_without_file_or_mod():
    (group,) = group_errors(["Something odd happened"], {"mod/a.mod": Path("nowhere")})
    assert group.signature == group.example == "Something odd happened"
    assert group.file is None
    assert group.mods == ()


def test_every_mod_holding_the_file_is_listed(tmp_path):
    dirs = {
        "mod/a.mod": _file(tmp_path / "a", "common/x.txt"),
        "mod/b.mod": _file(tmp_path / "b", "common/y.txt"),
        "mod/c.mod": _file(tmp_path / "c", "common/x.txt"),
    }
    groups = group_errors(
        [_line("10:00:01", "common\\x.txt", 1), _line("10:00:01", "common/base.txt", 1)], dirs
    )
    assert groups[0].file == "common/x.txt"
    assert groups[0].mods == ("mod/a.mod", "mod/c.mod")
    assert groups[1].mods == ()


def test_signature_keeps_the_message():
    assert signature(_line("10:00:01", "common/a.txt", 2)) == (
        '[E][reader.cpp:#]: Error: "Unknown effect: foo, near line: #" '
        'in file: "common/a.txt" near line: #'
    )


def test_named_file_refuses_paths_outside_the_mod():
    assert named_file('in file: "../a.txt"') is None
    assert named_file('in file: "C:/a.txt"') is None
    assert named_file('in file: "/a.txt"') is None
    assert named_file("no file here") is None
