"""pytest plugin: drive Crusader Kings III from your own test suite.

Registered by any install of ``puppetking`` through the ``pytest11`` entry point (the
``[pytest]`` extra only adds pytest), so pytest loads it in every project of that
environment. Turn it off with ``-p no:puppetking``, for one run or in ``addopts``.

It adds the ``game`` and ``fresh_save`` markers, a ``game`` fixture and these options:

``--run-game``
    Run the tests that use the game. Without it they are skipped.
``--ck3-save NAME``
    Throwaway save to load (name inside ``save games``, without ``.ck3``).
    Defaults to the ``PUPPETKING_TEST_SAVE`` environment variable.
``--ck3-output DIR``
    Folder for saves and guardian backups, relative to the rootdir
    (default: ``puppetking-results``).
``--ck3-mods NAME``
    Mod descriptor to enable, ``mod/<name>.mod`` (repeat for several mods).
``--ck3-option OPTION``
    Extra command-line option passed to the game (repeat for several).
    Write it with ``=``: ``--ck3-option=-<option>``.
``--ck3-user-dir FOLDER``
    Existing CK3 user folder to use instead of the one in Documents, relative to the
    rootdir.
``--ck3-console-scancode CODE``
    Hardware code of the console key (default: ``0x29``).
``--ck3-no-failure-save``
    Do not save the game when a test fails.
``--ck3-no-failure-capture``
    Do not capture the screen when a test fails (needs the ``[screen]`` extra).
``--ck3-trace {off,on,on-failure}``
    Capture the screen at the start of each game test and after each of its steps.
    ``on-failure`` keeps the images of failed tests only (default: ``off``).
``--ck3-fail-on-errors``
    Fail a test that adds lines to the game's ``error.log``.
``--ck3-fail-on-mod-loading-errors``
    Fail the run when ``error.log`` lines written while loading name a file of a
    mod given with ``--ck3-mods``.
``--ck3-no-tiger``
    Do not check the mod files with ck3-tiger, if it is installed, before the launch.
``--ck3-tiger-baseline FILE``
    Only show the ck3-tiger remarks that are not in this record, saved by
    ``python -m puppetking tiger``.
``--ck3-tiger-stop``
    Do not launch the game when ck3-tiger has a new remark that is an error or a fatal,
    or could not check the mods.
``--ck3-isolation {none,reload}``
    ``reload`` reloads the starting save before every game test, as if each one
    were marked ``fresh_save``. ``none`` (default) reloads only marked tests.
``--ck3-retries N``
    Try a failed game test again, up to N times, each time from the starting save. A
    test that then passes is reported as flaky (default: 0, needs the ``[screen]`` extra).
``--ck3-allow-flaky``
    Do not fail the run because of flaky tests.
``--ck3-keep-open``
    After the first failed game test, leave the game open until you press Enter or quit
    the game (30 minutes at most), then restore your files and end the run.
``--ck3-series NAME``
    Series name in the timing journal (default: name of the pytest root folder).
``--ck3-journal PATH``
    Timing journal to use (default: ``%LOCALAPPDATA%\\puppetking\\timings.jsonl``).
``--ck3-milestones 25,50,75``
    Progress percentages that send a milestone event (off by default).
``--ck3-update-snapshots``
    Write the reference files of ``ck3_snapshot`` that are missing or different.
``--ck3-results FILE``
    Results file to compare with another run (default: ``results.json`` in the output
    folder). The file of the run before is kept under a dated name.
``--ck3-max-runs N``, ``--ck3-max-age-days DAYS``, ``--ck3-max-size SIZE``, ``--ck3-compress``
    Before the launch, clean the files of old runs (off by default).

With ``--run-game``, the pytest session is a :class:`~puppetking.Series` and each
test that uses the game is a scenario: the estimate is printed after collection,
progress lines go through pytest's terminal reporter, ``status.json`` is written in
the output folder, and ``report.md`` shows the step timings. The Discord webhook is
read only from ``PUPPETKING_DISCORD_WEBHOOK``.

Warning: the ``game`` fixture is session-scoped. The game is launched once and every
test that uses it shares the same running game: whatever a test changes (date, console
commands, characters) is still there for the next one. Write tests that do not depend
on their order, or mark a test ``@pytest.mark.fresh_save`` (on a test, a class or a
module) or pass ``--ck3-isolation=reload`` so that the plugin calls ``game.reload()``
before it runs. The first game test is not reloaded when nothing was sent to the game
before it. Reloading runs after class-, module- and session-scoped fixtures (undoing
what they changed in the game) and before function-scoped fixtures. If a reload fails,
the remaining game tests fail at setup without sending anything to the game.

No-code scenarios (``*.ck3test.toml``) are collected as tests that use the ``game``
fixture: see :mod:`puppetking.scenario_pytest`.

Loading this plugin imports no Windows-only module: ``puppetking.game`` is imported
only with ``--run-game``.
"""

from __future__ import annotations

import os
import re
import sys
import time
from collections.abc import Collection, Iterable, Iterator
from contextlib import AbstractContextManager, nullcontext, suppress
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any
from xml.etree import ElementTree

import pytest

from puppetking import __version__, game_queue, keep_open
from puppetking.attempts import run_test
from puppetking.capture_files import CaptureFiles
from puppetking.cleanup import CleanupPolicy
from puppetking.console_key import DEFAULT_CONSOLE_SCANCODE, SCANCODE_HELP, scancode_argument
from puppetking.extras import SCREEN_INSTALL, missing_screen_modules
from puppetking.measured_versions import describe_version
from puppetking.mods import ModDescriptorError, mod_dir, mod_errors
from puppetking.scenario_run import game_files
from puppetking.report import (
    DiskUsage,
    FreshSave,
    RunInfo,
    StepTiming,
    TestRecord,
    write_report,
)
from puppetking.report_html import write_html_report
from puppetking.run_results import RESULTS_FILE, error_line, write_results
from puppetking.tiger import (
    Record,
    TigerCheck,
    TigerError,
    check_before_launch,
    launch_lines,
    launch_record,
    stop_reasons,
)
from puppetking.trace import LogPlace, LogSilence, StepCamera, StepCollector
from puppetking.user_folder import folder_argument

if TYPE_CHECKING:
    from puppetking.game import Game
    from puppetking.guardian import Report
    from puppetking.series import Series

pytest_plugins = ["puppetking.pytest_snapshots"]

SAVE_ENV = "PUPPETKING_TEST_SAVE"
SKIP_REASON = "launches the real game: pass --run-game to run"
FAILURE_SAVE_TIMEOUT = 120
_ERROR_MAX_LINES = 20
_FAILURE_SAVE_MAX_NODEID = 60
RELOAD_STEP = "reload"
FRESH_SAVE_MARKER = "fresh_save"
ISOLATION_MODES = ("none", "reload")
TRACE_MODES = ("off", "on", "on-failure")
# Cautious until the cost of one capture per step is measured in game [?]
TRACE_DEFAULT = "off"


@dataclass
class _SessionState:
    save: str | None = None
    mods: tuple[str, ...] = ()
    game: Game | None = None
    start_date: str | None = None
    end_date: str | None = None
    guardian: Report | None = None
    launch_error: str | None = None
    guardian_unavailable: str | None = None
    failure_count: int = 0
    failure_save_failed: bool = False
    records: dict[str, TestRecord] = field(default_factory=dict)
    errors_seen: int = 0
    loading_errors: list[str] = field(default_factory=list)
    mod_loading_errors: list[str] = field(default_factory=list)
    mod_problems: list[str] = field(default_factory=list)
    pending_errors: list[str] = field(default_factory=list)
    game_closed: bool = False
    shutdown_errors: list[str] = field(default_factory=list)
    just_launched: bool = False
    reload_failed_in: str | None = None
    series: Series | None = None
    series_t0: float | None = None
    estimate: str | None = None
    scenario: AbstractContextManager[None] | None = None
    scenario_nodeid: str | None = None
    scenario_names: dict[str, str] = field(default_factory=dict)
    started_at: datetime = field(default_factory=lambda: datetime.now().astimezone())
    game_version: str | None = None
    failure_save_names: set[str] = field(default_factory=set)
    capture_files: CaptureFiles | None = None
    collector: StepCollector | None = None
    game_tests: dict[str, str | None] = field(default_factory=dict)  # test -> previous one
    last_game_test: str | None = None
    trace_note: str | None = None
    attempts: dict[str, int] = field(default_factory=dict)  # tests tried again only
    attempt_timings: dict[str, int] = field(default_factory=dict)  # attempt -> first timing
    ended: set[str] = field(default_factory=set)  # attempts not cut short by Ctrl+C
    kept_open: keep_open.KeptOpen | None = None
    earlier_reports: list[tuple[str, int, pytest.TestReport]] = field(default_factory=list)
    tiger_record: Record | None = None
    tiger: TigerCheck | None = None


_STATE_KEY: pytest.StashKey[_SessionState] = pytest.StashKey()


def _output_dir(config: pytest.Config) -> Path:
    return config.rootpath / config.getoption("--ck3-output")


def _results_path(config: pytest.Config) -> Path:
    value = config.getoption("--ck3-results")
    return config.rootpath / value if value else _output_dir(config) / RESULTS_FILE


def _error_line(report: pytest.TestReport) -> str | None:
    crash = getattr(report.longrepr, "reprcrash", None)
    return error_line(crash.message if crash is not None else report.longreprtext)


def _run_was_stopped(session: pytest.Session, state: _SessionState) -> bool:
    """Whether some tests did not get to run: Ctrl+C, ``-x``, a collection error..."""
    return session.exitstatus in (
        pytest.ExitCode.INTERRUPTED,
        pytest.ExitCode.INTERNAL_ERROR,
    ) or any(
        _key(state, item.nodeid) not in state.ended for item in getattr(session, "items", ())
    )


def _tail_lines(text: str, limit: int = _ERROR_MAX_LINES) -> str | None:
    lines = text.strip().splitlines()
    if not lines:
        return None
    return "\n".join(lines[-limit:])


def _game_errors(game: object) -> list[str]:
    getter = getattr(game, "errors", None)
    if not callable(getter):
        return []
    try:
        return [line for line in getter() if line.strip()]
    except Exception:  # noqa: BLE001 - reporting must never break a test
        return []


def _steps_inside(
    entry: object, nodeid: str, nodeids: Collection[str]
) -> tuple[str, ...] | None:
    """Return the step names opened inside ``nodeid``, or ``None`` if outside.

    The entry belongs to the first test of ``nodeids`` found in its step path, so a
    step that a test names after another test's node id stays with the first test.
    """
    raw_path = getattr(entry, "step_path", None)
    if raw_path:
        path = tuple(raw_path)
    else:
        step = getattr(entry, "step", None)
        path = (step,) if step else ()
    for index, name in enumerate(path):
        if name in nodeids:
            return path[index + 1 :] if name == nodeid else None
    return None


def _new_errors(state: _SessionState, game: object) -> list[str]:
    """Return the ``error.log`` lines written since the last read and remember the count."""
    errors = _game_errors(game)
    new = list(errors) if len(errors) < state.errors_seen else errors[state.errors_seen :]
    state.errors_seen = len(errors)
    return new


def _attempt_key(nodeid: str, attempt: int) -> str:
    return nodeid if attempt == 1 else f"{nodeid} (attempt {attempt})"


def _key(state: _SessionState, nodeid: str) -> str:
    """Name of the current attempt of a test: its node id, unless it was tried again.

    Records, steps, images, commands and timings are filed under it, so that those of two
    attempts never mix.
    """
    return _attempt_key(nodeid, state.attempts.get(nodeid, 1))


def _record_for(state: _SessionState, nodeid: str) -> TestRecord:
    """Record of the current attempt of a test."""
    key = _key(state, nodeid)
    record = state.records.get(key)
    if record is None:
        record = TestRecord(
            nodeid=nodeid, outcome="passed", duration=0.0, attempt=state.attempts.get(nodeid, 1)
        )
        state.records[key] = record
    return record


def _is_flaky(state: _SessionState, record: TestRecord) -> bool:
    """Whether the last attempt of a test did not fail, after one that did."""
    return (
        record.attempt > 1
        and record.outcome not in ("failed", "error")
        and _attempt_key(record.nodeid, record.attempt) in state.ended
    )


def _flaky_tests(state: _SessionState) -> list[str]:
    last = [state.records.get(_key(state, nodeid)) for nodeid in state.attempts]
    return [record.nodeid for record in last if record is not None and _is_flaky(state, record)]


def _tests_for_report(state: _SessionState) -> list[TestRecord]:
    """One record per test: its last attempt, holding the ones before it."""
    tests: dict[str, TestRecord] = {}
    for record in state.records.values():
        before = tests.pop(record.nodeid, None)
        if before is not None:
            record.earlier_attempts = [*before.earlier_attempts, before]
            before.earlier_attempts = []
        tests[record.nodeid] = record
    for nodeid in state.attempts:
        record = tests.get(nodeid)
        if record is None or record.outcome in ("failed", "error"):
            continue
        if _is_flaky(state, record):
            record.last_outcome, record.outcome = record.outcome, "flaky"
        else:
            record.last_outcome, record.outcome = "interrupted", "failed"
    return list(tests.values())


def _failure_save_name(nodeid: str, index: int) -> str:
    """Build a unique CK3-safe save name for a failed test."""
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "_", nodeid)
    cleaned = re.sub(r"_+", "_", cleaned).strip("_")[:_FAILURE_SAVE_MAX_NODEID].rstrip("_")
    if not cleaned:
        cleaned = "test"
    return f"failure_{cleaned}_{index:03d}"


_PATH_START_RE = re.compile(r"^(?:[A-Za-z]:|[\\/])+")


def _plain_name(text: str, fallback: str) -> str:
    """One-line name that ``Series`` accepts: never refused, path-like starts removed."""
    cleaned = " ".join(text.split())
    cleaned = _PATH_START_RE.sub("", cleaned).strip()
    return cleaned or fallback


def _scenario_name(config: pytest.Config, nodeid: str) -> str:
    from puppetking.timing import clean_label

    try:
        cleaned = clean_label(nodeid, _output_dir(config))
    except Exception:  # noqa: BLE001 - a name must never break a test
        cleaned = nodeid
    return _plain_name(cleaned, "test")


def _series_name(config: pytest.Config) -> str:
    name = config.getoption("--ck3-series") or config.rootpath.name
    return _plain_name(str(name), "pytest")


def _journal_path(config: pytest.Config) -> Path | None:
    value = config.getoption("--ck3-journal")
    if not value:
        return None
    path = Path(value)
    return path if path.is_absolute() else config.rootpath / path


def _parse_milestones(value: str | None) -> tuple[int, ...]:
    from puppetking.notify import check_milestones

    if not value:
        return ()
    try:
        numbers = [int(part) for part in value.split(",") if part.strip()]
        return check_milestones(numbers)
    except (TypeError, ValueError) as exc:
        raise pytest.UsageError(
            f"--ck3-milestones takes whole percentages from 1 to 99, e.g. 25,50,75 ({exc})"
        ) from None


def _cleanup_policy(config: pytest.Config) -> CleanupPolicy:
    runs = config.getoption("--ck3-max-runs")
    age = config.getoption("--ck3-max-age-days")
    try:
        return CleanupPolicy(
            max_runs=None if runs is None else int(runs),
            max_age_days=None if age is None else float(age),
            max_size=config.getoption("--ck3-max-size"),
            compress=config.getoption("--ck3-compress"),
        )
    except ValueError as exc:
        raise pytest.UsageError(
            f"--ck3-max-runs, --ck3-max-age-days or --ck3-max-size: {exc}"
        ) from exc


def _write_line(config: pytest.Config, line: str) -> None:
    tr = config.pluginmanager.get_plugin("terminalreporter")
    if tr is not None:
        tr.write_line(line)
    else:
        sys.stderr.write(line + "\n")


def _plugin_step(game: object, name: str) -> AbstractContextManager[None]:
    """A step that labels commands for ``report.md`` but writes no timing record."""
    untimed = getattr(game, "_step", None)
    if callable(untimed):
        return untimed(name, timed=False)
    return game.step(name)  # type: ignore[attr-defined]


def _game_items(session: pytest.Session) -> list[pytest.Item]:
    return [
        item
        for item in session.items
        if _uses_plugin_game(item) and not item.get_closest_marker("skip")
    ]


def _start_scenario(state: _SessionState, item: pytest.Item) -> None:
    """Open the scenario of ``item`` (after the game is launched, before its reload)."""
    if state.series is None or state.scenario is not None:
        return
    name = state.scenario_names.get(item.nodeid) or _scenario_name(item.config, item.nodeid)
    try:
        scenario = state.series.scenario(name)
        scenario.__enter__()
    except Exception as exc:  # noqa: BLE001 - timing must never break a test
        _write_line(item.config, f"Puppet King timing: {type(exc).__name__}: {exc}")
        return
    state.scenario = scenario
    state.scenario_nodeid = item.nodeid


class _TestFailed(Exception):
    """Marks a scenario as failed when it is closed by the plugin."""


class _GameDidNotStart(Exception):
    """Marks the series as failed when the game never started (keeps estimates clean)."""


def _end_scenario(state: _SessionState, *, interrupted: bool = False) -> None:
    """Close the open scenario with the outcome of its test so far. Never raises.

    ``interrupted`` (Ctrl+C or ``pytest.exit`` during the test) records it as
    interrupted, so a cut-short test never counts as a passed run in the estimates.
    """
    scenario = state.scenario
    if scenario is None:
        return
    nodeid = state.scenario_nodeid
    state.scenario = None
    state.scenario_nodeid = None
    record = state.records.get(_key(state, nodeid)) if nodeid else None
    # A test tried again counts as failed: its longer time must not feed the estimates.
    failed = record is not None and (
        record.outcome in ("failed", "error") or record.attempt > 1
    )
    with suppress(Exception):
        if interrupted:
            scenario.__exit__(KeyboardInterrupt, KeyboardInterrupt(), None)
        elif failed:
            scenario.__exit__(_TestFailed, _TestFailed(), None)
        else:
            scenario.__exit__(None, None, None)


class _RunCollector:
    """Collect per-test results and write the reports when ``--run-game`` is active."""

    def __init__(self, config: pytest.Config) -> None:
        self.config = config

    def _step_for(self, item: pytest.Item) -> AbstractContextManager[None]:
        state = self.config.stash.get(_STATE_KEY, None)
        if state is None or state.game is None or not _uses_plugin_game(item):
            return nullcontext()
        return _plugin_step(state.game, _key(state, item.nodeid))

    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtestloop(self, session: pytest.Session) -> Iterator[None]:
        self._start_trace(session)
        self._start_series(session)
        yield

    def _start_trace(self, session: pytest.Session) -> None:
        state = self.config.stash.get(_STATE_KEY, None)
        if state is None or state.collector is not None:
            return
        output_dir = _output_dir(self.config)
        state.collector = StepCollector(output_dir)
        if self.config.getoption("--ck3-trace") == "off" or not _game_items(session):
            return
        if missing_screen_modules():
            state.trace_note = f"the screen extra is not installed ({SCREEN_INSTALL})"
            _write_line(
                self.config, f"Puppet King: no capture of the steps, {state.trace_note}"
            )
            return
        if state.capture_files is None:
            state.capture_files = CaptureFiles(output_dir)
        state.collector.camera = StepCamera(state.capture_files)

    def _discard_images(self, state: _SessionState, nodeid: str) -> None:
        """With ``on-failure``, delete the images of a finished test that did not fail."""
        collector = state.collector
        if (
            collector is None
            or collector.camera is None
            or self.config.getoption("--ck3-trace") != "on-failure"
        ):
            return
        key = _key(state, nodeid)
        record = state.records.get(key)
        if record is not None and (record.outcome in ("failed", "error") or record.attempt > 1):
            return  # both attempts of a flaky test are worth comparing
        with suppress(Exception):
            collector.camera.discard(key, collector.tests.get(key, []))

    def _start_series(self, session: pytest.Session) -> None:
        state = self.config.stash.get(_STATE_KEY, None)
        if state is None or state.series is not None:
            return
        if session.testsfailed and not self.config.option.continue_on_collection_errors:
            return  # pytest stops on collection errors: no series to record
        items = _game_items(session)
        if not items:
            return  # no game test selected: an empty series would skew the estimates
        try:
            from puppetking.series import Series

            names: list[str] = []
            for item in items:
                name = _scenario_name(self.config, item.nodeid)
                state.scenario_names[item.nodeid] = name
                if name not in names:
                    names.append(name)
            series = Series(
                _series_name(self.config),
                scenarios=names,
                output=_output_dir(self.config),
                journal=_journal_path(self.config),
                printer=lambda line: _write_line(self.config, line),
                milestones=_parse_milestones(self.config.getoption("--ck3-milestones")),
            )
            series._one_launch = True
            state.series_t0 = time.monotonic() - game_queue.waited()
            series.__enter__()
        except pytest.UsageError:
            raise
        except Exception as exc:  # noqa: BLE001 - timing must never break the run
            _write_line(self.config, f"Puppet King timing disabled: {type(exc).__name__}: {exc}")
            return
        state.series = series
        estimate = getattr(series, "_estimate", None)
        if estimate is not None and estimate.known:
            state.estimate = f"estimated {estimate.message}"

    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtest_protocol(self, item: pytest.Item, nextitem: object) -> Iterator[None]:
        del nextitem
        outcome = yield
        state = self.config.stash.get(_STATE_KEY, None)
        if state is not None and state.scenario_nodeid == item.nodeid:
            _end_scenario(state, interrupted=outcome.exception is not None)
        if state is not None and outcome.exception is None:  # keep those of a stopped test
            self._discard_images(state, item.nodeid)

    def _finish_series(self, session: pytest.Session) -> None:
        state = self.config.stash.get(_STATE_KEY, None)
        if state is None or state.series is None:
            return
        series = state.series
        interrupted = bool(
            (session.shouldstop and "Interrupted" in str(session.shouldstop))
            or getattr(session, "_puppetking_interrupted", False)
        )
        _end_scenario(state, interrupted=interrupted)
        with suppress(Exception):
            if interrupted:
                series.__exit__(KeyboardInterrupt, KeyboardInterrupt(), None)
            elif state.launch_error is not None:
                series.__exit__(_GameDidNotStart, _GameDidNotStart(), None)
            elif state.kept_open is not None:  # the time you took is not that of the tests
                series.__exit__(_TestFailed, _TestFailed(), None)
            else:
                series.__exit__(None, None, None)

    def _capture_game_errors(self, item: pytest.Item) -> None:
        state = self.config.stash.get(_STATE_KEY, None)
        if state is None or state.game is None or state.game_closed or not _uses_plugin_game(item):
            return
        errors = _game_errors(state.game)
        if len(errors) < state.errors_seen:
            new = list(errors)
        else:
            new = errors[state.errors_seen :]
        state.errors_seen = len(errors)
        state.pending_errors.extend(new)

    def _apply_game_errors(self, item: pytest.Item, report: pytest.TestReport) -> None:
        state = self.config.stash.get(_STATE_KEY, None)
        if state is None:
            return
        new = state.pending_errors
        state.pending_errors = []
        if not new:
            return
        record = _record_for(state, item.nodeid)
        record.game_errors.extend(new)
        if self.config.getoption("--ck3-fail-on-errors") and report.passed:
            preview = "\n".join(new[:_ERROR_MAX_LINES])
            report.outcome = "failed"
            report.longrepr = (
                f"{len(new)} new line(s) in the game's error.log during {report.when}:\n{preview}"
            )

    def _enter_phase(self, item: pytest.Item, phase: str) -> None:
        state = self.config.stash.get(_STATE_KEY, None)
        if state is None or state.collector is None or not _uses_plugin_game(item):
            return
        collector = state.collector
        key = _key(state, item.nodeid)
        if phase == "setup" and state.game is not None:
            collector.skip_game_errors()  # those of the test before
            if collector.camera is not None:
                with suppress(Exception):
                    if state.reload_failed_in is None:
                        collector.camera.begin(key)
                    else:  # not trusted: its steps must not reuse the images of another test
                        collector.camera.idle()
        collector.enter(key, phase)
        if phase == "body":
            _note_game_test(state, key)

    def _leave_phase(self, item: pytest.Item) -> None:
        state = self.config.stash.get(_STATE_KEY, None)
        if state is None or state.collector is None:
            return
        state.collector.leave()
        key = _key(state, item.nodeid)
        if key in state.collector.tests:  # its fixtures acted on the game
            _note_game_test(state, key)

    def _note_failure(
        self, item: pytest.Item, call: pytest.CallInfo[object], report: pytest.TestReport
    ) -> None:
        state = self.config.stash.get(_STATE_KEY, None)
        if state is None or state.collector is None:
            return
        if not report.failed or not _uses_plugin_game(item):
            return
        phase = "body" if report.when == "call" else str(report.when)
        # pytest.fail() after a failed reload carries no link to the reload's error
        in_reload = phase == "setup" and state.reload_failed_in == item.nodeid
        exc = call.excinfo.value if call.excinfo is not None else None
        state.collector.failed(_key(state, item.nodeid), phase, exc, in_step=in_reload)

    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtest_setup(self, item: pytest.Item) -> Iterator[None]:
        self._enter_phase(item, "setup")
        try:
            with self._step_for(item):
                yield
        finally:
            self._leave_phase(item)
            self._capture_game_errors(item)

    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtest_call(self, item: pytest.Item) -> Iterator[None]:
        self._enter_phase(item, "body")
        try:
            with self._step_for(item):
                yield
        finally:
            self._leave_phase(item)
            self._capture_game_errors(item)

    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtest_teardown(self, item: pytest.Item) -> Iterator[None]:
        self._enter_phase(item, "teardown")
        try:
            with self._step_for(item):
                yield
        finally:
            self._leave_phase(item)
            self._capture_game_errors(item)

    @pytest.hookimpl(hookwrapper=True, tryfirst=True)
    def pytest_runtest_makereport(
        self, item: pytest.Item, call: pytest.CallInfo[object]
    ) -> Iterator[None]:
        outcome = yield
        report = outcome.get_result()
        self._apply_game_errors(item, report)
        self._note_failure(item, call, report)
        self._maybe_capture_on_failure(item, report)
        self._maybe_save_on_failure(item, report)
        self._collect_post_save_errors(item)
        state = self.config.stash.get(_STATE_KEY, None)
        if state is not None and state.collector is not None and report.failed:
            state.collector.skip_game_errors()  # those of the failure save

    def _collect_post_save_errors(self, item: pytest.Item) -> None:
        if not _uses_plugin_game(item):
            return
        state = self.config.stash.get(_STATE_KEY, None)
        if state is None or state.game is None or state.game_closed:
            return
        errors = _game_errors(state.game)
        if len(errors) < state.errors_seen:
            new = list(errors)
        else:
            new = errors[state.errors_seen :]
        state.errors_seen = len(errors)
        if not new:
            return
        record = _record_for(state, item.nodeid)
        record.game_errors.extend(new)

    def _maybe_capture_on_failure(self, item: pytest.Item, report: pytest.TestReport) -> None:
        """Capture the screen when the body of a game test fails. Never raises."""
        if report.when != "call" or not report.failed or not _uses_plugin_game(item):
            return
        state = self.config.stash.get(_STATE_KEY, None)
        if state is None or state.game is None:
            return
        record = _record_for(state, item.nodeid)
        if self.config.getoption("--ck3-no-failure-capture"):
            record.failure_capture_note = "turned off with --ck3-no-failure-capture"
            return
        try:
            returncode = state.game.process.poll()
            if returncode is not None:
                record.failure_capture_note = (
                    f"the game process had exited (code {returncode})"
                )
                return
            if missing_screen_modules():
                record.failure_capture_note = (
                    f"the screen extra is not installed ({SCREEN_INSTALL})"
                )
                return
            screen = state.game.screen
            if screen is None:
                record.failure_capture_note = "the game window was not found"
                return
            files = _capture_files(state, state.game)
            name = f"{files.name_for(_key(state, item.nodeid))}_failure.webp"
            record.failure_capture = files.write(screen.capture(), name)
        except Exception as exc:  # noqa: BLE001 - never hide the test's own failure
            record.failure_capture_note = f"capture failed: {type(exc).__name__}: {exc}"

    def _maybe_save_on_failure(self, item: pytest.Item, report: pytest.TestReport) -> None:
        if (
            report.when != "call"
            or not report.failed
            or self.config.getoption("--ck3-no-failure-save")
            or not _uses_plugin_game(item)
        ):
            return
        state = self.config.stash.get(_STATE_KEY, None)
        if state is None or state.game is None:
            return

        record = _record_for(state, item.nodeid)
        returncode = state.game.process.poll()
        if returncode is not None:
            record.failure_save_note = (
                f"the game process had exited (code {returncode}), so no save could be written"
            )
            return

        if state.failure_save_failed:
            record.failure_save_note = "skipped: an earlier failure save failed"
            return

        output_dir = Path(state.game.output)
        saves_dir = Path(state.game.guardian.saves_dir)
        index = state.failure_count + 1
        while True:
            name = _failure_save_name(item.nodeid, index)
            filename = f"{name}.ck3"
            if not (output_dir / filename).exists() and not (saves_dir / filename).exists():
                break
            index += 1
        state.failure_count = index
        state.failure_save_names.add(filename)

        try:
            with _plugin_step(state.game, _key(state, item.nodeid)):
                saved_path = state.game.save(name, timeout=FAILURE_SAVE_TIMEOUT, check_date=False)
        except Exception as exc:  # noqa: BLE001 - never hide the test's own failure
            state.failure_save_failed = True
            note = f"saving failed: {type(exc).__name__}: {exc}"
            record.failure_save_note = note
            report.sections.append(("Puppet King failure save", note))
        else:
            record.failure_save = Path(saved_path)

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        state = self.config.stash.get(_STATE_KEY, None)
        if state is None:
            return
        with suppress(Exception):  # never hide the test's own outcome
            _junit_earlier_attempts(self.config, state, report)
        record = _record_for(state, report.nodeid)
        record.duration += float(report.duration)
        if report.when == "call" or not report.passed:
            state.ended.add(_key(state, report.nodeid))
        wasxfail = hasattr(report, "wasxfail")
        if report.outcome == "failed":
            if report.when == "call":
                record.outcome = "failed"
                record.error = _tail_lines(report.longreprtext)
                record.error_line = _error_line(report)
            else:
                if record.outcome != "failed":
                    record.outcome = "error"
                if record.error is None:
                    record.error = _tail_lines(report.longreprtext)
                    record.error_line = _error_line(report)
        elif report.outcome == "skipped" and record.outcome == "passed":
            record.outcome = "xfailed" if wasxfail else "skipped"
            record.skip_reason = _skip_reason(report)
        elif report.outcome == "passed" and wasxfail and record.outcome == "passed":
            record.outcome = "xpassed"

    # --- tests tried again (--ck3-retries) -------------------------------------
    @pytest.hookimpl(tryfirst=True)
    def pytest_report_teststatus(
        self, report: pytest.TestReport
    ) -> tuple[str, str, tuple[str, dict[str, bool]]] | None:
        """Show a test that did not fail on a later attempt as flaky, never as passed."""
        if getattr(report, "puppetking_attempt", 1) == 1 or report.failed:
            return None
        if report.when == "call" or (report.when == "setup" and report.skipped):
            return "flaky", "f", ("FLAKY", {"yellow": True})
        return None

    def wants_retry(self, item: pytest.Item, attempt: int) -> bool:
        """Whether to try a failed test again (see :func:`puppetking.attempts.run_test`)."""
        state = self.config.stash.get(_STATE_KEY, None)
        return (
            state is not None
            and not getattr(item, "ck3_refused", False)  # see ScenarioItem
            and attempt <= self.config.getoption("--ck3-retries")
            and state.game is not None
            and not state.game_closed
            and state.reload_failed_in is None
            and state.game.process.poll() is None  # a dead game cannot reload
            and not item.session.shouldstop
            and not item.session.shouldfail
            and not _shared_fixture_failed(item)
        )

    def start_retry(self, item: pytest.Item, attempt: int) -> None:
        state = self.config.stash[_STATE_KEY]
        state.attempts[item.nodeid] = attempt
        key = _key(state, item.nodeid)
        state.attempt_timings[key] = len(getattr(state.game, "timings", ()) or ())
        total = self.config.getoption("--ck3-retries") + 1
        _write_line(
            self.config,
            f"Puppet King: {item.nodeid} failed, trying again from the starting save "
            f"(attempt {attempt} of {total})",
        )

    def note_report(self, report: pytest.TestReport) -> None:
        state = self.config.stash[_STATE_KEY]
        self.pytest_runtest_logreport(report)
        if report.failed:
            attempt = state.attempts.get(report.nodeid, 1)
            state.earlier_reports.append((report.nodeid, attempt, report))

    # --- game left open after a failure (--ck3-keep-open) -----------------------
    def before_teardown(self, item: pytest.Item, report: pytest.TestReport) -> None:
        """Leave the game open after a failed test, then stop the run. Never raises."""
        state = self.config.stash.get(_STATE_KEY, None)
        if (
            not report.failed
            or getattr(item, "ck3_refused", False)  # see ScenarioItem
            or not self.config.getoption("--ck3-keep-open")
            or state is None
            or state.game is None
            or state.game.process.poll() is not None
        ):
            return
        _end_scenario(state)  # its duration, and the Discord message, do not wait for you
        capture = self.config.pluginmanager.get_plugin("capturemanager")
        if capture is not None:
            capture.suspend_global_capture(in_=True)
        try:
            if not keep_open.is_watched(state.game):
                _write_line(
                    self.config,
                    "Puppet King: the game is not left open, because nothing would restore "
                    "your files if this window were closed (the watching process is not running)",
                )
                return
            state.kept_open = keep_open.wait(
                state.game, item.nodeid, lambda line: _write_line(self.config, line)
            )
        except Exception as exc:  # noqa: BLE001 - the game must still be closed
            _write_line(self.config, f"Puppet King: {type(exc).__name__}: {exc}")
        finally:
            if capture is not None:
                capture.resume_global_capture()
        # You may have changed anything in the game: no other test can trust it.
        item.session.shouldfail = "the game was left open after a failure (--ck3-keep-open)"
        _new_errors(state, state.game)  # those of your visit belong to no test
        if state.collector is not None:
            state.collector.skip_game_errors()

    def _check_flaky(self, session: pytest.Session) -> None:
        state = session.config.stash.get(_STATE_KEY, None)
        if state is None or session.config.getoption("--ck3-allow-flaky"):
            return
        if session.exitstatus == 0 and _flaky_tests(state):
            session.exitstatus = pytest.ExitCode.TESTS_FAILED

    def pytest_terminal_summary(self, terminalreporter: Any) -> None:
        """Show the failures that a later attempt would otherwise hide."""
        state = self.config.stash.get(_STATE_KEY, None)
        if state is None or not state.earlier_reports:
            return
        tr = terminalreporter
        tr.section("Puppet King: tests tried again")
        flaky = _flaky_tests(state)
        for nodeid, attempt, report in state.earlier_reports:
            verdict = "flaky" if nodeid in flaky else "failed again"
            tr.write_line(f"{nodeid}: attempt {attempt} failed in {report.when} ({verdict})")
            for line in (_tail_lines(report.longreprtext) or "").splitlines():
                tr.write_line(f"    {line}")
        if flaky:
            noun = "test" if len(flaky) == 1 else "tests"
            effect = (
                "accepted with --ck3-allow-flaky"
                if self.config.getoption("--ck3-allow-flaky")
                else "the run fails; pass --ck3-allow-flaky to accept them"
            )
            tr.write_line(f"{len(flaky)} flaky {noun}: {effect}")

    def _check_mod_loading_errors(self, session: pytest.Session) -> None:
        if not session.config.getoption("--ck3-fail-on-mod-loading-errors"):
            return
        state = session.config.stash.get(_STATE_KEY, None)
        if state is None or not (state.mod_loading_errors or state.mod_problems):
            return
        if session.exitstatus == 0:
            session.exitstatus = pytest.ExitCode.TESTS_FAILED
        tr = session.config.pluginmanager.get_plugin("terminalreporter")

        def _emit(msg: str) -> None:
            if tr is not None:
                tr.write_line(msg)
            else:
                sys.stderr.write(msg + "\n")

        if state.mod_loading_errors:
            n = len(state.mod_loading_errors)
            first = state.mod_loading_errors[0]
            _emit(
                f"Puppet King: {n} error.log line(s) from the mod's own files "
                f"while loading (--ck3-fail-on-mod-loading-errors); first: {first}"
            )
        for problem in state.mod_problems:
            _emit(f"Puppet King: could not check the mod's files: {problem}")

    @pytest.hookimpl(hookwrapper=True, trylast=True)
    def pytest_sessionfinish(self, session: pytest.Session, exitstatus: int) -> Iterator[None]:
        if exitstatus == pytest.ExitCode.INTERRUPTED:
            session._puppetking_interrupted = True  # type: ignore[attr-defined]
        self._finish_series(session)
        self._check_mod_loading_errors(session)
        self._check_flaky(session)
        try:
            yield
        finally:
            if exitstatus != pytest.ExitCode.USAGE_ERROR:
                self._write_report(session)

    def _write_report(self, session: pytest.Session) -> None:
        if hasattr(session.config, "workerinput") or getattr(
            session.config.option, "collectonly", False
        ):
            return
        state = session.config.stash.get(_STATE_KEY, None)
        if state is None:
            return

        tr = session.config.pluginmanager.get_plugin("terminalreporter")
        try:
            history = getattr(state.game, "history", ()) if state.game is not None else ()
            screen = getattr(state.game, "screen", None) if state.game is not None else None
            captures = getattr(screen, "captures", ()) if screen is not None else ()

            _attach_log(state)
            for key, record in state.records.items():
                record.finished = key in state.ended or record.attempt > 1
                commands: list[str] = []
                command_steps: list[tuple[str, ...]] = []
                command_probes: list[bool] = []
                for entry in history:
                    steps = _steps_inside(entry, key, state.records)
                    if steps is not None:
                        commands.append(entry.command)
                        command_steps.append(steps)
                        command_probes.append(bool(getattr(entry, "probe", False)))
                record.commands = commands
                record.command_steps = command_steps
                record.command_probes = command_probes

                record_captures: list[Path] = []
                capture_steps: list[tuple[str, ...]] = []
                for entry in captures:
                    steps = _steps_inside(entry, key, state.records)
                    if steps is not None:
                        record_captures.append(Path(entry.path))
                        capture_steps.append(steps)
                record.captures = record_captures
                record.capture_steps = capture_steps
                record.timings = _step_timings(state, record)
                _add_steps(state, key, record)
            run_disk = _disk_usage(state)
            tests = _tests_for_report(state)

            run_info = RunInfo(
                puppetking_version=__version__,
                save=state.save,
                start_date=state.start_date,
                end_date=state.end_date,
                guardian=state.guardian,
                launch_error=state.launch_error,
                guardian_unavailable=state.guardian_unavailable,
                loading_errors=list(state.loading_errors),
                mod_loading_errors=list(state.mod_loading_errors),
                mod_problems=list(state.mod_problems),
                shutdown_errors=list(state.shutdown_errors),
            )
            reloads = [
                r.fresh_save
                for r in state.records.values()
                if r.attempt == 1
                and r.fresh_save is not None and r.fresh_save.status != "not needed"
            ]
            if state.series_t0 is not None:
                run_info.total_seconds = (
                    time.monotonic() - game_queue.waited() - state.series_t0
                )
                if state.kept_open is not None:
                    run_info.total_seconds -= state.kept_open.seconds
                run_info.estimate = state.estimate
            run_info.started_at = state.started_at
            run_info.series = _series_name(session.config)
            run_info.game_version = state.game_version
            run_info.disk = run_disk
            run_info.silences = _log_silences(state)
            run_info.trace_mode = session.config.getoption("--ck3-trace")
            camera = state.collector.camera if state.collector is not None else None
            run_info.trace_note = state.trace_note or (camera.note if camera else None)
            run_info.isolation = session.config.getoption("--ck3-isolation")
            run_info.kept_open = state.kept_open
            run_info.mods = list(state.mods)
            run_info.tiger = state.tiger
            run_info.stopped = _run_was_stopped(session, state)
            run_info.retries = session.config.getoption("--ck3-retries")
            run_info.reload_count = len(reloads)
            run_info.reload_seconds = sum(f.duration or 0.0 for f in reloads)
        except Exception as exc:  # noqa: BLE001 - never hide the run's own outcome
            self._report_failed(tr, "report", exc)
            return

        output_dir = _output_dir(session.config)
        # Each report is written on its own: one that fails never costs the other.
        for label, name, write in (
            ("report", "report.md", write_report),
            ("HTML report", "report.html", write_html_report),
        ):
            try:
                report_path = write(output_dir / name, run_info, tests)
            except Exception as exc:  # noqa: BLE001 - never hide the run's own outcome
                self._report_failed(tr, label, exc)
                continue
            if tr is not None:
                tr.write_line(f"Puppet King {label}: {_display(session.config, report_path)}")
        results_path = _results_path(session.config)
        try:
            kept = write_results(results_path, run_info, tests, output_dir)
        except Exception as exc:  # noqa: BLE001 - never hide the run's own outcome
            self._report_failed(tr, "results", exc)
            return
        if tr is not None:
            before = f" (run before: {_display(session.config, kept)})" if kept else ""
            tr.write_line(
                f"Puppet King results: {_display(session.config, results_path)}{before}"
            )

    @staticmethod
    def _report_failed(tr: Any, label: str, exc: Exception) -> None:
        msg = f"Puppet King {label} failed: {type(exc).__name__}: {exc}"
        if tr is not None:
            tr.write_line(msg)
        else:
            sys.stderr.write(msg + "\n")


def _display(config: pytest.Config, path: Path) -> str:
    """A path to print: relative to the rootdir when it is inside."""
    try:
        return path.resolve().relative_to(config.rootpath.resolve()).as_posix()
    except ValueError:
        return str(path)


def _junit_earlier_attempts(
    config: pytest.Config, state: _SessionState, report: pytest.TestReport
) -> None:
    """Add the failed attempts of a test tried again to its JUnit XML test case.

    They are written as Maven Surefire does: ``flakyFailure`` (or ``flakyError`` for a
    failed setup) when the last attempt did not fail, ``rerunFailure`` (``rerunError``)
    when it did. Without them, the test case of a flaky test would look like a pass.
    """
    if getattr(report, "puppetking_attempt", 1) == 1:
        return
    if not (report.when == "call" or (report.when == "setup" and not report.passed)):
        return  # once per test: its last attempt, from its call or its failed setup
    from _pytest.junitxml import bin_xml_escape, xml_key

    xml = config.stash.get(xml_key, None)
    if xml is None:
        return
    reporter = xml.node_reporter(report)
    prefix = "rerun" if report.failed else "flaky"
    for nodeid, _attempt, earlier in state.earlier_reports:
        if nodeid != report.nodeid:
            continue
        kind = "Failure" if earlier.when == "call" else "Error"
        crash = getattr(earlier.longrepr, "reprcrash", None)
        text = earlier.longreprtext
        message = crash.message if crash is not None else (text.strip().splitlines() or [""])[-1]
        element = ElementTree.Element(f"{prefix}{kind}", message=bin_xml_escape(message))
        trace = ElementTree.SubElement(element, "stackTrace")
        trace.text = bin_xml_escape(text)
        reporter.nodes.append(element)  # not counted: the test counts once


def _shared_fixture_failed(item: pytest.Item) -> bool:
    """Whether a class, module or session fixture of the test failed.

    pytest keeps such a failure for every test that shares the fixture: trying again
    would only raise it again.
    """
    fixtureinfo = getattr(item, "_fixtureinfo", None)
    return any(
        fixturedef.scope != "function"
        and fixturedef.cached_result is not None
        and fixturedef.cached_result[2] is not None
        for fixturedefs in getattr(fixtureinfo, "name2fixturedefs", {}).values()
        for fixturedef in fixturedefs
    )


def _capture_files(state: _SessionState, game: Game) -> CaptureFiles:
    if state.capture_files is None:
        state.capture_files = CaptureFiles(Path(game.output))
    return state.capture_files


def _count_files(paths: Iterable[Path], seen: set[str]) -> tuple[int, int]:
    """Number and total size of ``paths``, skipping missing files and those in ``seen``."""
    count = total = 0
    for path in paths:
        try:
            key = os.path.normcase(Path(path).resolve())
            if key in seen:
                continue
            size = Path(path).stat().st_size
        except OSError:
            continue
        seen.add(key)
        count += 1
        total += size
    return count, total


def _disk_usage(state: _SessionState) -> DiskUsage:
    """Disk space of the files written by this run, each file counted once."""
    saves = [Path(p) for p in getattr(state.game, "_saves_written", ())]
    saves += [Path(p) for p in getattr(state.guardian, "moved", ()) if Path(p).suffix == ".ck3"]
    failure_saves = [r.failure_save for r in state.records.values() if r.failure_save is not None]
    failure_saves += [p for p in saves if p.name in state.failure_save_names]
    captures = [
        Path(entry.path) for entry in getattr(getattr(state.game, "screen", None), "captures", ())
    ]
    if state.capture_files is not None:
        captures += state.capture_files.written
    seen: set[str] = set()
    usage = DiskUsage()
    usage.failure_saves_count, usage.failure_saves_bytes = _count_files(failure_saves, seen)
    usage.test_saves_count, usage.test_saves_bytes = _count_files(saves, seen)
    usage.captures_count, usage.captures_bytes = _count_files(captures, seen)
    return usage


def _installed_version() -> str | None:
    """Version of the installed game when it did not start, or ``None``."""
    try:
        from puppetking.game import installed_version

        return installed_version()
    except Exception:  # noqa: BLE001 - reporting must never break a test
        return None


def _skip_reason(report: pytest.TestReport) -> str | None:
    if hasattr(report, "wasxfail"):
        return str(report.wasxfail).removeprefix("reason: ").strip() or None
    if isinstance(report.longrepr, tuple):
        return str(report.longrepr[2]).removeprefix("Skipped: ").strip() or None
    return None


def _attach_log(state: _SessionState) -> None:
    """Add the console replies to the steps, once the game is closed. Never raises."""
    if state.collector is None or state.game is None:
        return
    try:
        state.collector.attach_log()
    except Exception as exc:  # noqa: BLE001 - never hide the run's own outcome
        with suppress(Exception):
            state.game._log(f"report: console replies not read: {type(exc).__name__}: {exc}")


def _log_silences(state: _SessionState) -> list[LogSilence]:
    """The silences of ``debug.log``, with the names of the tests as the report shows them."""

    def shown(place: LogPlace) -> LogPlace:
        record = state.records.get(place.test or "")
        if record is None:
            return place
        attempt = f", attempt {record.attempt}" if record.attempt > 1 else ""
        return replace(place, test=f"{record.nodeid}{attempt}")

    return [
        LogSilence(shown(silence.start), shown(silence.end) if silence.end else None)
        for silence in (state.collector.silences if state.collector is not None else ())
    ]


def _note_game_test(state: _SessionState, nodeid: str) -> None:
    """Remember that a test had the running game, and which test had it before."""
    if state.game is None or nodeid in state.game_tests:
        return
    state.game_tests[nodeid] = state.last_game_test
    state.last_game_test = nodeid


def _add_steps(state: _SessionState, key: str, record: TestRecord) -> None:
    """Fill in the steps of an attempt of a test and where it failed."""
    record.uses_game = key in state.game_tests
    previous = state.records.get(state.game_tests.get(key) or "")
    record.previous_test = previous.nodeid if previous is not None else None
    if state.collector is None:
        return
    record.steps = state.collector.tests.get(key, [])
    camera = state.collector.camera
    if camera is not None:
        record.images = camera.status(key)
        record.image_start = camera.start.get(key)
    failure = state.collector.failures.get(key)
    if failure is not None:
        record.failed_step = failure.step
        record.failed_in_step = failure.in_step
        record.failed_phase = failure.phase


def _step_timings(state: _SessionState, attempt: TestRecord) -> list[StepTiming]:
    """Timed steps of the game recorded inside the scenario of a test, for one attempt."""
    nodeid = attempt.nodeid
    name = state.scenario_names.get(nodeid)
    if name is None or state.game is None:
        return []
    timings: list[StepTiming] = []
    start = state.attempt_timings.get(_attempt_key(nodeid, attempt.attempt))
    end = state.attempt_timings.get(_attempt_key(nodeid, attempt.attempt + 1))
    for record in (getattr(state.game, "timings", ()) or ())[start:end]:
        if getattr(record, "scenario", None) != name:
            continue
        timings.append(
            StepTiming(
                kind=record.kind,
                label=record.label,
                seconds=float(record.seconds),
                slow=bool(getattr(record, "slow", False)),
            )
        )
    return timings


def _retry_count(value: str) -> int:
    count = int(value)
    if count < 0:
        raise ValueError("a number of retries cannot be negative")
    return count


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("puppetking", "Puppet King (Crusader Kings III)")
    group.addoption(
        "--run-game",
        action="store_true",
        default=False,
        help="run tests that launch the real Crusader Kings III (marker or fixture 'game')",
    )
    group.addoption(
        "--ck3-save",
        default=os.environ.get(SAVE_ENV),
        help=(
            "throwaway save used by 'game' tests: name inside 'save games', without .ck3 "
            f"(default: ${SAVE_ENV})"
        ),
    )
    group.addoption(
        "--ck3-wait",
        type=game_queue.wait_argument,
        default=game_queue.DEFAULT_WAIT,
        metavar="MINUTES",
        help=game_queue.WAIT_HELP,
    )
    group.addoption(
        "--ck3-output",
        default="puppetking-results",
        help=(
            "folder for the saves and guardian backups of 'game' tests, "
            "relative to the rootdir (default: puppetking-results)"
        ),
    )
    group.addoption(
        "--ck3-mods",
        action="append",
        default=[],
        metavar="NAME",
        help="mod descriptor to enable, mod/<name>.mod (repeat for several mods)",
    )
    group.addoption(
        "--ck3-option",
        action="append",
        default=[],
        metavar="OPTION",
        help=(
            "extra command-line option for the game (repeat for several; "
            "use '=' because a value starting with '-' is refused after a space)"
        ),
    )
    group.addoption(
        "--ck3-user-dir",
        type=folder_argument,
        default=None,
        metavar="FOLDER",
        help=(
            "existing CK3 user folder to use instead of the one in Documents, "
            "relative to the rootdir"
        ),
    )
    group.addoption(
        "--ck3-console-scancode",
        type=scancode_argument,
        default=DEFAULT_CONSOLE_SCANCODE,
        metavar="CODE",
        help=SCANCODE_HELP,
    )
    group.addoption(
        "--ck3-no-failure-save",
        action="store_true",
        default=False,
        help="do not save the game when a test fails",
    )
    group.addoption(
        "--ck3-no-failure-capture",
        action="store_true",
        default=False,
        help="do not capture the screen when a test fails",
    )
    group.addoption(
        "--ck3-trace",
        choices=TRACE_MODES,
        default=TRACE_DEFAULT,
        help=(
            "capture the screen at the start of each game test and after each step: 'on' "
            "keeps every image, 'on-failure' those of failed tests, 'off' (default) none"
        ),
    )
    group.addoption(
        "--ck3-fail-on-errors",
        action="store_true",
        default=False,
        help="fail a test that adds lines to the game's error.log",
    )
    group.addoption(
        "--ck3-fail-on-mod-loading-errors",
        action="store_true",
        default=False,
        help=(
            "fail the run when error.log lines written while loading "
            "name a file of a mod given with --ck3-mods"
        ),
    )
    group.addoption(
        "--ck3-no-tiger",
        action="store_true",
        default=False,
        help="do not check the mod files with ck3-tiger before the launch",
    )
    group.addoption(
        "--ck3-tiger-baseline",
        default=None,
        metavar="FILE",
        help=(
            "only show the ck3-tiger remarks that are not in FILE, saved by "
            "'python -m puppetking tiger', relative to the rootdir"
        ),
    )
    group.addoption(
        "--ck3-tiger-stop",
        action="store_true",
        default=False,
        help=(
            "do not launch the game when ck3-tiger has a new remark that is an error or a "
            "fatal, or could not check (needs --ck3-tiger-baseline)"
        ),
    )
    group.addoption(
        "--ck3-isolation",
        choices=ISOLATION_MODES,
        default="none",
        help=(
            "'reload' reloads the starting save before every game test, as if each were "
            "marked fresh_save; 'none' (default) reloads only marked tests"
        ),
    )
    group.addoption(
        "--ck3-retries",
        type=_retry_count,
        default=0,
        metavar="N",
        help=(
            "try a failed game test again up to N times, each time from the starting save; "
            "a test that then passes is flaky and still fails the run (default: 0)"
        ),
    )
    group.addoption(
        "--ck3-allow-flaky",
        action="store_true",
        default=False,
        help="do not fail the run because of flaky tests",
    )
    group.addoption(
        "--ck3-keep-open",
        action="store_true",
        default=False,
        help=(
            "after the first failed game test, leave the game open until you press Enter "
            "or quit the game (30 minutes at most), then restore your files and end the run"
        ),
    )
    group.addoption(
        "--ck3-series",
        default=None,
        metavar="NAME",
        help="series name in the timing journal (default: name of the pytest root folder)",
    )
    group.addoption(
        "--ck3-journal",
        default=None,
        metavar="PATH",
        help="timing journal file, relative to the rootdir (default: the per-user journal)",
    )
    group.addoption(
        "--ck3-milestones",
        default=None,
        metavar="25,50,75",
        help="progress percentages that send a milestone event (off by default)",
    )
    group.addoption(
        "--ck3-results",
        default=None,
        metavar="FILE",
        help=(
            "results file to compare with another run, relative to the rootdir (default: "
            "results.json in the output folder); an existing file is kept under a dated name"
        ),
    )
    group.addoption(
        "--ck3-max-runs",
        default=None,
        metavar="N",
        help="before the launch, delete the files of all but the last N runs (off by default)",
    )
    group.addoption(
        "--ck3-max-age-days",
        default=None,
        metavar="DAYS",
        help="before the launch, delete the files of runs older than DAYS days (off by default)",
    )
    group.addoption(
        "--ck3-max-size",
        default=None,
        metavar="SIZE",
        help=(
            "before the launch, delete the oldest files until the rest fits in SIZE, "
            "e.g. 5GB (off by default)"
        ),
    )
    group.addoption(
        "--ck3-compress",
        action="store_true",
        default=False,
        help="before the launch, compress the text saves of earlier runs to .ck3.gz",
    )


class _AttemptRunner:
    """Runs the game tests itself, to act between a test and its teardown."""

    def __init__(self, collector: _RunCollector) -> None:
        self.collector = collector

    @pytest.hookimpl(tryfirst=True)
    def pytest_runtest_protocol(self, item: pytest.Item, nextitem: pytest.Item | None) -> object:
        if not _uses_plugin_game(item):
            return None
        return run_test(item, nextitem, self.collector)


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers",
        "game: launches the real Crusader Kings III; skipped unless --run-game is passed",
    )
    config.addinivalue_line(
        "markers",
        f"{FRESH_SAVE_MARKER}: reload the starting save with game.reload() before the test "
        "(tests that use the 'game' fixture)",
    )
    if config.getoption("--run-game"):
        save = config.getoption("--ck3-save")
        if not save:
            raise pytest.UsageError(
                f"--run-game needs a throwaway save: pass --ck3-save NAME or set {SAVE_ENV}"
            )
        _parse_milestones(config.getoption("--ck3-milestones"))
        if config.getoption("--ck3-keep-open") and os.environ.get("CI"):
            raise pytest.UsageError("--ck3-keep-open waits for a person: not for a CI run")
        _cleanup_policy(config)
        if _results_path(config).is_dir():
            raise pytest.UsageError("--ck3-results takes a file, not a folder")
        config.stash[_STATE_KEY] = _SessionState(
            save=save,
            mods=tuple(config.getoption("--ck3-mods")),
            tiger_record=_tiger_record(config),
        )
        if not hasattr(config, "workerinput") and not getattr(config.option, "collectonly", False):
            collector = _RunCollector(config)
            config.pluginmanager.register(collector, name="puppetking-report")
            needed = config.getoption("--ck3-retries") or config.getoption("--ck3-keep-open")
            if needed and not config.getoption("setuponly", False):
                config.pluginmanager.register(_AttemptRunner(collector), name="puppetking-attempts")
        _warn_about_reruns(config)


def _tiger_record(config: pytest.Config) -> Record | None:
    """The record of ``--ck3-tiger-baseline``; a usage error before any launch if it is wrong."""
    baseline = config.getoption("--ck3-tiger-baseline")
    try:
        return launch_record(
            skip=config.getoption("--ck3-no-tiger"),
            baseline=config.rootpath / baseline if baseline else None,
            stop=config.getoption("--ck3-tiger-stop"),
            prefix="--ck3-",
        )
    except TigerError as exc:
        raise pytest.UsageError(str(exc)) from None


def pytest_report_header(config: pytest.Config) -> str | None:
    if not config.getoption("--run-game"):
        return None
    return f"CK3 version: {describe_version(_installed_version())}"


def _warn_about_reruns(config: pytest.Config) -> None:
    """Warn when pytest-rerunfailures would also run game tests again."""
    if not getattr(config.option, "reruns", None):
        return
    if config.getoption("--ck3-retries"):
        message = (
            "--reruns does not apply to tests that use the game: --ck3-retries tries them "
            "again. It still applies to the other tests."
        )
    else:
        message = (
            "--reruns runs a failed game test again without reloading the save, and the "
            "Puppet King reports then show it as passed if it passes: use --ck3-retries for "
            "tests that use the game."
        )
    config.issue_config_time_warning(pytest.PytestConfigWarning(message), stacklevel=2)


def _uses_plugin_game(item: pytest.Item) -> bool:
    """Whether the test uses this plugin's ``game`` fixture, directly or not.

    pytest has no public API for the fixture definitions resolved for a test, so this
    reads the internal ``item._fixtureinfo.name2fixturedefs``. Its ``game`` entry lists
    every visible definition, the one used last; like pytest, walk back only while a
    definition requests ``game`` itself (a conftest ``def game(game)``). The plugin's
    definition is recognised by the module of its function: ``baseid`` does not work
    (a root ``conftest.py`` has an empty one too) and neither does ``func is game``
    (pytest wraps fixture functions). tests/test_pytest_plugin.py fails if this breaks.
    """
    fixtureinfo = getattr(item, "_fixtureinfo", None)
    if fixtureinfo is None:
        return False
    for fixturedef in reversed(fixtureinfo.name2fixturedefs.get("game", ())):
        if getattr(fixturedef.func, "__module__", None) == __name__:
            return True
        if "game" not in fixturedef.argnames:
            return False
    return False


def pytest_collect_file(file_path: Path, parent: pytest.Collector) -> pytest.Collector | None:
    """Collect the no-code scenarios (``*.ck3test.toml``)."""
    if not file_path.name.endswith(".ck3test.toml"):
        return None
    from puppetking.scenario_pytest import collect_scenario_file

    return collect_scenario_file(file_path, parent)


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    run_game = config.getoption("--run-game")
    for item in items:
        if _uses_plugin_game(item) and item.get_closest_marker("game") is None:
            item.add_marker(pytest.mark.game)
        if not run_game and item.get_closest_marker("game") is not None:
            item.add_marker(pytest.mark.skip(reason=SKIP_REASON))


def _wants_fresh_save(item: pytest.Item) -> bool:
    """Whether a test that uses the plugin's ``game`` asks for a fresh save.

    True for a test marked ``fresh_save``, for every game test with
    ``--ck3-isolation=reload`` and for a test tried again: all go through the same
    reload path.
    """
    if item.config.getoption("--ck3-isolation") == "reload":
        return True
    state = item.config.stash.get(_STATE_KEY, None)
    if state is not None and item.nodeid in state.attempts:
        return True
    return item.get_closest_marker(FRESH_SAVE_MARKER) is not None


def pytest_collection_finish(session: pytest.Session) -> None:
    """Refuse the run before launching the game if a fresh save cannot work."""
    config = session.config
    if not config.getoption("--run-game"):
        return
    if getattr(config.option, "collectonly", False):
        if not hasattr(config, "workerinput"):
            _print_estimate(session)
        return
    retries = config.getoption("--ck3-retries") > 0
    marked = [
        i for i in session.items if _uses_plugin_game(i) and (retries or _wants_fresh_save(i))
    ]
    if not marked:
        return
    missing = missing_screen_modules()
    if missing:
        if config.getoption("--ck3-isolation") == "reload":
            reason = "--ck3-isolation=reload"
        elif retries:
            reason = "--ck3-retries"
        else:
            reason = f"{marked[0].nodeid} needs a fresh save"
        raise pytest.UsageError(
            f"{reason}, and Game.reload() needs the screen "
            f"extra: missing {', '.join(missing)} ({SCREEN_INSTALL})"
        )


def _print_estimate(session: pytest.Session) -> None:
    """Print the estimate of the collected game tests without launching anything."""
    config = session.config
    try:
        from puppetking.estimate import estimate_series
        from puppetking.notify import MILESTONE_HINT
        from puppetking.timing import Journal

        names: list[str] = []
        for item in _game_items(session):
            name = _scenario_name(config, item.nodeid)
            if name not in names:
                names.append(name)
        series = _series_name(config)
        try:
            records = Journal(_journal_path(config)).read()
        except Exception:  # noqa: BLE001
            records = []
        estimate = estimate_series(records, series, names)
        line = f"[{series}] estimated duration: {estimate.message}"
        if not names:
            line = f"[{series}] estimated duration: no game test collected"
        if not _parse_milestones(config.getoption("--ck3-milestones")):
            line += f". {MILESTONE_HINT}"
        _write_line(config, line)
    except pytest.UsageError:
        raise
    except Exception as exc:  # noqa: BLE001 - collecting must never fail on timing
        _write_line(config, f"Puppet King estimate failed: {type(exc).__name__}")


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_setup(item: pytest.Item) -> None:
    """After a failed reload, fail every remaining game test before its fixtures run."""
    state = item.config.stash.get(_STATE_KEY, None)
    if state is None or state.reload_failed_in is None or not _uses_plugin_game(item):
        return
    pytest.fail(
        f"game not trusted after a failed reload in {state.reload_failed_in}", pytrace=False
    )


@pytest.fixture(autouse=True)
def _puppetking_fresh_save(request: pytest.FixtureRequest) -> None:
    """Reload the starting save before a test needing a fresh save.

    Applies to tests marked ``fresh_save``, to every game test when
    ``--ck3-isolation=reload`` is passed, and to a test tried again. Function-scoped
    and autouse, so it runs after the session ``game`` fixture and the class, module
    and session fixtures (sorted first by pytest), and before the test's own
    function-scoped fixtures.
    Tests that do not use the plugin's ``game`` are left alone and never launch the
    game.
    """
    item = request.node
    state = request.config.stash.get(_STATE_KEY, None)
    if state is None or not isinstance(item, pytest.Item) or not _uses_plugin_game(item):
        return
    just_launched = state.just_launched
    state.just_launched = False
    if state.game is not None:
        _start_scenario(state, item)
    if not _wants_fresh_save(item):
        return
    request.getfixturevalue("game")
    running = state.game
    if running is None:
        return
    _start_scenario(state, item)
    record = _record_for(state, item.nodeid)
    if just_launched and not getattr(running, "history", None):
        record.fresh_save = FreshSave(status="not needed")
        return

    state.pending_errors.extend(_new_errors(state, running))
    fresh = FreshSave(status="reloaded")
    record.fresh_save = fresh
    outer = (
        nullcontext()
        if _key(state, item.nodeid) in getattr(running, "current_step_path", ())
        else _plugin_step(running, _key(state, item.nodeid))
    )
    start = time.monotonic()
    try:
        with outer, _plugin_step(running, RELOAD_STEP):
            running.reload()
    except BaseException as exc:
        fresh.status = "failed"
        fresh.error = f"{type(exc).__name__}: {exc}"
        state.reload_failed_in = item.nodeid
        if not isinstance(exc, Exception):
            raise
    finally:
        fresh.duration = time.monotonic() - start
        fresh.game_errors = _new_errors(state, running)
    if fresh.status == "failed":
        pytest.fail(f"fresh_save: reload failed: {fresh.error}", pytrace=False)


@pytest.fixture(scope="session")
def ck3_save(pytestconfig: pytest.Config) -> str:
    """Name of the throwaway save given with --ck3-save."""
    return pytestconfig.getoption("--ck3-save")


@pytest.fixture(scope="session")
def ck3_output(pytestconfig: pytest.Config) -> Path:
    """Fixed output folder for 'game' tests.

    Not pytest's tmp_path: pytest deletes old temporary folders, and the guardian
    keeps its backup of the player files here until they are restored.
    """
    return _output_dir(pytestconfig)


@pytest.fixture(scope="session")
def ck3_mods(pytestconfig: pytest.Config) -> tuple[str, ...]:
    """Mods given with --ck3-mods, in order."""
    return tuple(pytestconfig.getoption("--ck3-mods"))


@pytest.fixture(scope="session")
def ck3_options(pytestconfig: pytest.Config) -> tuple[str, ...]:
    """Extra game options given with --ck3-option, in order."""
    return tuple(pytestconfig.getoption("--ck3-option"))


@pytest.fixture(scope="session")
def ck3_user_dir(pytestconfig: pytest.Config) -> Path | None:
    """CK3 user folder given with --ck3-user-dir, or None for the one in Documents."""
    folder = pytestconfig.getoption("--ck3-user-dir")
    return None if folder is None else pytestconfig.rootpath / folder


def _record_junit_properties(request: pytest.FixtureRequest, state: _SessionState) -> None:
    """Write the versions and the save name in the ``--junitxml`` file, if there is one."""
    with suppress(pytest.FixtureLookupError):  # -p no:junitxml
        record = request.getfixturevalue("record_testsuite_property")
        record("ck3_version", state.game_version or "unknown")
        record("puppetking_version", __version__)
        record("ck3_save", re.split(r"[\\/]", state.save or "")[-1])


def _check_mod_files(
    config: pytest.Config,
    state: _SessionState,
    mods: tuple[str, ...],
    user_dir: Path | None,
    options: tuple[str, ...],
) -> None:
    """Check the mods with ck3-tiger; may end the session with ``--ck3-tiger-stop``."""
    if config.getoption("--ck3-no-tiger"):
        return

    def folder_in_use() -> Path:
        from puppetking.game import launch_user_dir

        return launch_user_dir(user_dir, options)[0]

    state.tiger = check_before_launch(
        folder_in_use,
        mods,
        record=state.tiger_record,
        say=lambda line: _write_line(config, f"\n{line}"),
    )
    if state.tiger is None:
        return
    for line in launch_lines(state.tiger, user_dir=user_dir, prefix="--ck3-"):
        _write_line(config, line)
    reasons = stop_reasons(state.tiger) if config.getoption("--ck3-tiger-stop") else []
    if reasons:
        state.launch_error = f"stopped by --ck3-tiger-stop: {'; '.join(reasons)}"
        state.guardian_unavailable = "the game did not start"
        state.game_version = _installed_version()
        pytest.exit(
            f"Stopped by --ck3-tiger-stop: {'; '.join(reasons)}. The game was not launched.",
            returncode=2,
        )


@pytest.fixture(scope="session")
def game(
    request: pytest.FixtureRequest,
    pytestconfig: pytest.Config,
    ck3_save: str,
    ck3_output: Path,
    ck3_mods: tuple[str, ...],
    ck3_options: tuple[str, ...],
    ck3_user_dir: Path | None,
) -> Iterator[Game]:
    """The running game, launched once for the whole session.

    The game state is shared between all tests that use this fixture: see the
    module docstring. The game is closed and the player files restored at the end of
    the session, also after a failed test or Ctrl+C.
    """
    if not pytestconfig.getoption("--run-game"):
        pytest.skip(SKIP_REASON)
    from puppetking.game import Game

    state = pytestconfig.stash[_STATE_KEY]
    state.save = ck3_save
    state.mods = tuple(ck3_mods)
    extra: dict[str, object] = {"series": state.series} if state.series is not None else {}
    policy = _cleanup_policy(pytestconfig)
    if policy.active:
        extra["cleanup"] = policy
    if ck3_user_dir is not None:
        extra["user_dir"] = ck3_user_dir
    scancode = pytestconfig.getoption("--ck3-console-scancode")
    if scancode != DEFAULT_CONSOLE_SCANCODE:
        extra["console_scancode"] = scancode
    wait = pytestconfig.getoption("--ck3-wait")
    if wait != game_queue.DEFAULT_WAIT:
        extra["wait"] = wait
    _check_mod_files(pytestconfig, state, state.mods, ck3_user_dir, tuple(ck3_options))
    try:
        running = Game.launch(
            ck3_save, output=ck3_output, mods=ck3_mods, options=ck3_options, **extra
        )
    except BaseException as exc:
        state.launch_error = f"{type(exc).__name__}: {exc}"
        state.guardian_unavailable = "the game did not start"
        state.game_version = _installed_version()
        _record_junit_properties(request, state)
        raise
    state.game = running
    state.just_launched = True
    state.game_version = getattr(running, "game_version", None)
    _record_junit_properties(request, state)
    if state.collector is not None:
        with suppress(Exception):
            state.collector.attach(running)
    state.start_date = getattr(running, "date", None)
    errors = _game_errors(running)
    state.loading_errors = list(errors)
    state.errors_seen = len(errors)
    if pytestconfig.getoption("--ck3-fail-on-mod-loading-errors") and ck3_mods:
        try:
            user_dir = getattr(getattr(running, "guardian", None), "user_dir", None)
            if user_dir is None:
                state.mod_problems.append("the user directory is unknown")
            else:
                dirs: list[Path] = []
                for mod in ck3_mods:
                    try:
                        dirs.append(mod_dir(Path(user_dir), mod))
                    except ModDescriptorError as exc:
                        state.mod_problems.append(str(exc))
                state.mod_loading_errors = mod_errors(
                    state.loading_errors, dirs, game_files()
                )
        except Exception as exc:  # noqa: BLE001 - never break launch
            state.mod_problems.append(f"{type(exc).__name__}: {exc}")
    try:
        yield running
    finally:
        before = _game_errors(running)
        if len(before) < state.errors_seen:
            state.pending_errors.extend(before)
        else:
            state.pending_errors.extend(before[state.errors_seen :])
        state.errors_seen = len(before)
        _end_scenario(state)
        state.game_closed = True
        close_error: BaseException | None = None
        try:
            running.close()
        except BaseException as exc:
            close_error = exc
            raise
        finally:
            after = _game_errors(running)
            if len(after) < state.errors_seen:
                state.shutdown_errors = list(after)
            else:
                state.shutdown_errors = after[state.errors_seen :]
            state.errors_seen = len(after)
            state.end_date = getattr(running, "date", None)
            state.guardian = getattr(running, "report", None)
            if state.guardian is None and close_error is not None:
                state.guardian_unavailable = (
                    f"the game did not close cleanly: {type(close_error).__name__}: {close_error}"
                )
