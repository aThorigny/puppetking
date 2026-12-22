"""The ck3_snapshot fixture, run on small test suites with ``pytester``."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from puppetking.pytest_snapshots import UPDATE_OPTION, _file_name

SUITE = """
def test_gold(ck3_snapshot):
    ck3_snapshot({{"gold": {gold}, "traits": ["brave"]}})
"""


def _files(root: Path, folder: str = "snapshots") -> list[str]:
    base = root / folder
    return sorted(p.relative_to(root).as_posix() for p in base.rglob("*") if p.is_file())


def test_missing_reference_fails_then_update_then_passes(pytester: pytest.Pytester):
    pytester.makepyfile(test_mod=SUITE.format(gold=1))
    result = pytester.runpytest()
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(
        ["*no reference test_gold.txt yet; 2 value(s) read:", f"*run again with {UPDATE_OPTION}."]
    )
    assert not (pytester.path / "snapshots").exists()

    result = pytester.runpytest(UPDATE_OPTION)
    result.assert_outcomes(passed=1)
    result.stdout.fnmatch_lines(["created: snapshots/test_mod/test_gold.txt", "Read the changes*"])
    assert _files(pytester.path) == ["snapshots/test_mod/test_gold.txt"]

    result = pytester.runpytest()
    result.assert_outcomes(passed=1)
    result.stdout.no_fnmatch_line("*Puppet King snapshots*")
    assert _files(pytester.path, "puppetking-results") == []


def test_a_difference_fails_and_can_be_accepted_by_a_copy(pytester: pytest.Pytester):
    pytester.makepyfile(test_mod=SUITE.format(gold=1))
    pytester.runpytest(UPDATE_OPTION)
    reference = pytester.path / "snapshots" / "test_mod" / "test_gold.txt"
    before = reference.read_bytes()
    pytester.makepyfile(test_mod=SUITE.format(gold=250))
    result = pytester.runpytest("--ck3-output", "out", "-p", "no:cacheprovider")
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(["*gold: expected 1, got 250"])
    result.stdout.no_fnmatch_line("*check_snapshot(*")
    assert reference.read_bytes() == before
    received = pytester.path / "out" / "snapshots" / "test_mod" / "test_gold.txt"
    reference.write_bytes(received.read_bytes())
    pytester.runpytest("--ck3-output", "out").assert_outcomes(passed=1)
    assert not received.exists()


def test_files_of_two_folders_classes_and_parameters_do_not_mix(pytester: pytest.Pytester):
    code = """
import pytest

class TestA:
    @pytest.mark.parametrize("v", ["x", "a/b", "a?b"])
    def test_it(self, ck3_snapshot, v):
        ck3_snapshot({"v": v})
        ck3_snapshot({"v": v * 2}, "twice", tolerance=1)
"""
    for folder in ("one", "two"):
        (pytester.mkdir(folder) / f"test_{folder}.py").write_text(code, encoding="utf-8")
    pytester.runpytest(UPDATE_OPTION).assert_outcomes(passed=6)
    files = _files(pytester.path, "one/snapshots")
    assert len(files) == 6
    assert "one/snapshots/test_one/TestA.test_it-x.txt" in files
    assert "one/snapshots/test_one/TestA.test_it-x--twice.txt" in files
    pytester.runpytest().assert_outcomes(passed=6)


def test_two_checks_in_one_test_need_a_name(pytester: pytest.Pytester):
    pytester.makepyfile(
        """
        def test_twice(ck3_snapshot):
            ck3_snapshot({"a": 1})
            ck3_snapshot({"a": 2})

        def test_name(ck3_snapshot):
            ck3_snapshot({"a": 1}, "../x")

        def test_Case(ck3_snapshot):
            ck3_snapshot({"a": 1})

        def test_case(ck3_snapshot):
            ck3_snapshot({"a": 1})
        """
    )
    result = pytester.runpytest(UPDATE_OPTION)
    result.assert_outcomes(passed=1, failed=3)
    result.stdout.fnmatch_lines(
        [
            "*already called in this test without a name*",
            "*must contain only letters*",
            "*test_Case already uses the reference file*",
        ]
    )


def test_turned_off_with_the_plugin(pytester: pytest.Pytester):
    pytester.makepyfile(SUITE.format(gold=1))
    off = ("-p", "no:puppetking", "-p", "no:puppetking.pytest_plugin")
    result = pytester.runpytest_subprocess(*off)
    result.stdout.fnmatch_lines(["*fixture 'ck3_snapshot' not found*"])


def test_file_names():
    assert _file_name("tests/test_a.py::test_b", None) == "test_b.txt"
    assert _file_name("test_a.py::T::test_b[1-x]", "end") == "T.test_b-1-x--end.txt"
    long = _file_name(f"t.py::test_b[{'x' * 300}]", None)
    assert len(long) < 100
    assert long != _file_name(f"t.py::test_b[{'x' * 301}]", None)


def test_import_loads_no_windows_module():
    code = (
        # Python itself may load winreg at startup on Windows
        "import sys; sys.modules.pop('winreg', None);"
        "import puppetking.pytest_plugin, puppetking.pytest_snapshots;"
        "sys.exit(any(m in sys.modules for m in ('winreg', 'puppetking.game')))"
    )
    done = subprocess.run([sys.executable, "-c", code], check=False)  # noqa: S603
    assert done.returncode == 0
