"""Offline unit tests for series events, milestones and the Discord notifier.

``urlopen`` is always replaced: these tests never make a network call.
"""

from __future__ import annotations

import io
import json
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import puppetking
from puppetking import notify as notify_mod
from puppetking import stall as stall_mod
from puppetking import status as status_mod
from puppetking import timing
from puppetking.notify import (
    DiscordNotifier,
    SeriesEvent,
    check_milestones,
    discord_message,
)
from puppetking.series import Series
from puppetking.timing import Journal, StepRecord

_NOW = datetime(2026, 12, 17, 10, 0, 5, tzinfo=timezone(timedelta(hours=1)))
_HOOK = "https://discord.com/api/webhooks/123456789012345678/SeCrEtToKeN_abcdefghijklmnop"
_TOKEN = "SeCrEtToKeN_abcdefghijklmnop"  # noqa: S105  fake token for tests


class _Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


class _Response:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self) -> bytes:
        return b""


class _FakeTimer:
    def __init__(self, interval, function) -> None:
        self.function = function
        self.daemon = False

    def start(self) -> None:
        pass

    def cancel(self) -> None:
        pass


@pytest.fixture
def clock(monkeypatch) -> _Clock:
    c = _Clock()
    monkeypatch.setattr(timing, "_clock", c)
    monkeypatch.setattr(timing, "_now", lambda: _NOW)
    monkeypatch.setattr(status_mod, "current_process_start", lambda: 1.0)
    return c


@pytest.fixture
def sent(monkeypatch) -> list:
    calls: list = []

    def _fake_urlopen(request, timeout=None):
        calls.append((request, timeout))
        return _Response()

    monkeypatch.setattr(notify_mod, "_urlopen", _fake_urlopen)
    return calls


def _scenario_rec(name: str, seconds: float, run: str) -> StepRecord:
    return StepRecord(
        id=0,
        parent=None,
        at="2026-12-16T10:00:00+01:00",
        kind="scenario",
        label=name,
        seconds=seconds,
        ok=True,
        pk="0.2.0",
        series="bench",
        run=run,
        scenario=name,
        outcome="passed",
    )


def _journal(tmp_path: Path, records=()) -> Journal:
    journal = Journal(tmp_path / "timings.jsonl")
    for record in records:
        journal.append(record)
    return journal


def _all_output(tmp_path: Path) -> str:
    parts = []
    for path in tmp_path.rglob("*"):
        if path.is_file():
            parts.append(path.read_text(encoding="utf-8", errors="replace"))
    return "\n".join(parts)


# --- events ------------------------------------------------------------------


def test_events_for_a_passing_series(tmp_path, clock):
    events: list[SeriesEvent] = []
    series = Series(
        "bench",
        scenarios=["c1", "c2"],
        journal=_journal(tmp_path),
        on_event=events.append,
        printer=lambda _l: None,
    )
    with series:
        with series.scenario("c1"):
            clock.t = 10.0
        with series.scenario("c2"):
            clock.t = 30.0
    assert [(e.kind, e.scenario) for e in events] == [
        ("series_start", None),
        ("scenario_end", "c1"),
        ("scenario_end", "c2"),
        ("series_end", None),
    ]
    assert all(e.series == "bench" and e.run == "20261217-100005" for e in events)
    assert events[0].data["estimate"] == "no estimate for bench (never measured)"
    assert events[0].data["scenarios"] == 2
    assert events[1].data == {"outcome": "passed", "seconds": 10.0}
    assert events[3].data == {"outcome": "passed", "seconds": 30.0, "done": 2, "failed": 0}


def test_events_for_a_failing_series(tmp_path, clock):
    events: list[SeriesEvent] = []
    series = Series(
        "bench", journal=_journal(tmp_path), on_event=events.append, printer=lambda _l: None
    )
    with pytest.raises(RuntimeError), series:
        with pytest.raises(ValueError), series.scenario("c1"):
            raise ValueError("bad")
        raise RuntimeError("crash")
    assert [(e.kind, e.scenario) for e in events] == [
        ("series_start", None),
        ("scenario_end", "c1"),
        ("failure", "c1"),
        ("failure", None),
        ("series_end", None),
    ]
    assert events[2].data["outcome"] == "failed"
    assert events[-1].data["outcome"] == "failed"
    assert events[-1].data["failed"] == 1


def test_stalled_event(tmp_path, clock, monkeypatch):
    timers: list[_FakeTimer] = []
    monkeypatch.setattr(
        stall_mod, "_thread_timer", lambda i, f: timers.append(_FakeTimer(i, f)) or timers[-1]
    )
    record = StepRecord(
        id=1,
        parent=None,
        at="2026-12-16T10:00:00+01:00",
        kind="save",
        label="save a",
        seconds=10.0,
        ok=True,
        pk="0.2.0",
        series="bench",
        run="old",
        scenario="c1",
    )
    events: list[SeriesEvent] = []
    series = Series(
        "bench",
        journal=_journal(tmp_path, [record]),
        on_event=events.append,
        printer=lambda _l: None,
    )
    with series, series.scenario("c1"):
        series.on_step_start("save", "save a")
        timers[0].function()
        series.on_step_end(None)
    stalled = [e for e in events if e.kind == "stalled"]
    assert len(stalled) == 1
    assert stalled[0].scenario == "c1"
    assert stalled[0].data == {
        "kind": "save",
        "label": "save a",
        "expected_s": 10.0,
        "threshold_s": 130.0,
    }


def test_callback_exception_is_logged_and_ignored(tmp_path, clock):
    def _broken(event):
        raise KeyError("oops")

    out = tmp_path / "out"
    series = Series(
        "bench", output=out, journal=_journal(tmp_path), on_event=_broken, printer=lambda _l: None
    )
    with series, series.scenario("c1"):
        pass
    log = (out / "pilot_log.txt").read_text(encoding="utf-8")
    assert "on_event callback error in series_start: KeyError" in log
    assert "on_event callback error in series_end: KeyError" in log


# --- milestones ------------------------------------------------------------------


@pytest.mark.parametrize("bad", [0, 100, -5, 150])
def test_milestone_out_of_range(bad):
    with pytest.raises(ValueError, match="from 1 to 99"):
        check_milestones([bad])


@pytest.mark.parametrize("bad", [[25.0], [True], ["50"], "25"])
def test_milestone_wrong_type(bad):
    with pytest.raises(TypeError):
        check_milestones(bad)


def test_milestones_sorted_and_deduplicated():
    assert check_milestones((75, 25, 50, 25)) == (25, 50, 75)
    assert check_milestones(()) == ()


def test_milestones_on_scenario_count(tmp_path, clock):
    events: list[SeriesEvent] = []
    series = Series(
        "bench",
        scenarios=["a", "b", "c", "d"],
        journal=_journal(tmp_path),
        on_event=events.append,
        milestones=(25, 50, 75),
        printer=lambda _l: None,
    )
    with series:
        for name in ("a", "b", "c", "d"):
            with series.scenario(name):
                pass
    milestones = [e for e in events if e.kind == "milestone"]
    assert [e.data["percent"] for e in milestones] == [25, 50, 75]
    assert [e.data["done"] for e in milestones] == [1, 2, 3]


def test_milestones_on_estimated_time_fire_once(tmp_path, clock):
    records = []
    for i in range(3):
        records.append(_scenario_rec("long", 300, f"r{i}"))
        records.append(_scenario_rec("short", 100, f"r{i}"))
    events: list[SeriesEvent] = []
    lines: list[str] = []
    series = Series(
        "bench",
        scenarios=["long", "short"],
        journal=_journal(tmp_path, records),
        on_event=events.append,
        milestones=(50, 75),
        printer=lines.append,
    )
    with series:
        with series.scenario("long"):
            pass
        assert [e.data["percent"] for e in events if e.kind == "milestone"] == [50, 75]
        with series.scenario("short"):
            pass
    assert [e.data["percent"] for e in events if e.kind == "milestone"] == [50, 75]
    assert "milestones are off" not in lines[0]


def test_no_milestone_events_when_off_and_hint_printed(tmp_path, clock):
    events: list[SeriesEvent] = []
    lines: list[str] = []
    series = Series(
        "bench",
        scenarios=["a"],
        journal=_journal(tmp_path),
        on_event=events.append,
        printer=lines.append,
    )
    with series, series.scenario("a"):
        pass
    assert not [e for e in events if e.kind == "milestone"]
    assert "milestones=(25, 50, 75)" in lines[0]
    assert "--ck3-milestones 25,50,75" in lines[0]


# --- Discord ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad",
    [
        "http://discord.com/api/webhooks/1/x",
        "https://example.com/api/webhooks/1/SeCrEt",
        "https://discord.com.evil.example/api/webhooks/1/SeCrEt",
    ],
)
def test_webhook_prefix_refused_without_printing_address(bad):
    with pytest.raises(ValueError) as info:
        DiscordNotifier(bad)
    assert bad not in str(info.value)
    assert "SeCrEt" not in str(info.value)


def test_both_discord_hosts_accepted():
    DiscordNotifier("https://discord.com/api/webhooks/1/x")
    DiscordNotifier("https://discordapp.com/api/webhooks/1/x")


def test_webhook_from_environment(monkeypatch):
    assert DiscordNotifier.from_settings(None) is None
    monkeypatch.setenv("PUPPETKING_DISCORD_WEBHOOK", _HOOK)
    assert isinstance(DiscordNotifier.from_settings(None), DiscordNotifier)
    monkeypatch.setenv("PUPPETKING_DISCORD_WEBHOOK", "https://example.com/x")
    with pytest.raises(ValueError):
        Series("bench")


def test_request_headers_mentions_and_length(sent):
    notifier = DiscordNotifier(_HOOK)
    event = SeriesEvent(
        "failure", "@everyone " + "x" * 3000, "r1", "c1", {"outcome": "failed", "seconds": 90}
    )
    notifier.send(event)
    notifier.flush()
    ((request, timeout),) = sent
    assert timeout == 5.0
    assert request.get_method() == "POST"
    assert request.full_url == _HOOK
    assert request.get_header("User-agent") == f"puppetking/{puppetking.__version__}"
    assert request.get_header("Content-type") == "application/json"
    body = json.loads(request.data.decode("utf-8"))
    assert body["allowed_mentions"] == {"parse": []}
    assert len(body["content"]) == 2000


def test_discord_kinds_and_messages():
    def msg(kind, data, scenario=None):
        return discord_message(SeriesEvent(kind, "bench", "r1", scenario, data))

    assert msg("series_start", {}) is None
    assert msg("scenario_end", {"outcome": "passed"}, "c1") is None
    assert msg("series_end", {"outcome": "passed", "seconds": 1200, "done": 3, "failed": 1}) == (
        "Puppet King: series bench finished (3 passed, 1 failed, 20 min)"
    )
    assert msg("failure", {"outcome": "failed", "seconds": 720}, "c1") == (
        "Puppet King: bench / c1 failed after 12 min, see report.md"
    )
    assert msg("stalled", {"label": "save a", "expected_s": 10, "threshold_s": 130}, "c1") == (
        "Puppet King: bench / c1: save a is taking much longer than usual (2 min, usually 10 s)"
    )
    assert msg("milestone", {"percent": 50, "eta_s": 600}) == (
        "Puppet King: series bench is 50% done, about 10 min left"
    )


def test_discord_sends_default_kinds_from_a_series(tmp_path, clock, sent):
    series = Series(
        "bench",
        scenarios=["a", "b"],
        journal=_journal(tmp_path),
        discord_webhook=_HOOK,
        milestones=(50,),
        printer=lambda _l: None,
    )
    with series:
        with pytest.raises(ValueError), series.scenario("a"):
            raise ValueError("C:\\Users\\someone\\secret.txt")
        with series.scenario("b"):
            pass
    texts = [json.loads(r.data.decode("utf-8"))["content"] for r, _ in sent]
    assert len(texts) == 3
    assert any("failed after" in t for t in texts)
    assert any("50% done" in t for t in texts)
    assert any("finished (1 passed, 1 failed" in t for t in texts)
    assert not any("Users" in t for t in texts)


@pytest.mark.parametrize(
    "error",
    [
        urllib.error.URLError("no network"),
        urllib.error.HTTPError(_HOOK, 429, "Too Many Requests", None, io.BytesIO()),
        TimeoutError("timed out"),
    ],
)
def test_send_failure_logged_without_address(monkeypatch, error):
    logged: list[str] = []

    def _fail(request, timeout=None):
        raise error

    monkeypatch.setattr(notify_mod, "_urlopen", _fail)
    notifier = DiscordNotifier(_HOOK, log=logged.append)
    notifier.send(SeriesEvent("series_end", "bench", "r1", None, {"outcome": "passed"}))
    notifier.flush()
    assert len(logged) == 1
    assert logged[0].startswith("discord notification failed: ")
    assert _TOKEN not in logged[0]
    assert "discord.com" not in logged[0]
    if isinstance(error, urllib.error.HTTPError):
        assert logged[0].endswith("HTTPError 429")


def test_flush_waits_at_most_the_budget(monkeypatch):
    import threading

    release = threading.Event()

    def _slow(request, timeout=None):
        release.wait(2)
        return _Response()

    monkeypatch.setattr(notify_mod, "_urlopen", _slow)
    notifier = DiscordNotifier(_HOOK)
    notifier.send(SeriesEvent("series_end", "bench", "r1", None, {}))
    notifier.flush(timeout=0.05)
    assert len(notifier._threads) == 1
    release.set()
    notifier.flush()
    assert notifier._threads == []


def test_address_never_written_anywhere(tmp_path, clock, sent, monkeypatch, capsys):
    def _fail(request, timeout=None):
        raise urllib.error.HTTPError(_HOOK, 500, "boom", None, io.BytesIO())

    monkeypatch.setattr(notify_mod, "_urlopen", _fail)
    out = tmp_path / "out"
    series = Series(
        "bench",
        scenarios=["a"],
        output=out,
        journal=_journal(tmp_path),
        discord_webhook=_HOOK,
    )
    assert _TOKEN not in repr(series)
    assert _TOKEN not in repr(series._discord)
    with series, pytest.raises(ValueError), series.scenario("a"):
        raise ValueError("bad")
    written = _all_output(tmp_path)
    assert "discord notification failed: HTTPError 500" in written
    assert _TOKEN not in written
    assert "api/webhooks" not in written
    captured = capsys.readouterr()
    assert _TOKEN not in captured.out + captured.err


@pytest.mark.parametrize(
    "address",
    [
        "https://discord.com/api/webhooks/1/abc",
        "HTTPS://DiscordApp.com/api/v10/webhooks/1/abc?wait=true",
        "https:\\/\\/discord.com\\/api\\/webhooks\\/1\\/abc",
        "https://hooks.slack.com/services/T0/B0/abc",
        "https://example.com/my-webhook/abc",
        "discord.com/api/webhooks/1/abc",
    ],
)
def test_hide_webhooks(address):
    assert notify_mod.hide_webhooks(f'sent to "{address}" now') == (
        f'sent to "{notify_mod.WEBHOOK_LABEL}" now'
    )


def test_hide_webhooks_keeps_other_addresses():
    text = "see https://github.com/aThorigny/puppetking/issues, a webhook is optional"
    assert notify_mod.hide_webhooks(text) == text
