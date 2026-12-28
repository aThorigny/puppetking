"""``python -m puppetking run``: run no-code scenario files, one game launch per file.

Every file is checked before the first launch. Each scenario gets its own folder in the
output folder, with its saves, captures and ``report.md``.
"""

from __future__ import annotations

import re
import sys
import time
from collections.abc import Sequence
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, TextIO

from . import __version__, game_queue
from .console_key import DEFAULT_CONSOLE_SCANCODE
from .extras import missing_screen_modules
from .report import RunInfo, StepTiming, TestRecord, format_duration, write_report
from .scenario import (
    SUFFIX,
    Problem,
    Scenario,
    ScenarioFileError,
    check_setup,
    load_scenario,
)
from .scenario_run import ScenarioResult, run_scenario
from .tiger import (
    TigerCheck,
    TigerError,
    check_before_launch,
    launch_lines,
    launch_record,
    stop_reasons,
)
from .trace import LogPlace, LogSilence, find_silences, read_commands

if TYPE_CHECKING:
    from .game import Game
    from .series import Series

__all__ = ["DEFAULT_OUTPUT", "EXIT_FAILED", "EXIT_INVALID", "find_files", "run_files"]

DEFAULT_OUTPUT = "puppetking-results"
DEFAULT_SERIES = "scenarios"
FAILURE_SAVE_TIMEOUT = 120
EXIT_FAILED = 1
EXIT_INVALID = 2


class _NotPassed(Exception):
    """Closes the scenario of the series as failed; the details are in the result."""


class _Stop(Exception):
    """The game did not start or did not close: do not launch the next scenarios."""

    def __init__(self, *, busy: bool = False) -> None:
        super().__init__()
        self.busy = busy  # another program or the player was still using the game


def find_files(paths: Sequence[str | Path]) -> list[Path]:
    """Scenario files among ``paths``; a folder stands for all the files inside it.

    Raises :class:`ScenarioFileError` for a folder without any scenario file.
    """
    found: list[Path] = []
    for item in paths:
        path = Path(item)
        if path.is_dir():
            inside = sorted(path.rglob(f"*{SUFFIX}"))
            if not inside:
                raise ScenarioFileError(
                    path,
                    [Problem(1, "no scenario in this folder", f"name the files <name>{SUFFIX}")],
                )
        else:
            inside = [path]
        found.extend(file for file in inside if file not in found)
    return found


def _load_all(files: Sequence[Path], err: TextIO) -> list[Scenario] | None:
    scenarios: list[Scenario] = []
    for file in files:
        try:
            scenarios.append(load_scenario(file))
        except ScenarioFileError as exc:
            err.write(f"{exc}\n")
    return scenarios if len(scenarios) == len(files) else None


def _unique(names: Sequence[str]) -> list[str]:
    """Same names, with ``_2``, ``_3``... added to the repeated ones."""
    seen: set[str] = set()
    result: list[str] = []
    for name in names:
        candidate, count = name, 1
        while candidate.casefold() in seen:
            count += 1
            candidate = f"{name}_{count}"
        seen.add(candidate.casefold())
        result.append(candidate)
    return result


def _folder_name(scenario: Scenario) -> str:
    stem = scenario.path.name.removesuffix(SUFFIX).removesuffix(".toml")
    return re.sub(r"[^A-Za-z0-9_-]+", "_", stem).strip("_")[:60] or "scenario"


def run_files(
    paths: Sequence[str | Path],
    *,
    output: str | Path = DEFAULT_OUTPUT,
    save: str | None = None,
    options: Sequence[str] = (),
    series_name: str = DEFAULT_SERIES,
    check_only: bool = False,
    failure_save: bool = True,
    user_dir: str | Path | None = None,
    console_scancode: int = DEFAULT_CONSOLE_SCANCODE,
    wait: float = game_queue.DEFAULT_WAIT,
    tiger: bool = True,
    tiger_baseline: str | Path | None = None,
    tiger_stop: bool = False,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    """Check, then run the scenario files of ``paths``.

    Returns ``0`` when every scenario passed (or, with ``check_only``, is valid), ``1``
    when one failed, or ``2`` when a file was refused, in which case nothing was launched.
    Returns ``3`` when none failed, but the game was still in use after ``wait`` seconds.

    Before the first launch, ck3-tiger checks the mods of all the scenarios if it is installed
    and ``tiger`` is true. ``tiger_baseline`` is a record of known remarks. With
    ``tiger_stop``, nothing is launched (``2``) after a new ``error`` or ``fatal`` remark, or
    when a mod could not be checked against the record.
    """
    out = sys.stdout if out is None else out
    err = sys.stderr if err is None else err
    try:
        files = find_files(paths)
    except ScenarioFileError as exc:
        err.write(f"{exc}\n")
        return EXIT_INVALID
    scenarios = _load_all(files, err)
    if scenarios is None:
        err.write("The game was not launched.\n")
        return EXIT_INVALID
    if check_only:
        for scenario in scenarios:
            out.write(f"OK {scenario.path}: {len(scenario.steps)} step(s)\n")
        return 0

    from .game import Game, PilotError, launch_user_dir

    try:
        record = launch_record(skip=not tiger, baseline=tiger_baseline, stop=tiger_stop)
    except TigerError as exc:
        err.write(f"{exc}\nThe game was not launched.\n")
        return EXIT_INVALID
    try:
        folder_in_use, _ = launch_user_dir(user_dir, options)
    except (PilotError, ValueError) as exc:
        err.write(f"{exc}\nThe game was not launched.\n")
        return EXIT_INVALID
    ready = True
    for scenario in scenarios:
        missing = missing_screen_modules() if scenario.screen_line is not None else []
        try:
            check_setup(scenario, folder_in_use, save=save, missing_screen=missing)
        except ScenarioFileError as exc:
            err.write(f"{exc}\n")
            ready = False
    if not ready:
        err.write("The game was not launched.\n")
        return EXIT_INVALID

    # Once for all the scenarios: a mistake is known before the first launch.
    check = None
    if tiger:
        check = check_before_launch(
            lambda: folder_in_use,
            [mod for scenario in scenarios for mod in scenario.mods],
            record=record,
            say=lambda line: _write_line(out, line),
        )
    if check is not None:
        for line in launch_lines(check, user_dir=user_dir):
            _write_line(out, line)
        reasons = stop_reasons(check) if tiger_stop else []
        if reasons:
            err.write(f"Stopped by --tiger-stop: {'; '.join(reasons)}\n")
            err.write("The game was not launched.\n")
            return EXIT_INVALID

    from .series import Series

    root = Path(output)
    names = _unique([scenario.name for scenario in scenarios])
    folders = _unique([_folder_name(scenario) for scenario in scenarios])
    passed = done = 0
    busy = False
    with Series(
        series_name, scenarios=names, output=root, printer=lambda line: _write_line(out, line)
    ) as series:
        for scenario, name, folder in zip(scenarios, names, folders, strict=True):
            runner = _Runner(
                scenario,
                root / folder,
                save or scenario.save or "",
                options,
                out,
                user_dir,
                console_scancode,
                wait,
                check.only(scenario.mods) if check is not None and scenario.mods else None,
            )
            try:
                with series.scenario(name):
                    runner.run(Game, series, failure_save=failure_save)
                passed += 1
            except _NotPassed:
                pass
            except _Stop as stop:
                if stop.busy:
                    busy = passed == done
                else:
                    done += 1
                break
            done += 1
    not_run = len(scenarios) - done
    summary = f"{passed} passed, {done - passed} failed"
    if not_run:
        summary += f", {not_run} not run"
    _write_line(out, summary)
    if busy:
        return game_queue.EXIT_BUSY
    return 0 if passed == len(scenarios) else EXIT_FAILED


def _write_line(out: TextIO, line: str) -> None:
    out.write(f"{line}\n")
    out.flush()


def _log_silences(game: Game) -> list[LogSilence]:
    """The silences of ``debug.log``, by the steps of the scenario. Never raises."""
    try:
        game.debug_log.read()
        spans = find_silences(game, *read_commands(game))
        steps = [entry.step_path[0] if entry.step_path else None for entry in game.history]
        found = []
        for first, last in spans:
            met = [name for name in steps[first : None if last is None else last + 1] if name]
            if met:
                end = None if last is None else LogPlace(met[-1])
                found.append(LogSilence(LogPlace(met[0]), end))
        return found
    except Exception as exc:  # noqa: BLE001 - never hide the result of the scenario
        with suppress(Exception):
            game._log(f"report: silences of debug.log not read: {type(exc).__name__}: {exc}")
        return []


def actions_so_far(game: Game) -> tuple[int, int, int]:
    """How many commands, captures and timings the game has, for ``collect_actions``."""
    captures = game.screen.captures if game.screen is not None else ()
    return len(game.history), len(captures), len(game.timings)


def collect_actions(
    game: Game, record: TestRecord, since: tuple[int, int, int] = (0, 0, 0)
) -> None:
    """Copy the commands, captures and timings of the game into the report record."""
    commands, captures, timings = since
    for entry in game.history[commands:]:
        record.commands.append(entry.command)
        record.command_steps.append(tuple(entry.step_path))
        record.command_probes.append(bool(entry.probe))
    for capture in game.screen.captures[captures:] if game.screen is not None else ():
        record.captures.append(Path(capture.path))
        record.capture_steps.append(tuple(capture.step_path))
    for timing in game.timings[timings:]:
        record.timings.append(
            StepTiming(timing.kind, timing.label, timing.seconds, bool(timing.slow))
        )


def print_result(out: TextIO, name: str, result: ScenarioResult) -> None:
    """Print the verdict of a scenario, its steps, and what failed."""
    _write_line(out, f"{'PASSED' if result.ok else 'FAILED'} {name}")
    for step in result.steps:
        seconds = "" if step.status == "skipped" else f" ({format_duration(step.seconds)})"
        _write_line(out, f"  [{step.status:<7}] {step.title}{seconds}")
    if result.failure:
        for line in result.failure.splitlines():
            _write_line(out, f"  {line}")


class _Runner:
    """One scenario: launch, steps, failure save, close, report."""

    def __init__(
        self,
        scenario: Scenario,
        output: Path,
        save: str,
        options: Sequence[str],
        out: TextIO,
        user_dir: str | Path | None,
        console_scancode: int,
        wait: float,
        tiger: TigerCheck | None,
    ) -> None:
        self.scenario = scenario
        self.output = output
        self.out = out
        self.save = save
        self.options = tuple(options)
        self.user_dir = user_dir
        self.console_scancode = console_scancode
        self.wait = wait
        self.info = RunInfo(
            puppetking_version=__version__,
            save=save,
            start_date=None,
            end_date=None,
            tiger=tiger,
        )
        self.record = TestRecord(nodeid=scenario.path.name, outcome="error", duration=0.0)

    def run(self, game_class: type[Game], series: Series, *, failure_save: bool) -> None:
        """Run the scenario. Raises ``_NotPassed`` or ``_Stop`` when it did not pass."""
        from .game import GameBusy

        started = time.monotonic() - game_queue.waited()
        self.info.started_at = datetime.now().astimezone()
        self.info.series = series.name
        try:
            try:
                game = game_class.launch(
                    self.save,
                    output=self.output,
                    ai=self.scenario.ai,
                    mods=self.scenario.mods,
                    options=self.options,
                    series=series,
                    user_dir=self.user_dir,
                    console_scancode=self.console_scancode,
                    wait=self.wait,
                )
            except Exception as exc:
                self.info.launch_error = f"{type(exc).__name__}: {exc}"
                self.info.guardian_unavailable = "the game did not start"
                busy = isinstance(exc, GameBusy)
                state = "NOT RUN" if busy else "FAILED"
                _write_line(
                    self.out, f"{state} {self.scenario.name}: the game did not start: {exc}"
                )
                raise _Stop(busy=busy) from exc
            result = self._play(game, failure_save)
        finally:
            # Without the wait for other programs.
            self.info.total_seconds = time.monotonic() - game_queue.waited() - started
            self._write_report()
        if not result.ok:
            raise _NotPassed

    def _play(self, game: Game, failure_save: bool) -> ScenarioResult:
        self.info.start_date = game.date
        self.info.game_version = game.game_version
        self.info.loading_errors = game.errors()
        try:
            started = time.monotonic()
            result = run_scenario(game, self.scenario)
            self.record.duration = time.monotonic() - started
            self.record.outcome = "passed" if result.ok else "failed"
            self.record.error = result.failure
            self.record.game_errors = game.errors()[len(self.info.loading_errors) :]
            if not result.ok and failure_save:
                self._save_failure(game)
            print_result(self.out, self.scenario.name, result)
        finally:
            self._close(game)
        return result

    def _save_failure(self, game: Game) -> None:
        if game.process.poll() is not None:
            self.record.failure_save_note = "the game process had exited, so no save was written"
            return
        name = f"failure_{self.output.name}"
        try:
            path = game.save(name, timeout=FAILURE_SAVE_TIMEOUT, check_date=False)
            self.record.failure_save = Path(path)
        except Exception as exc:  # noqa: BLE001 - never hide the failure of the scenario
            self.record.failure_save_note = f"saving failed: {type(exc).__name__}: {exc}"

    def _close(self, game: Game) -> None:
        self.info.end_date = game.date
        collect_actions(game, self.record)
        try:
            self.info.guardian = game.close()
        except Exception as exc:
            self.info.guardian_unavailable = f"the game did not close cleanly: {exc}"
            _write_line(self.out, f"WARNING: {exc}")
            raise _Stop from exc
        for anomaly in self.info.guardian.anomalies:
            _write_line(self.out, f"WARNING: player files: {anomaly}")
        self.info.silences = _log_silences(game)

    def _write_report(self) -> None:
        tests: list[TestRecord] = [] if self.info.launch_error else [self.record]
        try:
            path = write_report(self.output / "report.md", self.info, tests)
        except OSError as exc:
            _write_line(self.out, f"WARNING: report not written: {exc}")
            return
        _write_line(self.out, f"Report: {path}")
