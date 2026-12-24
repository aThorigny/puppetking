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
from puppetking.keep_open import KeptOpen
from puppetking.report import DiskUsage, FreshSave, RunInfo, TestRecord
from puppetking.report_html import render_html, report_data, write_html_report
from puppetking.trace import LogPlace, LogSilence, TraceCommand, TraceStep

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
    assert "icon by Lorc (https://game-icons.net/1x1/lorc/puppet.html), CC BY 3.0" in page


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
    assert data["tests"][0]["error"].startswith(f"see {Path('captures', 'shot.png')} and ~")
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


def _entries(test: TestRecord, output_dir: Path) -> list[dict]:
    return report_data(_run(), [test], output_dir)["tests"][0]["steps"]


def test_step_fields_and_images(tmp_path: Path):
    before = tmp_path / "report-files" / "captures" / "event" / "001 before.webp"
    after = tmp_path / "report-files" / "captures" / "event" / "001.webp"
    step = _step(
        kind="save",
        label="save after",
        usual=1.0,
        slow=True,
        date_before="1066.9.15",
        date_after="1066.9.16",
        steps=("event", "month"),
        commands=[
            TraceCommand(text="save after", reply="", reply_status="found"),
            TraceCommand(text="effect debug_log_date = yes", probe=True, reply_status="missing"),
        ],
        log=["a"],
        log_left_out=2,
        game_errors=["bad"],
        saved_file=tmp_path / "after.ck3",
        saved_bytes=167_000_000,
        image_before=before,
        image_after=after,
    )

    assert _entries(_test(steps=[step]), tmp_path) == [
        {
            "number": 1,
            "kind": "save",
            "label": "save after",
            "seconds": 1.5,
            "usual": 1.0,
            "slow": True,
            "from": "1066.9.15",
            "to": "1066.9.16",
            "path": ["event", "month"],
            "commands": [
                {"text": "save after", "status": "found", "reply": ""},
                {"text": "effect debug_log_date = yes", "status": "missing", "probe": True},
            ],
            "log": ["a"],
            "log_more": 2,
            "game_errors": ["bad"],
            "file": "after.ck3",
            "file_bytes": 167_000_000,
            "before": "report-files/captures/event/001%20before.webp",
            "after": "report-files/captures/event/001.webp",
        }
    ]


def test_step_without_images_or_outside_the_folder(tmp_path: Path):
    outside = tmp_path.parent / "elsewhere.webp"
    step = _step(ok=False, error="PilotError: boom", phase="setup", image_after=outside, result="")

    assert _entries(_test(steps=[step]), tmp_path) == [
        {
            "number": 1,
            "kind": "run",
            "label": "effect x = 1",
            "seconds": 1.5,
            "failed": True,
            "error": "PilotError: boom",
            "phase": "setup",
            "result": "",
        }
    ]


def test_step_of_zero_seconds_keeps_its_duration(tmp_path: Path):
    entry = _entries(_test(steps=[_step(duration=0.0, usual=0.0)]), tmp_path)[0]

    assert (entry["seconds"], entry["usual"]) == (0.0, 0.0)
    assert "seconds" not in _entries(_test(steps=[_step(duration=None)]), tmp_path)[0]


def test_plain_assert_adds_an_entry_before_the_teardown_steps(tmp_path: Path):
    steps = [_step(1), _step(2), _step(3, phase="teardown")]
    test = _test(outcome="failed", error="assert 1 == 2", steps=steps, failed_step=2)

    entries = _entries(test, tmp_path)

    assert [e["kind"] for e in entries] == ["run", "run", "failure", "run"]
    assert entries[2] == {"kind": "failure"}


def test_failure_inside_a_step_adds_no_entry(tmp_path: Path):
    steps = [_step(1), _step(2, ok=False), _step(3, phase="teardown")]
    test = _test(outcome="failed", steps=steps, failed_step=2, failed_in_step=True)

    assert [e["kind"] for e in _entries(test, tmp_path)] == ["run", "run", "run"]


def test_failure_before_any_step_comes_first(tmp_path: Path):
    late = _test(outcome="error", steps=[_step(phase="teardown")])

    assert [e["kind"] for e in _entries(_test(outcome="failed"), tmp_path)] == ["failure"]
    assert [e["kind"] for e in _entries(late, tmp_path)] == ["failure", "run"]
    assert _entries(_test(outcome="skipped"), tmp_path) == []


def test_late_errors_are_those_of_no_step(tmp_path: Path):
    steps = [_step(1, game_errors=["a"]), _step(2, game_errors=["b"])]
    test = _test(steps=steps, game_errors=["a", "b", "a", "c"])
    cut = _test(steps=[_step(game_errors=["a"], game_errors_left_out=3)], game_errors=["a", "z"])

    data = report_data(_run(), [test, cut], tmp_path)["tests"]

    assert data[0]["late_errors"] == {"shown": ["a", "c"], "more": 0}
    assert data[1]["late_errors"] == {"shown": [], "more": 0}


def test_start_of_the_test_and_capture_mode(tmp_path: Path):
    run = _run(trace_mode="on", trace_note="captures stopped after 3 errors")
    tests = [
        _test("test_a", uses_game=True, fresh_save=FreshSave(status="reloaded"), images="kept"),
        _test("test_b", uses_game=True, previous_test="tests/test_mod.py::test_a"),
    ]
    data = report_data(run, tests, tmp_path)

    assert data["run"]["trace_mode"] == "on"
    assert data["run"]["trace_note"] == "captures stopped after 3 errors"
    assert data["tests"][0]["fresh_save_status"] == "reloaded"
    assert data["tests"][0]["images"] == "kept"
    assert data["tests"][1]["previous_test"] == "tests/test_mod.py::test_a"


def test_two_hundred_steps(tmp_path: Path):
    test = _test(steps=[_step(n) for n in range(1, 201)])

    assert len(_embedded(render_html(_run(), [test], tmp_path))["tests"][0]["steps"]) == 200


def test_captures_to_play_only_when_the_test_has_some(tmp_path: Path):
    image = tmp_path / "report-files" / "captures" / "a" / "000.webp"
    with_images = _test("test_a", steps=[_step(image_before=image, image_after=image)])
    start_only = _test("test_b", image_start=image)
    without = _test("test_c", steps=[_step()], images="deleted")

    data = report_data(_run(), [with_images, start_only, without], tmp_path)["tests"]

    href = "report-files/captures/a/000.webp"
    assert (data[0]["steps"][0]["before"], data[0]["steps"][0]["after"]) == (href, href)
    assert data[1]["image_start"] == href
    # The page offers the slideshow from these three fields only.
    assert data[2]["image_start"] is None
    assert not {"before", "after"} & set(data[2]["steps"][0])


def test_every_attempt_of_a_retried_test_has_its_entry(tmp_path: Path):
    first = _test(outcome="failed", error="AssertionError: not this time")
    last = _test(
        outcome="flaky", last_outcome="passed", attempt=2, earlier_attempts=[first]
    )
    kept = KeptOpen("t.py::test_x", 75.0, "you pressed Enter")
    data = report_data(_run(retries=1, kept_open=kept), [_test("test_a"), last], tmp_path)

    plain, failed, flaky = data["tests"]
    assert "attempt" not in plain
    assert (failed["attempt"], failed["superseded"], failed["outcome"]) == (1, True, "failed")
    assert (flaky["attempt"], flaky["superseded"], flaky["outcome"]) == (2, False, "flaky")
    assert "not this time" in failed["summary"]
    assert flaky["summary"] is None
    assert "1 flaky" in data["run"]["retries"]
    assert data["run"]["kept_open"]["ended_by"] == "you pressed Enter"
    assert report_data(_run(), [], tmp_path)["run"]["retries"] is None


def test_silence_of_debug_log(tmp_path: Path):
    place = LogPlace(f"run {tmp_path / 'x.txt'}", "tests/test_mod.py::test_event", 2)
    text = report_data(_run(silences=[LogSilence(place)]), [_test()], tmp_path)["run"][
        "log_silence"
    ]
    assert text.startswith("silent from step 2 of tests/test_mod.py::test_event (run x.txt) to")
    assert str(tmp_path) not in text
    assert report_data(_run(), [_test()], tmp_path)["run"]["log_silence"] is None
