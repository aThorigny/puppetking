"""Offline tests for the HTML report generator."""

from __future__ import annotations

import base64
import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from puppetking.guardian import Report
from puppetking.report import DiskUsage, FreshSave, RunInfo, TestRecord
from puppetking.report_html import render_html, report_data, write_html_report
from puppetking.trace import TraceCommand, TraceStep

HOSTILE = "<img src=x onerror=alert(1)></script><script>alert(2)</script><!-- {{CSP}} & \"q\" 'q'"


def _run(**fields) -> RunInfo:
    values = {
        "puppetking_version": "0.3.0",
        "save": "MyMod_Test_1066",
        "start_date": "1066.9.15",
        "end_date": "1066.10.18",
    }
    return RunInfo(**{**values, **fields})


def _step(number: int = 1, kind: str = "run", label: str = "effect x = 1", **fields) -> TraceStep:
    return TraceStep(number=number, kind=kind, label=label, **{"duration": 1.5, **fields})


def _test(name: str = "test_event", outcome: str = "passed", **fields) -> TestRecord:
    return TestRecord(nodeid=f"tests/test_mod.py::{name}", outcome=outcome, duration=2.0, **fields)


def _embedded(page: str) -> dict:
    """Read the data block the way a browser does: up to the first ``</script``."""
    start = page.index('id="report-data">') + len('id="report-data">')
    return json.loads(page[start : page.index("</script", start)])


def test_file_written_and_data_matches_records(tmp_path: Path):
    run = _run(
        series="my-mod",
        started_at=datetime(2026, 12, 22, 2, 14, tzinfo=timezone(timedelta(hours=1))),
        game_version="1.21.1.1",
        total_seconds=95.0,
        estimate="estimated about 2 min",
        disk=DiskUsage(
            test_saves_count=6,
            test_saves_bytes=1_002_000_000,
            captures_count=3,
            captures_bytes=900_000,
        ),
        guardian=Report(restored=["console_history.txt"]),
    )
    failed = _test(
        outcome="failed",
        error="AssertionError: boom",
        steps=[_step(1), _step(2, "advance", "advance 30", slow=True)],
        failed_step=2,
        failure_capture=tmp_path / "out" / "report-files" / "captures" / "a b#1_failure.webp",
        failure_save=tmp_path / "out" / "failure_test_event_001.ck3",
        fresh_save=FreshSave(status="reloaded", duration=38.0),
    )

    path = write_html_report(tmp_path / "out" / "report.html", run, [failed, _test("test_ok")])
    data = _embedded(path.read_text(encoding="utf-8"))

    assert path == tmp_path / "out" / "report.html"
    assert data["run"]["series"] == "my-mod"
    assert data["run"]["started_at"] == "2026-12-22T02:14:00+01:00"
    assert data["run"]["game_version"] == "1.21.1.1"
    assert data["run"]["seconds"] == 95.0
    assert data["run"]["guardian"]["restored"] == ["console_history.txt"]
    # A part without any file is left out.
    assert data["run"]["disk"] == [
        {"key": "saves", "count": 6, "bytes": 1_002_000_000},
        {"key": "captures", "count": 3, "bytes": 900_000},
    ]
    first, second = data["tests"]
    assert (first["name"], first["file"]) == ("test_event", "tests/test_mod.py")
    assert first["outcome"] == "failed"
    assert first["error"] == "AssertionError: boom"
    assert (first["failed_step"], first["failed_label"], first["step_count"]) == (
        2,
        "advance 30",
        2,
    )
    assert first["failed_in_step"] is False
    assert first["slow"] is True
    assert first["fresh_save"] is True
    assert first["failure_capture"] == {
        "name": "a b#1_failure.webp",
        "href": "report-files/captures/a%20b%231_failure.webp",
    }
    assert first["failure_save"] == "failure_test_event_001.ck3"
    assert (second["name"], second["failed_step"], second["slow"]) == ("test_ok", None, False)


@pytest.mark.parametrize("text", [HOSTILE, "測試 événement", "line\u2028sep", "lone \ud800"])
def test_texts_cannot_leave_the_data_block(tmp_path: Path, text: str):
    run = _run(save=text, series=text, launch_error=text, loading_errors=[text])
    test = _test(
        text,
        "error",
        error=text,
        steps=[_step(label=text, commands=[TraceCommand(text=text, reply=text)])],
        failed_step=1,
        failure_capture_note=text,
        failure_save_note=text,
        skip_reason=text,
    )

    page = write_html_report(tmp_path / "report.html", run, [test]).read_text(encoding="utf-8")
    plain = render_html(_run(), [], tmp_path)

    assert _embedded(page)["tests"][0]["error"] == text
    assert _embedded(page)["run"]["launch_error"] == text
    assert page.count("<script") == plain.count("<script") == 2
    assert page.count("</script") == plain.count("</script") == 2
    assert "<img" not in page
    assert "<!-- {{" not in page


def test_page_builds_no_html_from_strings(tmp_path: Path):
    page = render_html(_run(), [], tmp_path)
    script = page[page.rindex("<script>") :]

    for unsafe in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval("):
        assert unsafe not in script


def test_policy_allows_only_the_page_own_script_and_style(tmp_path: Path):
    page = write_html_report(tmp_path / "report.html", _run(), []).read_bytes().decode("utf-8")
    policy = re.search(r'Content-Security-Policy" content="([^"]+)"', page)[1]

    assert "\r" not in page
    assert "default-src 'none'" in policy
    assert "unsafe" not in policy
    for tag in ("script", "style"):
        source = re.search(rf"<{tag}>(.*?)</{tag}>", page, re.DOTALL)[1]
        digest = base64.b64encode(hashlib.sha256(source.encode()).digest()).decode()
        assert f"{tag}-src 'sha256-{digest}'" in policy


def test_no_remote_resource_and_logo_credit(tmp_path: Path):
    page = render_html(_run(), [_test()], tmp_path)

    assert not re.search(r"""(?:src|href)\s*=\s*["']?\s*(?:https?:)?//""", page)
    assert not re.search(r"url\(|@import|fetch\(|XMLHttpRequest|WebSocket", page)
    assert "Lorc" in page and "game-icons.net" in page and "CC BY 3.0" in page


def test_paths_are_cleaned(tmp_path: Path):
    home = Path.home() / "secret-folder" / "mod.txt"
    inside = tmp_path / "captures" / "shot.png"
    outside = tmp_path.parent / "elsewhere" / "shot.png"
    climbing = tmp_path / ".." / "elsewhere" / "shot.png"
    run = _run(
        launch_error=f"no file {home}",
        loading_errors=[f"bad {home}"],
        guardian=Report(moved=[tmp_path / "a.ck3"], anomalies=[f"left {home}"]),
    )
    test = _test(
        outcome="failed", error=f"see {inside} and {home}", captures=[inside, outside, climbing]
    )

    page = render_html(run, [test], tmp_path)
    data = _embedded(page)

    assert str(Path.home()) not in page
    assert json.dumps(str(Path.home()))[1:-1] not in page
    assert str(tmp_path) not in page
    assert data["tests"][0]["error"].startswith("see captures/shot.png and ~")
    assert data["tests"][0]["captures"] == [
        {"name": "shot.png", "href": "captures/shot.png"},
        {"name": "shot.png", "href": None},
        {"name": "shot.png", "href": None},
    ]
    assert data["run"]["guardian"]["moved"] == ["a.ck3"]


def test_run_without_any_test(tmp_path: Path):
    data = _embedded(render_html(_run(total_seconds=float("nan")), [], tmp_path))

    assert data["tests"] == []
    assert data["run"]["seconds"] is None
    assert data["run"]["disk"] is None
    assert data["run"]["started_at"] is None


def test_game_not_started(tmp_path: Path):
    run = _run(
        start_date=None,
        end_date=None,
        launch_error="PilotError: Ironman save",
        guardian_unavailable="the game did not start",
    )
    data = _embedded(render_html(run, [_test(outcome="error", error="PilotError")], tmp_path))

    assert data["run"]["launch_error"] == "PilotError: Ironman save"
    assert data["run"]["guardian"]["note"] == "the game did not start"
    assert data["tests"][0]["outcome"] == "error"


def test_skip_reason_and_expected_failures_keep_their_outcome(tmp_path: Path):
    tests = [
        _test("test_a", "skipped", skip_reason="needs an AI count"),
        _test("test_b", "xfailed"),
        _test("test_c", "xpassed"),
    ]
    data = _embedded(render_html(_run(), tests, tmp_path))["tests"]

    assert [t["outcome"] for t in data] == ["skipped", "xfailed", "xpassed"]
    assert data[0]["skip_reason"] == "needs an AI count"


def test_long_texts_and_lists_are_cut(tmp_path: Path):
    run = _run(loading_errors=[f"line {i}" for i in range(60)])
    data = report_data(run, [_test(outcome="failed", error="x" * 5000)], tmp_path)

    assert len(data["run"]["loading_errors"]["shown"]) == 50
    assert data["run"]["loading_errors"]["more"] == 10
    assert data["tests"][0]["error"].endswith("... (1000 more characters)")


def test_large_run_stays_small(tmp_path: Path):
    commands = [TraceCommand(text="tick_day 1", reply="Game ticked 1 days.", reply_status="found")]
    steps = [_step(n, commands=commands, log=["a line of debug.log"] * 20) for n in range(1, 11)]
    tests = [_test(f"test_{n}", steps=steps) for n in range(500)]

    path = write_html_report(tmp_path / "report.html", _run(), tests)

    assert path.stat().st_size < 10_000_000


def test_commands_to_search_leave_out_probes_and_repeats(tmp_path: Path):
    test = _test(
        commands=["effect a = 1", "effect debug_log_date = yes", "effect a = 1", "run x.txt"],
        command_probes=[False, True],
        steps=[_step(label="effect a = 1"), _step(2, label="never confirmed"), _step(3, "save")],
    )
    data = report_data(_run(), [test], tmp_path)

    assert data["tests"][0]["commands"] == [
        "effect a = 1",
        "run x.txt",
        "never confirmed",
    ]


def test_summary_of_a_failed_test(tmp_path: Path):
    run = _run(game_version="1.21.1.1")
    test = _test(
        outcome="failed",
        error=f"assert ``` in {Path.home() / 'mod.txt'}",
        steps=[_step(1), _step(2, "save", "save after", date_after="1066.10.18")],
        failed_step=2,
        game_errors=[f"bad file {tmp_path / 'x.txt'}"],
        failure_capture=tmp_path / "shot.webp",
    )
    summary = report_data(run, [test, _test("test_ok")], tmp_path)["tests"]

    assert summary[1]["summary"] is None
    assert summary[0]["summary"] == (
        "`tests/test_mod.py::test_event`: failed\n"
        "\n"
        "- Game version: 1.21.1.1\n"
        "- Failed in a check after step 2 of 2: `save after`\n"
        "- In-game date: 1066.10.18\n"
        "\n"
        "Error:\n"
        "\n"
        "````text\n"
        f"assert ``` in {summary[0]['error'].removeprefix('assert ``` in ')}\n"
        "````\n"
        "\n"
        "New game errors:\n"
        "\n"
        "```text\n"
        "bad file x.txt\n"
        "```\n"
    )
    assert str(Path.home()) not in summary[0]["summary"]
    assert "shot.webp" not in summary[0]["summary"]


def test_summary_without_step_or_version(tmp_path: Path):
    test = _test(outcome="error", error=None)

    assert report_data(_run(), [test], tmp_path)["tests"][0]["summary"] == (
        "`tests/test_mod.py::test_event`: error\n\n- Game version: unknown\n"
    )
