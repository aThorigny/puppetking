"""Offline tests for the Markdown report generator."""

from __future__ import annotations

from pathlib import Path

from puppetking.guardian import Report
from puppetking.report import RunInfo, TestRecord, render, write_report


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
    passed_section = next(s for s in sections if s.startswith("tests/test_mod.py::test_observe"))
    failed_section = next(s for s in sections if s.startswith("tests/test_mod.py::test_event"))

    assert "Status: passed (0.42 s)" in passed_section
    assert "`observe`" in passed_section
    assert "`tick_day 1`" in passed_section
    assert "#### Captures" not in passed_section
    assert "#### Error" not in passed_section

    assert "Status: failed (1.50 s)" in failed_section
    assert "#### Commands" not in failed_section
    assert "[failure_20261213_120000_000.png](captures/failure_20261213_120000_000.png)" in (
        failed_section
    )
    assert "#### Error" in failed_section
    assert "AssertionError: expected event did not fire" in failed_section
    assert str(output_dir) not in md


def test_render_omits_game_version_when_unknown(tmp_path: Path):
    run = RunInfo(
        puppetking_version="0.1.1",
        save="s",
        start_date="1066.9.15",
        end_date="1066.9.15",
    )
    md = render(run, [], tmp_path)
    assert "Game version" not in md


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

    assert "[shot.png](shot.png)" in md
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
