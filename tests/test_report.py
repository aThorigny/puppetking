"""Offline tests for the Markdown report generator."""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path, PureWindowsPath

import pytest

from puppetking import tiger
from puppetking.guardian import Report
from puppetking.keep_open import KeptOpen
from puppetking.report import (
    DiskUsage,
    FreshSave,
    RunInfo,
    TestRecord,
    _sanitize,
    format_duration,
    format_size,
    render,
    write_report,
)
from puppetking.run_results import error_line, read_results, write_results
from puppetking.trace import LogPlace, LogSilence


def test_render_passed_and_failed_tests_with_relative_captures(tmp_path: Path):
    output_dir = tmp_path / "out"
    capture = output_dir / "captures" / "failure_20261213_120000_000.png"
    run = RunInfo(
        puppetking_version="0.1.1",
        save="MySave_1066_09_15",
        start_date="1066.9.15",
        end_date="1066.10.15",
        game_version="1.21.1.1",
    )
    tests = [
        TestRecord(
            nodeid="tests/test_mod.py::test_observe",
            outcome="passed",
            duration=0.42,
            commands=["observe", "tick_day 1"],
            captures=[],
        ),
        TestRecord(
            nodeid="tests/test_mod.py::test_event",
            outcome="failed",
            duration=1.5,
            commands=[],
            captures=[capture],
            error="AssertionError: expected event did not fire",
        ),
    ]

    md = render(run, tests, output_dir)

    assert "# Puppet King report" in md
    assert "- Puppet King: 0.1.1" in md
    assert "- Game version: 1.21.1.1" in md
    assert "- Save: MySave_1066_09_15" in md
    assert "- In-game dates: 1066.9.15 -> 1066.10.15" in md
    assert "- Results: 1 passed, 1 failed, 0 skipped, 0 error" in md

    sections = md.split("\n### ")
    passed_section = next(s for s in sections if s.startswith("`tests/test_mod.py::test_observe`"))
    failed_section = next(s for s in sections if s.startswith("`tests/test_mod.py::test_event`"))

    assert "Status: passed (0.42 s)" in passed_section
    assert "`observe`" in passed_section
    assert "`tick_day 1`" in passed_section
    assert "#### Captures" not in passed_section
    assert "#### Error" not in passed_section

    assert "Status: failed (1.50 s)" in failed_section
    assert "#### Commands" not in failed_section
    assert "[failure_20261213_120000_000.png](<captures/failure_20261213_120000_000.png>)" in (
        failed_section
    )
    assert "#### Error" in failed_section
    assert "AssertionError: expected event did not fire" in failed_section
    assert str(output_dir) not in md


def test_render_says_when_the_game_version_is_unknown(tmp_path: Path):
    run = RunInfo(
        puppetking_version="0.1.1",
        save="s",
        start_date="1066.9.15",
        end_date="1066.9.15",
    )
    md = render(run, [], tmp_path)
    assert "- Game version: unknown" in md
    assert "- Date:" not in md
    assert "- Series:" not in md
    assert "- Disk space:" not in md


def test_render_capture_outside_output_dir_uses_name_only(tmp_path: Path):
    output_dir = tmp_path / "out"
    outside = tmp_path / "elsewhere" / "shot.png"
    run = RunInfo(
        puppetking_version="0.1.1",
        save="s",
        start_date=None,
        end_date=None,
    )
    test = TestRecord(
        nodeid="tests/test_x.py::test_cap",
        outcome="failed",
        duration=0.1,
        captures=[outside],
    )

    md = render(run, [test], output_dir)

    assert "[shot.png](<shot.png>)" in md
    assert str(tmp_path) not in md


def test_render_strips_output_dir_and_home_from_free_text(tmp_path: Path):
    output_dir = tmp_path / "results"
    home = Path.home()
    win_capture = str(output_dir / "captures" / "fail.png")
    posix_capture = (output_dir / "captures" / "fail.png").as_posix()
    home_file = str(home / "Documents" / "save.ck3")

    run = RunInfo(
        puppetking_version="0.1.1",
        save="s",
        start_date="1066.9.15",
        end_date="1066.9.15",
        guardian=Report(anomalies=[f"missing save under {home_file}"]),
        launch_error=f"failed in {output_dir} for {home_file}",
    )
    test = TestRecord(
        nodeid="tests/test_x.py::test_err",
        outcome="failed",
        duration=0.25,
        error=f"screenshot: {win_capture}\nalt: {posix_capture}\nuser: {home_file}",
    )

    md = render(run, [test], output_dir)

    assert str(output_dir) not in md
    assert output_dir.as_posix() not in md
    assert str(home) not in md
    assert home.as_posix() not in md
    assert "captures/fail.png" in md
    assert "~" in md


def test_render_launch_error(tmp_path: Path):
    run = RunInfo(
        puppetking_version="0.1.1",
        save="missing",
        start_date=None,
        end_date=None,
        launch_error="PilotError: save file not found",
    )

    md = render(run, [], tmp_path)

    assert "Launch error: PilotError: save file not found" in md


def test_render_guardian_empty_and_populated(tmp_path: Path):
    output_dir = tmp_path / "results"
    empty_run = RunInfo(
        puppetking_version="0.1.1",
        save="s",
        start_date="1066.9.15",
        end_date="1066.9.15",
        guardian=Report(),
    )
    empty_md = render(empty_run, [], output_dir)
    assert "## Guardian\n\nNothing to report." in empty_md

    full_run = RunInfo(
        puppetking_version="0.1.1",
        save="s",
        start_date="1066.9.15",
        end_date="1066.9.16",
        guardian=Report(
            restored=["last_save.ck3", "continue_game.json"],
            moved=[output_dir / "checkpoint.ck3"],
            anomalies=["missing save: old.ck3"],
        ),
    )
    full_md = render(full_run, [], output_dir)
    assert "Nothing to report." not in full_md
    assert "`last_save.ck3`" in full_md
    assert "`continue_game.json`" in full_md
    assert "`checkpoint.ck3`" in full_md
    assert "missing save: old.ck3" in full_md
    assert str(output_dir) not in full_md


def test_render_guardian_removed(tmp_path: Path):
    run = RunInfo(
        puppetking_version="0.1.1",
        save="s",
        start_date="1066.9.15",
        end_date="1066.9.15",
        guardian=Report(removed=["dlc_load.json"]),
    )

    md = render(run, [], tmp_path)

    assert "Nothing to report." not in md
    assert "- Removed: `dlc_load.json`" in md


def test_write_report_writes_utf8_and_creates_directory(tmp_path: Path):
    target = tmp_path / "nested" / "results" / "report.md"
    run = RunInfo(
        puppetking_version="0.1.1",
        save="café_1066",
        start_date="1066.9.15",
        end_date="1066.9.16",
    )
    tests = [
        TestRecord(
            nodeid="tests/test_mod.py::test_unicode",
            outcome="passed",
            duration=0.05,
            commands=["observe"],
        )
    ]

    returned = write_report(target, run, tests)

    assert returned == target
    assert target.is_file()
    content = target.read_text(encoding="utf-8")
    assert content == render(run, tests, output_dir=target.parent)
    assert "café_1066" in content


@pytest.mark.skipif(sys.platform != "win32", reason="file names have no case on Windows only")
def test_sanitize_case_insensitive_boundaries_and_other_absolute_paths(tmp_path: Path):
    output_dir = tmp_path / "Results"
    home = Path.home()
    upper_out = str(output_dir).upper()
    sibling_home = f"{home}na\\Docs\\secret.ck3"
    sibling_out = f"{output_dir}2\\other.png"

    error_text = "\n".join(
        [
            f"case: {upper_out}\\captures\\a.png",
            f"home_case: {str(home).lower()}/Documents/save.ck3",
            f"sibling_home: {sibling_home}",
            f"sibling_out: {sibling_out}",
            r"win_abs: C:\Python312\Lib\site.py",
            "posix_drive: D:/Games/CK3/game/common/test.txt",
            r"unc: \\fileserver\builds\ck3\crash.dmp",
            "url: https://example.com/a/b",
        ]
    )
    run = RunInfo(
        puppetking_version="0.1.1",
        save="s",
        start_date="1066.9.15",
        end_date="1066.9.15",
    )
    test = TestRecord(
        nodeid="tests/test_x.py::test_paths",
        outcome="failed",
        duration=0.1,
        error=error_text,
    )

    md = render(run, [test], output_dir)

    assert "case: captures\\a.png" in md
    assert "home_case: ~/Documents/save.ck3" in md
    assert "sibling_home: ~na" not in md
    if home.drive:
        assert "sibling_home: <abs>/secret.ck3" in md
    assert "sibling_out: 2\\other.png" not in md
    assert "win_abs: <abs>/site.py" in md
    assert "posix_drive: <abs>/test.txt" in md
    assert "unc: <abs>/crash.dmp" in md
    assert "url: https://example.com/a/b" in md
    assert str(output_dir) not in md
    assert str(home) not in md


def test_report_hides_the_home_folder_in_test_names_and_commands(tmp_path: Path):
    home = str(Path.home().resolve())
    test = TestRecord(
        nodeid=f"tests/test_x.py::test_load[{home}/save.ck3]",
        outcome="failed",
        duration=0.1,
        commands=[f"run {home}/event.txt"],
        command_steps=[()],
        command_probes=[False],
    )
    run = _run_info(kept_open=KeptOpen(test.nodeid, 3.0, "Enter"))
    md = render(run, [test], tmp_path)
    assert home not in md
    assert "test_load[~/save.ck3]" in md
    assert "run ~/event.txt" in md


@pytest.mark.parametrize("backslashes", [1, 2, 4])
def test_home_folder_is_hidden_with_doubled_backslashes(tmp_path, monkeypatch, backslashes):
    class WindowsHome(PureWindowsPath):
        def resolve(self):
            return self

    monkeypatch.setattr(Path, "home", lambda: WindowsHome(r"C:\Users\Jane Doe"))
    text = r"open C:\Users\Jane Doe\save.ck3".replace("\\", "\\" * backslashes)
    assert "Doe" not in _sanitize(text, tmp_path)


def test_half_a_utf16_pair_does_not_prevent_the_reports(tmp_path: Path):
    test = TestRecord(nodeid="t.py::a", outcome="failed", duration=0.1, error="bad \udcff text")
    test.error_line = test.error
    report = write_report(tmp_path / "report.md", _run_info(), [test])
    assert "bad ? text" in report.read_text(encoding="utf-8")
    write_results(tmp_path / "results.json", _run_info(), [test], tmp_path)
    assert read_results(tmp_path).tests[0].error == "bad ? text"


def test_render_guardian_unavailable(tmp_path: Path):
    run = RunInfo(
        puppetking_version="0.1.1",
        save="s",
        start_date=None,
        end_date=None,
        guardian=None,
        guardian_unavailable=r"the game did not close cleanly: RuntimeError: C:\Temp\lock.tmp",
    )

    md = render(run, [], tmp_path)

    assert "## Guardian\n\nthe game did not close cleanly: RuntimeError: <abs>/lock.tmp" in md
    assert "Nothing to report." not in md


def test_render_escapes_markdown_injection(tmp_path: Path):
    output_dir = tmp_path / "out"
    capture = output_dir / "captures" / "shot (1) a.png"
    run = RunInfo(
        puppetking_version="0.1.1",
        save="s",
        start_date="1066.9.15",
        end_date="1066.9.15",
    )
    test = TestRecord(
        nodeid="tests/test_x.py::test_param[a`b]",
        outcome="failed",
        duration=0.1,
        commands=["echo `hi`\nnext_line"],
        captures=[capture],
    )

    md = render(run, [test], output_dir)

    assert "### ``tests/test_x.py::test_param[a`b]``" in md
    assert "- ``echo `hi` next_line``" in md
    assert "- [shot (1) a.png](<captures/shot (1) a.png>)" in md


def test_render_counts_xfailed_and_xpassed(tmp_path: Path):
    run = RunInfo(
        puppetking_version="0.1.1",
        save="s",
        start_date="1066.9.15",
        end_date="1066.9.15",
    )
    tests = [
        TestRecord(nodeid="t::a", outcome="passed", duration=0.1),
        TestRecord(nodeid="t::b", outcome="xfailed", duration=0.2),
        TestRecord(nodeid="t::c", outcome="xpassed", duration=0.3),
    ]

    md = render(run, tests, tmp_path)

    assert "- Results: 1 passed, 0 failed, 0 skipped, 0 error, 1 xfailed, 1 xpassed" in md


def test_render_failure_save_link_and_note(tmp_path: Path):
    output_dir = tmp_path / "out"
    save_path = output_dir / "failure_test_mod_py_test_one_001.ck3"
    run = RunInfo(
        puppetking_version="0.1.1",
        save="s",
        start_date="1066.9.15",
        end_date="1066.9.15",
    )
    tests = [
        TestRecord(
            nodeid="tests/test_mod.py::test_saved",
            outcome="failed",
            duration=0.4,
            failure_save=save_path,
            failure_save_note="ignored when save exists",
        ),
        TestRecord(
            nodeid="tests/test_mod.py::test_dead",
            outcome="failed",
            duration=0.2,
            failure_save_note=(
                f"saving failed: OSError: cannot write {output_dir / 'x.ck3'}\nsecond line"
            ),
        ),
    ]

    md = render(run, tests, output_dir)

    sections = md.split("\n### ")
    saved_section = next(s for s in sections if "test_saved" in s.splitlines()[0])
    dead_section = next(s for s in sections if "test_dead" in s.splitlines()[0])

    assert (
        "Failure save: [failure_test_mod_py_test_one_001.ck3]"
        "(<failure_test_mod_py_test_one_001.ck3>)"
    ) in saved_section
    assert "No failure save:" not in saved_section

    assert "No failure save: saving failed: OSError: cannot write x.ck3 second line" in dead_section
    assert "Failure save:" not in dead_section
    assert str(output_dir) not in md


def test_render_without_game_errors_omits_error_sections(tmp_path: Path):
    run = RunInfo(
        puppetking_version="0.1.1",
        save="s",
        start_date="1066.9.15",
        end_date="1066.9.15",
    )
    tests = [TestRecord(nodeid="tests/test_mod.py::test_clean", outcome="passed", duration=0.1)]

    md = render(run, tests, tmp_path)

    assert "Game errors" not in md


def test_render_loading_errors_and_truncation(tmp_path: Path):
    run = RunInfo(
        puppetking_version="0.1.1",
        save="s",
        start_date="1066.9.15",
        end_date="1066.9.15",
        loading_errors=["load error 1", "load error 2"],
    )

    md = render(run, [], tmp_path)

    assert "## Game errors during loading" in md
    assert "2 new line(s) in error.log while the save was loading." in md
    assert "load error 1\nload error 2" in md
    assert "more line(s)" not in md
    assert (
        md.index("## Guardian")
        < md.index("## Game errors during loading")
        < md.index("## Tests")
    )

    many = RunInfo(
        puppetking_version="0.1.1",
        save="s",
        start_date="1066.9.15",
        end_date="1066.9.15",
        loading_errors=[f"load line {i}" for i in range(53)],
    )
    many_md = render(many, [], tmp_path)

    assert "53 new line(s) in error.log while the save was loading." in many_md
    assert "load line 0" in many_md
    assert "load line 49" in many_md
    assert "load line 50" not in many_md
    assert "... and 3 more line(s)" in many_md


def test_render_test_game_errors_order_truncation_and_sanitization(tmp_path: Path):
    output_dir = tmp_path / "out"
    capture = output_dir / "captures" / "shot.png"
    run = RunInfo(
        puppetking_version="0.1.1",
        save="s",
        start_date="1066.9.15",
        end_date="1066.9.15",
    )
    test = TestRecord(
        nodeid="tests/test_mod.py::test_noisy",
        outcome="failed",
        duration=0.5,
        captures=[capture],
        game_errors=[
            r"bad script in C:\Games\CK3\mod\my_mod\events\a.txt",
            f"out file {output_dir / 'tmp.txt'}",
        ],
        error="AssertionError: failed",
    )

    md = render(run, [test], output_dir)

    assert "#### Game errors" in md
    assert md.index("#### Captures") < md.index("#### Game errors") < md.index("#### Error")
    assert "bad script in <abs>/a.txt" in md
    assert "out file tmp.txt" in md
    assert r"C:\Games\CK3" not in md
    assert str(output_dir) not in md

    truncated_test = TestRecord(
        nodeid="tests/test_mod.py::test_many_errors",
        outcome="passed",
        duration=0.2,
        game_errors=[f"err line {i}" for i in range(55)],
    )
    truncated_md = render(run, [truncated_test], output_dir)

    assert "#### Game errors" in truncated_md
    assert "err line 0" in truncated_md
    assert "err line 49" in truncated_md
    assert "err line 50" not in truncated_md
    assert "... and 5 more line(s)" in truncated_md


def test_render_shutdown_errors_and_truncation(tmp_path: Path):
    run = RunInfo(
        puppetking_version="0.1.1",
        save="s",
        start_date="1066.9.15",
        end_date="1066.9.15",
        loading_errors=["load error 1"],
        shutdown_errors=["shutdown error 1", "shutdown error 2"],
    )

    md = render(run, [], tmp_path)

    assert "## Game errors during shutdown" in md
    assert "2 new line(s) in error.log while the game was closing." in md
    assert "shutdown error 1\nshutdown error 2" in md
    assert "more line(s)" not in md
    assert (
        md.index("## Guardian")
        < md.index("## Game errors during loading")
        < md.index("## Game errors during shutdown")
        < md.index("## Tests")
    )

    many = RunInfo(
        puppetking_version="0.1.1",
        save="s",
        start_date="1066.9.15",
        end_date="1066.9.15",
        shutdown_errors=[f"shutdown line {i}" for i in range(53)],
    )
    many_md = render(many, [], tmp_path)

    assert "53 new line(s) in error.log while the game was closing." in many_md
    assert "shutdown line 0" in many_md
    assert "shutdown line 49" in many_md
    assert "shutdown line 50" not in many_md
    assert "... and 3 more line(s)" in many_md


def test_render_mod_loading_errors_with_lines_problem_only_and_empty(tmp_path: Path):
    output_dir = tmp_path / "out"
    with_lines = RunInfo(
        puppetking_version="0.1.1",
        save="s",
        start_date="1066.9.15",
        end_date="1066.9.15",
        loading_errors=["base error", 'Error: "x" in file: "common/a.txt" near line: 2'],
        mod_loading_errors=['Error: "x" in file: "common/a.txt" near line: 2'],
        shutdown_errors=["shutdown error"],
    )
    md = render(with_lines, [], output_dir)

    assert "## Mod errors during loading" in md
    assert "1 line(s) from the mod's own files while the save was loading." in md
    assert 'Error: "x" in file: "common/a.txt" near line: 2' in md
    assert "Could not check:" not in md
    assert (
        md.index("## Game errors during loading")
        < md.index("## Mod errors during loading")
        < md.index("## Game errors during shutdown")
        < md.index("## Tests")
    )

    problem_only = RunInfo(
        puppetking_version="0.1.1",
        save="s",
        start_date="1066.9.15",
        end_date="1066.9.15",
        mod_problems=[r"cannot read mod descriptor 'mod/x.mod': C:\Temp\x.mod"],
    )
    problem_md = render(problem_only, [], output_dir)

    assert "## Mod errors during loading" in problem_md
    assert "from the mod's own files" not in problem_md
    assert "- Could not check: cannot read mod descriptor 'mod/x.mod': <abs>/x.mod" in problem_md

    empty = RunInfo(
        puppetking_version="0.1.1",
        save="s",
        start_date="1066.9.15",
        end_date="1066.9.15",
    )
    empty_md = render(empty, [], output_dir)
    assert "## Mod errors during loading" not in empty_md


def test_render_command_and_capture_step_suffixes(tmp_path: Path):
    output_dir = tmp_path / "out"
    cap_plain = output_dir / "captures" / "cap_plain.png"
    cap_step = output_dir / "captures" / "cap_step.png"
    cap_tail = output_dir / "captures" / "cap_tail.png"
    run = RunInfo(
        puppetking_version="0.1.1",
        save="s",
        start_date="1066.9.15",
        end_date="1066.9.16",
    )
    test = TestRecord(
        nodeid="tests/test_mod.py::test_steps",
        outcome="failed",
        duration=1.0,
        commands=["observe", "tick_day 1", "tick_day 2", "tick_day 3"],
        captures=[cap_plain, cap_step, cap_tail],
        command_steps=[
            (),
            ("advance",),
            ("advance", "first day"),
        ],
        capture_steps=[
            (),
            ("advance", "first day"),
        ],
    )

    md = render(run, [test], output_dir)
    lines = md.splitlines()

    assert "- `observe`" in lines
    assert "- `tick_day 1` (step: advance)" in lines
    assert "- `tick_day 2` (step: advance > first day)" in lines
    assert "- `tick_day 3`" in lines
    assert "- [cap_plain.png](<captures/cap_plain.png>)" in lines
    assert "- [cap_step.png](<captures/cap_step.png>) (step: advance > first day)" in lines
    assert "- [cap_tail.png](<captures/cap_tail.png>)" in lines


def test_render_sanitizes_step_names(tmp_path: Path):
    output_dir = tmp_path / "out"
    run = RunInfo(
        puppetking_version="0.1.1",
        save="s",
        start_date="1066.9.15",
        end_date="1066.9.15",
    )
    test = TestRecord(
        nodeid="tests/test_mod.py::test_step_sanitize",
        outcome="passed",
        duration=0.1,
        commands=["tick_day 1"],
        command_steps=[(f"load {output_dir / 'save.ck3'}\nline2",)],
    )

    md = render(run, [test], output_dir)

    assert "- `tick_day 1` (step: load save.ck3 line2)" in md.splitlines()
    assert str(output_dir) not in md
    assert output_dir.as_posix() not in md


def test_render_escapes_markdown_in_step_names(tmp_path):
    record = TestRecord(
        nodeid="t.py::test_x",
        outcome="passed",
        duration=0.1,
        commands=["observe"],
        command_steps=[("[click](https://example.com) <b>x</b> *bold*",)],
    )
    run = RunInfo(puppetking_version="0", save="s", start_date=None, end_date=None)
    md = render(run, [record], tmp_path)
    assert (
        r"- `observe` (step: \[click\]\(https://example.com\) \<b\>x\</b\> \*bold\*)"
        in md.splitlines()
    )


def test_render_command_probes_with_and_without_steps(tmp_path: Path):
    run = RunInfo(
        puppetking_version="0.1.1",
        save="s",
        start_date="1066.9.15",
        end_date="1066.10.15",
    )
    record = TestRecord(
        nodeid="tests/test_mod.py::test_probes",
        outcome="passed",
        duration=0.5,
        commands=[
            "AI.Enabled",
            "effect debug_log_date = yes",
            "tick_day 30",
            "effect debug_log_date=yes",
            "observe",
        ],
        command_probes=[False, True, False, True],
        command_steps=[
            (),
            (),
            ("wait", "one month"),
            ("wait", "one month"),
            ("done",),
        ],
    )

    lines = render(run, [record], tmp_path).splitlines()

    assert "- `AI.Enabled`" in lines
    assert "- `effect debug_log_date = yes` (probe)" in lines
    assert "- `tick_day 30` (step: wait > one month)" in lines
    assert "- `effect debug_log_date=yes` (probe) (step: wait > one month)" in lines
    assert "- `observe` (step: done)" in lines


def _fresh_section(md: str, name: str) -> str:
    return next(s for s in md.split("\n### ") if s.startswith(f"`{name}`"))


def test_render_fresh_save_lines(tmp_path: Path):
    output_dir = tmp_path / "out"
    run = RunInfo(puppetking_version="0.3.0", save="s", start_date=None, end_date=None)
    tests = [
        TestRecord(nodeid="t::plain", outcome="passed", duration=0.1),
        TestRecord(
            nodeid="t::first",
            outcome="passed",
            duration=0.1,
            fresh_save=FreshSave(status="not needed"),
        ),
        TestRecord(
            nodeid="t::reloaded",
            outcome="passed",
            duration=38.2,
            fresh_save=FreshSave(status="reloaded", duration=37.6, game_errors=["bad gfx"]),
        ),
        TestRecord(
            nodeid="t::broken",
            outcome="error",
            duration=12.0,
            fresh_save=FreshSave(
                status="failed",
                duration=12.4,
                error=f"PilotError: Load not found\nsee {output_dir / 'pilot_log.txt'}",
            ),
        ),
    ]

    md = render(run, tests, output_dir)

    assert "Fresh save" not in _fresh_section(md, "t::plain")
    assert "Fresh save: not needed" in _fresh_section(md, "t::first")
    reloaded = _fresh_section(md, "t::reloaded")
    assert "Fresh save: reloaded in 38 s" in reloaded
    assert "#### Game errors during reload" in reloaded
    assert "bad gfx" in reloaded
    broken = _fresh_section(md, "t::broken")
    assert "Fresh save: reload failed after 12 s: PilotError: Load not found see pilot_log.txt" in (
        broken
    )
    assert str(output_dir) not in md


def test_format_duration():
    assert format_duration(0.04) == "0.0 s"
    assert format_duration(7.46) == "7.5 s"
    assert format_duration(38.4) == "38 s"
    assert format_duration(59.6) == "1 min 0 s"
    assert format_duration(460) == "7 min 40 s"


def test_render_isolation_line(tmp_path: Path):
    def header(**kwargs) -> list[str]:
        run = RunInfo(
            puppetking_version="0.3.0", save="s", start_date=None, end_date=None, **kwargs
        )
        return [line for line in render(run, [], tmp_path).splitlines() if "Isolation" in line]

    assert header() == []
    assert header(isolation="none") == ["- Isolation: none"]
    assert header(isolation="reload", reload_count=12, reload_seconds=460.2) == [
        "- Isolation: reload (12 tests reloaded, 7 min 40 s)"
    ]
    assert header(isolation="none", reload_count=1, reload_seconds=38) == [
        "- Isolation: none (1 test reloaded, 38 s)"
    ]


def test_duration_estimate_and_step_timings(tmp_path):
    from puppetking.report import StepTiming

    run = RunInfo(puppetking_version="0.3.0", save="s", start_date=None, end_date=None)
    run.total_seconds = 21 * 60 + 3
    run.estimate = "estimated about 18 min"
    test = TestRecord(nodeid="t.py::a", outcome="passed", duration=1.0)
    test.timings = [
        StepTiming("advance", "advance 30", 12.4),
        StepTiming("save", "save x", 4.2, slow=True),
        StepTiming("step", "", 75.0),
    ]
    md = render(run, [test], tmp_path)
    assert "- Duration: 21 min 3 s, estimated about 18 min" in md
    assert "#### Step timings" in md
    assert "- `advance 30` (advance): 12 s" in md
    assert "- `save x` (save): 4.2 s **slow**" in md
    assert "- `step` (step): 1 min 15 s" in md


def test_no_estimate_and_no_duration_line(tmp_path):
    run = RunInfo(puppetking_version="0.3.0", save="s", start_date=None, end_date=None)
    md = render(run, [], tmp_path)
    assert "Duration" not in md
    run.total_seconds = 5.0
    assert "- Duration: 5.0 s, no estimate" in render(run, [], tmp_path)


# --- Run date, series, game version and disk space ---------------------------


def _run(**fields) -> RunInfo:
    base = {
        "puppetking_version": "0.2.0",
        "save": "s",
        "start_date": "1066.9.15",
        "end_date": "1066.9.15",
    }
    return RunInfo(**{**base, **fields})


def test_render_date_series_version_and_disk_space(tmp_path: Path):
    run = _run(
        started_at=datetime(2026, 12, 22, 2, 14, 5, tzinfo=timezone(timedelta(hours=1))),
        series="harvest-mod",
        game_version="1.21.1.1",
        disk=DiskUsage(
            test_saves_count=6,
            test_saves_bytes=1_002_000_000,
            failure_saves_count=2,
            failure_saves_bytes=334_000_000,
            captures_count=30,
            captures_bytes=9_000_000,
        ),
    )
    lines = render(run, [], tmp_path).splitlines()
    assert "- Date: 2026-12-22 02:14:05 +01:00" in lines
    assert "- Series: harvest-mod" in lines
    assert "- Game version: 1.21.1.1" in lines
    assert (
        "- Disk space: 1.3 GB: 6 saves made by tests 1.0 GB, 2 failure saves 334 MB, "
        "captures 9.0 MB"
    ) in lines


def test_render_disk_space_leaves_out_what_was_not_written(tmp_path: Path):
    one = DiskUsage(test_saves_count=1, test_saves_bytes=167_000_000)
    assert "- Disk space: 167 MB: 1 save made by tests 167 MB\n" in render(
        _run(disk=one), [], tmp_path
    )
    assert "- Disk space: no save or capture written\n" in render(
        _run(disk=DiskUsage()), [], tmp_path
    )


@pytest.mark.parametrize(
    ("size", "text"),
    [
        (0, "0 bytes"),
        (12_345, "12 kB"),
        (400_000, "0.4 MB"),
        (9_949_999, "9.9 MB"),
        (9_950_000, "10 MB"),
        (999_499_999, "999 MB"),
        (999_500_000, "1.0 GB"),
        (1_336_000_000, "1.3 GB"),
    ],
)
def test_format_size(size: int, text: str):
    assert format_size(size) == text


def test_render_failure_capture_or_reason(tmp_path: Path):
    path = tmp_path / "report-files" / "captures" / "a_failure.webp"
    with_image = TestRecord("t::a", "failed", 1.0, failure_capture=path)
    without = TestRecord("t::b", "failed", 1.0, failure_capture_note=f"failed in\n{tmp_path}/x")
    md = render(_run(), [with_image, without], tmp_path)
    link = "[a_failure.webp](<report-files/captures/a_failure.webp>)"
    assert f"Failure capture: {link}" in md
    assert "No failure capture: failed in x" in md
    assert "#### Captures" not in md


def _retried(**last) -> TestRecord:
    first = TestRecord(
        nodeid="tests/test_mod.py::test_event",
        outcome="failed",
        duration=12.3,
        commands=["trigger_event my_mod.1"],
        error="AssertionError: no event",
        game_errors=["first try"],
    )
    return TestRecord(
        nodeid="tests/test_mod.py::test_event",
        duration=8.1,
        commands=["trigger_event my_mod.1"],
        fresh_save=FreshSave(status="reloaded", duration=40.0),
        attempt=2,
        earlier_attempts=[first],
        **last,
    )


def _retry_run(retries: int = 1) -> RunInfo:
    return RunInfo("0.3.0", "s", "1066.9.15", "1066.9.15", retries=retries)


def test_render_flaky_test_shows_every_attempt(tmp_path: Path):
    md = render(_retry_run(), [_retried(outcome="flaky", last_outcome="passed")], tmp_path)

    assert "- Results: 0 passed, 0 failed, 0 skipped, 0 error, 1 flaky" in md
    assert "- Retries: up to 1 per test (1 test tried again, 1 flaky, 40 s of reloads)" in md
    assert md.count("### `tests/test_mod.py::test_event`") == 1
    assert "Status: flaky (passed on attempt 2, after 1 failed attempt)" in md
    first, second = md.split("#### Attempt 1: failed (12.30 s)")[1].split(
        "#### Attempt 2: passed (8.10 s)"
    )
    assert "AssertionError: no event" in first
    assert "##### Game errors" in first
    assert "Fresh save: reloaded in 40 s" in second
    assert "AssertionError" not in second


def test_render_test_that_failed_every_attempt(tmp_path: Path):
    record = _retried(outcome="failed", error="AssertionError: still no event")
    md = render(_retry_run(2), [record], tmp_path)
    assert "- Results: 0 passed, 1 failed, 0 skipped, 0 error\n" in md
    assert "(1 test tried again, 0 flaky, 40 s of reloads)" in md
    assert "Status: failed (2 attempts)" in md
    assert "#### Attempt 2: failed (8.10 s)" in md
    assert "AssertionError: still no event" in md


def test_render_retries_line_only_with_the_option(tmp_path: Path):
    passed = TestRecord(nodeid="t.py::test_a", outcome="passed", duration=1.0)
    assert "- Retries: up to 1 per test (none needed)" in render(_retry_run(), [passed], tmp_path)
    md = render(_retry_run(0), [passed], tmp_path)
    assert "Retries" not in md
    assert "Status: passed (1.00 s)" in md


# --- results.json -------------------------------------------------------------------------
STARTED = datetime(2026, 12, 23, 18, 30, 5, tzinfo=timezone(timedelta(hours=1)))


def _run_info(**changes) -> RunInfo:
    values = {
        "puppetking_version": "0.4.0",
        "save": "Test_1066_09_15",
        "start_date": None,
        "end_date": None,
        "game_version": "1.21.2",
        "started_at": STARTED,
        "mods": ["mod/a.mod"],
    }
    return RunInfo(**{**values, **changes})


def test_results_hold_the_run_and_its_tests(tmp_path):
    failed = TestRecord("t.py::b", "failed", 1.0, error_line="AssertionError: b")
    flaky = TestRecord("t.py::c", "flaky", 1.0, attempt=2, last_outcome="passed")
    flaky.earlier_attempts = [TestRecord("t.py::c", "failed", 1.0, error_line="first try")]
    cut = TestRecord("t.py::d", "passed", 1.0, finished=False)
    path = tmp_path / "results.json"
    tests = [TestRecord("t.py::a", "passed", 1.0), failed, flaky, cut]
    assert write_results(path, _run_info(stopped=True), tests, tmp_path) is None
    assert json.loads(path.read_text(encoding="utf-8")) == {
        "format": 1,
        "puppetking_version": "0.4.0",
        "game_version": "1.21.2",
        "date": "2026-12-23T18:30:05+01:00",
        "save": "Test_1066_09_15",
        "mods": ["mod/a.mod"],
        "stopped": True,
        "tests": [
            {"test": "t.py::a", "status": "passed", "flaky": False, "error": None},
            {
                "test": "t.py::b",
                "status": "failed",
                "flaky": False,
                "error": "AssertionError: b",
            },
            {"test": "t.py::c", "status": "passed", "flaky": True, "error": "first try"},
        ],
    }
    assert [test.flaky for test in read_results(tmp_path).tests] == [False, False, True]


def test_results_have_no_personal_path(tmp_path):
    out = tmp_path / "out"
    error = f"no {out / 'x.ck3'} nor {Path.home() / 'secret'} nor C:\\Users\\Someone\\y.txt"
    tests = [
        TestRecord("t.py::a[C:\\Users\\Someone\\x]", "failed", 1.0, error_line=error),
        TestRecord("t.py::a[D:\\Other\\x]", "passed", 1.0),
    ]
    run = _run_info(save="C:\\Users\\Someone\\Test", mods=["C:\\Users\\Someone\\a.mod"])
    write_results(out / "results.json", run, tests, out)
    text = (out / "results.json").read_text(encoding="utf-8")
    assert "Someone" not in text
    assert str(Path.home() / "secret") not in text
    assert tmp_path.name not in text
    results = read_results(out)
    assert results.save == "Test"
    assert [test.test for test in results.tests] == ["t.py::a[<abs>/x]", "t.py::a[<abs>/x] (2)"]


@pytest.mark.parametrize(
    ("text", "clean"),
    [
        (r"no D:\Jane Doe\my mods\a.mod here", "no <abs>/a.mod here"),
        (r"no 'D:\\Doe, Jane\\x\\a b.txt'", "no '<abs>/a b.txt'"),
        ("no D:/Jane Doe/x/a.ck3", "no <abs>/a.ck3"),
        (r"no \\nas\Jane Doe\a.ck3", "no <abs>/a.ck3"),
        (r"no D:\Jane's files (old)\a.ck3", "no <abs>/a.ck3"),
        (r"(D:\Jane Doe\a.txt) and b/c", "(<abs>/a.txt) and b/c"),
        (r"D:\Jane Doe\a.txt and b/c", "<abs>/a.txt and b/c"),
        (r"D:\Jane Doe\a.py:12: gold/month", "<abs>/a.py:12: gold/month"),
        ("see https://example.com/a b/c", "see https://example.com/a b/c"),
        (r"pattern \\d and \\w", r"pattern \\d and \\w"),
    ],
)
def test_results_leave_out_folders_with_spaces(tmp_path, text, clean):
    tests = [TestRecord(f"t.py::a[{text}]", "failed", 1.0, error_line=text)]
    write_results(tmp_path / "results.json", _run_info(mods=[text]), tests, tmp_path)
    results = read_results(tmp_path)
    assert results.tests[0].error == clean
    assert results.tests[0].test == f"t.py::a[{clean}]"
    assert results.mods == (clean,)


def test_results_ignore_object_addresses_and_cut_long_errors(tmp_path):
    tests = [
        TestRecord("a", "failed", 1.0, error_line="assert <G object at 0x7F12AB34CD> is None"),
        TestRecord("b", "failed", 1.0, error_line="x" * 1000),
    ]
    write_results(tmp_path / "results.json", _run_info(), tests, tmp_path)
    first, second = read_results(tmp_path).tests
    assert first.error == "assert <G object at 0x...> is None"
    assert len(second.error) == 300


@pytest.mark.parametrize(
    ("text", "line"),
    [
        ("", None),
        ("\n  first  one\nsecond", "first one"),
        ("2 of 3 checks failed:\n\n  1. gold\n  2. age", "2 of 3 checks failed: 1. gold"),
        ("alone:", "alone:"),
    ],
)
def test_error_line(text, line):
    assert error_line(text) == line


def test_results_of_earlier_runs_are_kept(tmp_path):
    path = tmp_path / "results.json"
    write_results(path, _run_info(save="one"), [], tmp_path)
    second = write_results(path, _run_info(save="two"), [], tmp_path)
    third = write_results(path, _run_info(save="three"), [], tmp_path)
    assert second.name == "results-20261223-183005.json"
    assert third.name == "results-20261223-183005-2.json"
    assert [read_results(p).save for p in (second, third, path)] == ["one", "two", "three"]
    assert len(list(tmp_path.iterdir())) == 3


def test_an_unreadable_results_file_is_kept_too(tmp_path):
    path = tmp_path / "results.json"
    path.write_text("mine", encoding="utf-8")
    kept = write_results(path, _run_info(), [], tmp_path)
    assert kept.read_text(encoding="utf-8") == "mine"


def test_a_failed_write_leaves_the_earlier_results(tmp_path, monkeypatch):
    path = tmp_path / "results.json"
    write_results(path, _run_info(save="one"), [], tmp_path)

    def refuse(*_args):
        raise PermissionError("in use")

    monkeypatch.setattr("puppetking.run_results.os.rename", refuse)
    with pytest.raises(PermissionError):
        write_results(path, _run_info(save="two"), [], tmp_path)
    assert read_results(path).save == "one"
    assert len(list(tmp_path.iterdir())) == 1


def _silence_line(tmp_path: Path, *silences: LogSilence) -> str | None:
    run = RunInfo("0.4.0", "s", "1066.9.15", "1067.9.15", silences=list(silences))
    lines = [line for line in render(run, [], tmp_path).splitlines() if "debug.log" in line]
    assert len(lines) <= 1
    return lines[0] if lines else None


def test_report_says_from_which_step_debug_log_was_silent(tmp_path: Path):
    advance = LogPlace("advance 360", "t.py::a", 2)
    missing = (
        "Console replies and log lines are missing there; game errors are still complete."
    )
    assert _silence_line(tmp_path, LogSilence(advance)) == (
        f"- debug.log: silent from step 2 of `t.py::a` (`advance 360`) to the end. {missing}"
    )
    assert _silence_line(
        tmp_path,
        LogSilence(advance, advance),
        LogSilence(LogPlace("observe", "t.py::b", 1), LogPlace("save x", "t.py::b", 3)),
    ) == (
        "- debug.log: silent during step 2 of `t.py::a` (`advance 360`), then from step 1 of "
        f"`t.py::b` (`observe`) to step 3 of `t.py::b` (`save x`). {missing}"
    )
    assert _silence_line(tmp_path, LogSilence(LogPlace("step 3: advance = 90"))) == (
        f"- debug.log: silent from `step 3: advance = 90` to the end. {missing}"
    )


def test_report_without_silence_says_nothing_of_debug_log(tmp_path: Path):
    assert _silence_line(tmp_path) is None


def test_render_remarks_of_ck3_tiger(tmp_path: Path):
    def remark(key: str, message: str) -> tiger.Remark:
        return tiger.Remark("error", "strong", key, message, (tiger.Place("events/a.txt", 4),))

    remarks = [
        remark("first", "```\n# Not a title <b> `x`"),
        remark("second", r'see "C:\Users\Jane Doe\mod\a.txt"'),
        *(remark(f"more-{n}", "again") for n in range(20)),
    ]
    mod = tiger.ModCheck("mod/x.mod", "My mod", tuple(remarks))
    info = RunInfo(
        puppetking_version="0.2.0",
        save="S",
        start_date=None,
        end_date=None,
        loading_errors=["an error of the game"],
        tiger=tiger.TigerCheck((mod,), "1.21.0", "1.21.2"),
    )
    md = render(info, [], tmp_path)
    start = md.index("\n## Mod files checked by ck3-tiger\n")
    section = md[start : md.index("\n## Game errors during loading\n")]
    assert "an error of the game" not in section
    assert "\n````text\n" in section and section.endswith("\n````\n")
    assert "\n# Not a title" not in section and "] first: ``` # Not a title" in section
    assert "come from ck3-tiger, not from the game, and can be wrong" in section
    assert "Jane" not in md and "<abs>/a.txt" in section
    assert section.count("  [error, strong]") == 20 and "... and 2 more." in section
    info.tiger = None
    assert "ck3-tiger" not in render(info, [], tmp_path)
