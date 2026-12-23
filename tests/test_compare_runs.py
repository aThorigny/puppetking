"""Offline tests for ``compare-runs`` and the results files it reads."""

from __future__ import annotations

import argparse
import io
import json
from pathlib import Path

import pytest

from puppetking import compare_runs
from puppetking.run_results import ResultsError, read_results


def _write(path: Path, tests: dict[str, object], **changes: object) -> Path:
    """Write a results file; a test is a status, or a ``(status, flaky, error)`` tuple."""
    items = []
    for name, value in tests.items():
        status, flaky, error = value if isinstance(value, tuple) else (value, False, None)
        items.append({"test": name, "status": status, "flaky": flaky, "error": error})
    data = {
        "format": 1,
        "puppetking_version": "0.4.0",
        "game_version": "1.21.1.1",
        "date": "2026-12-20T21:04:12+01:00",
        "save": "Test_1066_09_15",
        "mods": ["mod/a.mod"],
        "stopped": False,
        "tests": items,
        **changes,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _compare(old: Path, new: Path) -> tuple[int, str, str]:
    parser = argparse.ArgumentParser()
    compare_runs.add_command(parser.add_subparsers(dest="command"))
    out, err = io.StringIO(), io.StringIO()
    args = parser.parse_args(["compare-runs", str(old), str(new)])
    return compare_runs.run_command(args, out, err), out.getvalue(), err.getvalue()


@pytest.fixture
def compare(tmp_path):
    def _run(old: dict, new: dict, old_run: dict | None = None, new_run: dict | None = None):
        return _compare(
            _write(tmp_path / "old.json", old, **(old_run or {})),
            _write(tmp_path / "new.json", new, **(new_run or {})),
        )

    return _run


FAILED = ("failed", False, "AssertionError: a")


@pytest.mark.parametrize(
    ("old", "new", "title", "total", "code"),
    [
        ("passed", FAILED, "Newly failing", "1 newly failing", 1),
        ("passed", ("error", False, "x"), "Newly failing", "1 newly failing", 1),
        (("passed", True, "x"), FAILED, "Newly failing", "1 newly failing", 1),
        ("skipped", FAILED, "Newly failing", "1 newly failing", 1),
        (FAILED, "passed", "Newly passing", "1 newly passing", 0),
        (("passed", True, "x"), "passed", "Newly passing", "1 newly passing", 0),
        ("passed", ("passed", True, "x"), "Newly flaky", "1 newly flaky", 0),
        (FAILED, ("passed", True, "x"), "Newly flaky", "1 newly flaky", 0),
        (
            FAILED,
            ("failed", False, "AssertionError: b"),
            "Still failing, with another error",
            "1 failing with another error",
            0,
        ),
        (
            "passed",
            "skipped",
            "Now skipped or expected to fail",
            "1 now skipped or expected to fail",
            0,
        ),
        (
            FAILED,
            "xfailed",
            "Now skipped or expected to fail",
            "1 now skipped or expected to fail",
            0,
        ),
    ],
)
def test_each_kind_of_change(compare, old, new, title, total, code):
    same = {"t.py::b": "passed"}
    exit_code, out, err = compare({"t.py::a": old, **same}, {"t.py::a": new, **same})
    assert exit_code == code
    assert err == ""
    headings = [line for line in out.splitlines() if line.endswith("(1)")]
    assert headings == [f"{title} (1)"]
    assert "t.py::a" in out
    assert "t.py::b" not in out
    totals = out.splitlines()[-1]
    assert totals.startswith("Totals: ")
    assert total in totals
    assert "1 unchanged" in totals


def test_changes_show_both_errors(compare):
    _, out, _ = compare({"a": FAILED}, {"a": ("error", False, "GameError: closed")})
    assert "  a: failed -> error\n" in out
    assert "    before: AssertionError: a\n" in out
    assert "    now:    GameError: closed\n" in out


def test_missing_and_new_tests(compare):
    code, out, _ = compare({"gone": "passed", "same": FAILED}, {"same": FAILED, "added": FAILED})
    assert code == 1
    assert "Missing: in the old run only (1)\n  gone: passed" in out
    assert "New: in the new run only (1)\n  added: failed\n    AssertionError: a" in out
    assert "1 missing, 1 new, 1 unchanged (1 still failing)" in out


def test_a_new_test_that_fails_is_not_a_regression(compare):
    code, _, _ = compare({"a": "passed"}, {"a": "passed", "b": FAILED})
    assert code == 0


def test_missing_tests_of_a_stopped_run_are_not_failures(compare):
    code, out, _ = compare(
        {"a": "passed", "b": "passed"}, {"a": "passed"}, new_run={"stopped": True}
    )
    assert code == 0
    assert "New run: 2026-12-20 21:04, CK3 1.21.1.1, Puppet King 0.4.0, STOPPED" in out
    assert "Not run: the new run was stopped (1)\n  b: passed" in out
    assert "0 missing" in out and "1 not run" in out


def test_a_failure_in_a_stopped_run_still_counts(compare):
    code, _, _ = compare(
        {"a": "passed", "b": "passed"}, {"a": FAILED}, new_run={"stopped": True}
    )
    assert code == 1


def test_an_old_run_that_was_stopped_is_told(compare):
    code, out, _ = compare({}, {"a": "passed"}, old_run={"stopped": True})
    assert code == 0
    assert "Notice: the old run was stopped" in out


def test_versions_saves_and_mods_are_shown(compare):
    _, out, _ = compare(
        {},
        {},
        new_run={
            "game_version": None,
            "save": "Other",
            "mods": [],
            "date": "2026-12-23T18:30:00+01:00",
        },
    )
    assert "Old run: 2026-12-20 21:04, CK3 1.21.1.1, Puppet King 0.4.0\n" in out
    assert "  save: Test_1066_09_15\n  mods: mod/a.mod\n" in out
    assert "New run: 2026-12-23 18:30, CK3 unknown version, Puppet King 0.4.0\n" in out
    assert "  save: Other\n  mods: none\n" in out
    assert "Notice: the saves differ" in out
    assert "Notice: the mods differ" in out


def test_same_runs_give_no_notice(compare):
    _, out, _ = compare({"a": "passed"}, {"a": "passed"})
    assert "Notice" not in out


def test_other_mod_order_and_swapped_files_are_told(compare):
    _, out, _ = compare(
        {},
        {},
        old_run={"mods": ["mod/a.mod", "mod/b.mod"], "date": "2026-12-23T10:00:00+01:00"},
        new_run={"mods": ["mod/b.mod", "mod/a.mod"]},
    )
    assert "Notice: the mods are the same, but in another order." in out
    assert "OLD comes first" in out


def test_folders_can_be_given(tmp_path):
    _write(tmp_path / "one" / "results.json", {"a": "passed"})
    _write(tmp_path / "two" / "results.json", {"a": FAILED})
    code, out, _ = _compare(tmp_path / "one", tmp_path / "two")
    assert code == 1
    assert "Newly failing (1)" in out


def test_control_characters_are_not_printed(compare):
    _, out, _ = compare({"a": "passed"}, {"a": ("failed", False, "x\x1b[2Jy\rz")})
    assert "\x1b" not in out and "\r" not in out


GOOD = (
    '{"format": 1, "puppetking_version": "1", "date": null, "mods": [], "stopped": false,'
    ' "tests": [%s]}'
)
TEST = '{"test": "a", "status": "passed", "flaky": false}'


def test_optional_fields_can_be_absent(tmp_path):
    path = tmp_path / "r.json"
    path.write_text(GOOD % TEST, encoding="utf-8")
    results = read_results(path)
    assert (results.game_version, results.save, results.date) == (None, None, None)
    assert results.tests[0].error is None


@pytest.mark.parametrize(
    ("text", "message"),
    [
        (None, "cannot read"),
        ("", "damaged"),
        ('{"format": 1, "tests": [', "damaged"),
        ("[" * 200_000, "damaged"),
        ("[]", "not a results file"),
        ('{"pid": 3}', "not a results file"),
        ('{"format": 2, "tests": []}', "newer version"),
        ('{"format": 1, "tests": []}', "invalid field"),
        (GOOD % "3", "invalid field 'tests'"),
        (GOOD % TEST.replace("passed", "exploded"), "unknown status"),
        (GOOD % f"{TEST}, {TEST}", "twice"),
        ((GOOD % TEST).replace('"date": null', '"date": "soon"'), "damaged"),
        ((GOOD % TEST).replace('"mods": []', '"mods": [1]'), "invalid field 'mods'"),
    ],
)
def test_unreadable_files_give_exit_code_2(tmp_path, text, message):
    good = _write(tmp_path / "good.json", {"a": "passed"})
    bad = tmp_path / "bad.json"
    if text is not None:
        bad.write_text(text, encoding="utf-8")
    for pair in ((good, bad), (bad, good)):
        code, out, err = _compare(*pair)
        assert (code, out) == (2, "")
        assert err.startswith("error: ")
        assert message in err


def test_a_file_that_is_not_text_is_damaged(tmp_path):
    path = tmp_path / "r.json"
    path.write_bytes(b"\xff\xfe\x00\x80")
    with pytest.raises(ResultsError, match="damaged"):
        read_results(path)
