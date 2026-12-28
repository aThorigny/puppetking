"""Named benchmark or test series and sequential scenarios.

A :class:`Series` groups one or more named scenarios run one after another.
Each scenario represents a single named trial inside the series. When a
:class:`~puppetking.Game` is launched with ``series=...``, every completed
game step is appended to the series' JSON Lines timing journal as it finishes,
tagged with the series name, run identifier, and active scenario. Exiting a
scenario or the series itself writes a summary record with its outcome.
"""

from __future__ import annotations

import os
import re
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, Self

from . import game_queue, timing
from .timing import Journal, StepRecord

if TYPE_CHECKING:
    from .estimate import ScenarioEstimate, SeriesEstimate
    from .notify import SeriesEvent

_ABS_PATH_RE = re.compile(r"^(?:[A-Za-z]:|[\\/])")
_ADVANCE_DAYS_RE = re.compile(r"^advance (\d+)$")
_FINAL_STATES = {"passed": "finished", "failed": "failed", "interrupted": "interrupted"}


def _check_name(value: object, what: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{what} must be a string")
    if not value.strip():
        raise ValueError(f"{what} must not be empty")
    if _ABS_PATH_RE.match(value.lstrip()):
        raise ValueError(f"{what} must not look like an absolute path: use a short name")
    if "\n" in value or "\r" in value:
        raise ValueError(f"{what} must be a single line")
    return value


def _outcome(exc_type: type[BaseException] | None) -> str:
    if exc_type is None:
        return "passed"
    if issubclass(exc_type, KeyboardInterrupt):
        return "interrupted"
    if issubclass(exc_type, Exception):
        return "failed"
    return "interrupted"


class Series:
    """Context manager tracking a named run of sequential scenarios.

    Steps from any attached ``Game`` are written to :attr:`journal` with
    ``id >= 1`` as each step completes. When a scenario or the series finishes,
    a series-level record is written with ``id=0`` and its ``outcome``
    (``"passed"``, ``"failed"``, or ``"interrupted"``).
    """

    def __init__(
        self,
        name: str,
        *,
        scenarios: Iterable[str] | None = None,
        output: str | Path | None = None,
        journal: str | Path | Journal | None = None,
        printer: Callable[[str], None] | None = None,
        on_event: Callable[[SeriesEvent], None] | None = None,
        milestones: Iterable[int] = (),
        discord_webhook: str | None = None,
    ) -> None:
        self.name: str = _check_name(name, "series name")
        if scenarios is None:
            self.scenarios: tuple[str, ...] = ()
        elif isinstance(scenarios, str):
            raise TypeError("scenarios must be a list of names, not a string")
        else:
            self.scenarios = tuple(_check_name(item, "scenario name") for item in scenarios)
        self.output: Path | None = Path(output) if output is not None else None
        if journal is None:
            self.journal: Journal = Journal()
        elif isinstance(journal, Journal):
            self.journal = journal
        else:
            self.journal = Journal(journal)
        self.run: str | None = None
        self.current_scenario: str | None = None
        self._t0: float | None = None
        self._closed: bool = False
        self._write_error_logged: bool = False
        self._log: Callable[[str], None] | None = None
        self._game_version: str | None = None  # set by Game.launch
        self._last_expected: float | None = None  # usual duration of the last ended step
        if printer is None:
            from .status import print_line

            printer = print_line
        self.printer: Callable[[str], None] = printer
        self._lock = threading.RLock()
        self._state: str = "running"
        self._records: list[StepRecord] = []
        self._estimate: SeriesEstimate | None = None
        self._planned: tuple[str, ...] = self.scenarios
        self._index: int = 0
        self._done: int = 0
        self._failed: int = 0
        self._scenario_t0: float | None = None
        self._scenario_waited: float = 0.0
        self._steps: list[dict[str, Any]] = []
        self._pid_started: float | None = None
        #: One launch serves the whole series, not one scenario (pytest).
        self._one_launch: bool = False
        self._waited_before: float = 0.0  # for other programs, before the series
        from .stall import StallWatchdog

        self._watchdog = StallWatchdog(self._on_stall)
        self._signals: list[Callable[[str, dict[str, Any]], None]] = []
        from .notify import DiscordNotifier, check_milestones

        self.on_event = on_event
        self.milestones: tuple[int, ...] = check_milestones(milestones)
        self._milestones_fired: set[int] = set()
        self._discord = DiscordNotifier.from_settings(discord_webhook, self._log_line)

    def __enter__(self) -> Self:
        if self._closed:
            raise RuntimeError("series already finished")
        if self.run is not None:
            raise RuntimeError("series already started")
        start = timing._now()
        t0 = timing._clock()
        self.run = start.strftime("%Y%m%d-%H%M%S")
        self._t0 = t0
        self._waited_before = game_queue.waited()
        self._start_progress()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: object,
    ) -> Literal[False]:
        t0 = self._t0 if self._t0 is not None else timing._clock()
        self._closed = True
        self.current_scenario = None
        outcome = _outcome(exc_type)
        # The time spent waiting for other programs is not part of the series.
        t0 += game_queue.waited() - self._waited_before
        seconds = self._finish("series", self.name, t0, outcome)
        with self._lock:
            self._state = _FINAL_STATES[outcome]
            self._clear_steps()
            self._scenario_t0 = None
            self._write_status()
        if outcome == "failed":
            self._emit("failure", {"outcome": outcome, "seconds": seconds})
        self._emit(
            "series_end",
            {"outcome": outcome, "seconds": seconds, "done": self._done, "failed": self._failed},
        )
        if self._discord is not None:
            with suppress(Exception):
                self._discord.flush()
        return False

    def estimate(self) -> SeriesEstimate:
        """Estimate this series duration from past runs in :attr:`journal`.

        Uses the scenarios given to the constructor or, when none were given,
        those of the last recorded run of the same series. Never launches the
        game.
        """
        from .estimate import estimate_series

        return estimate_series(self.journal.read(), self.name, self.scenarios or None)

    @contextmanager
    def scenario(self, name: str) -> Iterator[None]:
        """Run a single named scenario inside an active ``with Series(...)`` block."""
        checked = _check_name(name, "scenario name")
        if self.run is None or self._closed:
            raise RuntimeError("scenario() must be used inside 'with Series(...)'")
        if self.current_scenario is not None:
            raise RuntimeError(
                "nested scenarios are not allowed: finish the current scenario first"
            )
        t0 = timing._clock()
        waited = game_queue.waited()
        with self._lock:
            self.current_scenario = checked
            self._index += 1
            self._scenario_t0 = t0
            self._scenario_waited = waited
            self._clear_steps()
            self._write_status()
        outcome = "passed"
        try:
            yield
        except BaseException as exc:
            outcome = _outcome(type(exc))
            raise
        finally:
            with self._lock:
                self.current_scenario = None
                self._scenario_t0 = None
                self._clear_steps()
                if outcome == "passed":
                    self._done += 1
                elif outcome == "failed":
                    self._failed += 1
            t0 += game_queue.waited() - waited
            seconds = self._finish("scenario", checked, t0, outcome)
            with self._lock:
                self._write_status()
            data = {"outcome": outcome, "seconds": seconds}
            self._emit("scenario_end", dict(data), scenario=checked)
            if outcome == "failed":
                self._emit("failure", dict(data), scenario=checked)
            self._check_milestones()

    # --- progress ------------------------------------------------------------
    def _start_progress(self) -> None:
        try:
            from .estimate import estimate_series
            from .status import current_process_start

            self._pid_started = current_process_start()
            try:
                self._records = self.journal.read()
            except Exception:  # noqa: BLE001
                self._records = []
            self._estimate = estimate_series(self._records, self.name, self.scenarios or None)
            if not self._planned:
                self._planned = tuple(s.name for s in self._estimate.scenarios)
            line = f"[{self.name}] estimated duration: {self._estimate.message}"
            if not self.milestones:
                from .notify import MILESTONE_HINT

                line += f". {MILESTONE_HINT}"
            self._print(line)
        except Exception as exc:  # noqa: BLE001
            self._report_progress_error(exc)
        with self._lock:
            self._write_status()
        estimate = self._estimate
        self._emit(
            "series_start",
            {
                "estimate_s": None if estimate is None or not estimate.known else estimate.seconds,
                "lower_bound": None if estimate is None else estimate.lower_bound,
                "estimate": None if estimate is None else estimate.message,
                "scenarios": len(self._planned),
            },
        )

    def _turn_estimate(self) -> tuple[float | None, bool]:
        """Usual length of the launch to come, and whether it is only a minimum. Never raises."""
        try:
            if self.current_scenario is not None and not self._one_launch:
                return self._scenario_estimate(self.current_scenario).seconds, False
            estimate = self._estimate
            if estimate is None or not estimate.known:
                return None, False
            return estimate.seconds, estimate.lower_bound
        except Exception as exc:  # noqa: BLE001
            self._report_progress_error(exc)
            return None, False

    def _scenario_estimate(self, name: str) -> ScenarioEstimate:
        if self._estimate is not None:
            for item in self._estimate.scenarios:
                if item.name == name:
                    return item
        from .estimate import scenario_estimate

        return scenario_estimate(self._records, self.name, name)

    def _eta(self) -> tuple[float | None, str | None]:
        """Time left: medians of the remaining scenarios plus what is left of the current one."""
        if self._state not in ("running", "stalled"):
            return (0.0, None) if self._state == "finished" else (None, None)
        remaining = list(self._planned[self._index :])
        known: list[ScenarioEstimate] = []
        unknown = False
        total = 0.0
        if self.current_scenario is not None:
            current = self._scenario_estimate(self.current_scenario)
            if current.seconds is None:
                unknown = True
            else:
                now = timing._clock()
                started = self._scenario_t0 if self._scenario_t0 is not None else now
                elapsed = now - started - (game_queue.waited() - self._scenario_waited)
                total += max(0.0, current.seconds - elapsed)
                known.append(current)
        for name in remaining:
            item = self._scenario_estimate(name)
            if item.seconds is None:
                unknown = True
            else:
                total += item.seconds
                known.append(item)
        if not known:
            return None, None
        fewest = min(item.measurements for item in known)
        basis = f"median of {fewest} run{'s' if fewest > 1 else ''}"
        if fewest < 3:
            basis += ", rough"
        if unknown:
            basis += ", lower bound"
        return max(0.0, total), basis

    def _status_data(self) -> dict[str, Any]:
        eta, basis = self._eta()
        total = len(self._planned) or None
        scenario = None
        if self.current_scenario is not None:
            scenario = {"name": self.current_scenario, "index": self._index, "total": total}
        step = None
        if self._steps:
            top = self._steps[-1]
            step = {
                "kind": top["kind"],
                "label": top["label"],
                "started": top["started"],
                "expected_s": top["expected_s"],
            }
        remaining = None
        if total is not None:
            remaining = max(0, total - self._index)
            if self._state in ("finished", "failed", "interrupted"):
                remaining = max(0, total - self._done - self._failed)
        return {
            "v": 1,
            "series": self.name,
            "run": self.run,
            "state": self._state,
            "pid": os.getpid(),
            "pid_started": self._pid_started,
            "updated": timing._now().isoformat(timespec="seconds"),
            "scenario": scenario,
            "step": step,
            "done": self._done,
            "failed": self._failed,
            "remaining": remaining,
            "eta_s": None if eta is None else round(eta, 1),
            "eta_basis": basis,
        }

    def _write_status(self) -> None:
        """Rewrite ``status.json`` (caller holds the lock). Never raises."""
        if self.output is None:
            return
        try:
            from .status import write_status

            write_status(self.output, self._status_data(), log=self._log)
        except Exception as exc:  # noqa: BLE001
            self._report_progress_error(exc)

    def _print(self, line: str) -> None:
        try:
            self.printer(line)
        except Exception as exc:  # noqa: BLE001
            self._report_progress_error(exc)

    def _report_progress_error(self, exc: Exception) -> None:
        self._log_line(f"series progress error: {type(exc).__name__}")

    def on_step_start(self, kind: str, label: str) -> None:
        """``Game`` listener: a step started (prints a progress line, updates the status)."""
        if self._closed:
            return
        try:
            from .estimate import format_duration, usual_step_seconds

            match = _ADVANCE_DAYS_RE.match(label) if kind == "advance" else None
            days = int(match.group(1)) if match else None
            expected = usual_step_seconds(
                self._records,
                series=self.name,
                scenario=self.current_scenario,
                kind=kind,
                label=label,
                days=days,
            )
            step: dict[str, Any] = {
                "kind": kind,
                "label": label,
                "started": timing._now().isoformat(timespec="seconds"),
                "expected_s": None if expected is None else round(expected, 1),
                "scenario": self.current_scenario,
            }
            with self._lock:
                self._steps.append(step)
                self._watchdog.arm(step)
                eta, _ = self._eta()
                self._write_status()
            if self.current_scenario is not None:
                total = len(self._planned)
                position = f"{self._index}/{total}" if total else f"{self._index}"
                prefix = f"[{position} {self.current_scenario}]"
            else:
                prefix = f"[{self.name}]"
            text = f"{prefix} {label}{' days' if days is not None else ''}"
            if eta is not None:
                text += f" - about {format_duration(eta)} left"
            self._print(text)
        except Exception as exc:  # noqa: BLE001
            self._report_progress_error(exc)

    def on_step_end(self, record: StepRecord) -> None:
        """``Game`` listener: a step ended (updates the status)."""
        if self._closed:
            return
        try:
            with self._lock:
                self._last_expected = None
                if self._steps:
                    step = self._steps.pop()
                    self._last_expected = step.get("expected_s")
                    self._watchdog.disarm(step)
                if self._state == "stalled" and not any(s.get("slow") for s in self._steps):
                    self._state = "running"
                self._write_status()
        except Exception as exc:  # noqa: BLE001
            self._report_progress_error(exc)

    # --- stall warning -------------------------------------------------------
    def _clear_steps(self) -> None:
        for step in self._steps:
            self._watchdog.disarm(step)
        self._steps.clear()
        if self._state == "stalled":
            self._state = "running"

    def _step_is_slow(self) -> bool:
        """True when the innermost running step was flagged as abnormally long."""
        with self._lock:
            return bool(self._steps and self._steps[-1].get("slow"))

    def _on_stall(self, step: dict[str, Any]) -> None:
        """Watchdog callback (timer thread): warn once, never raise."""
        try:
            from .estimate import format_duration

            with self._lock:
                if step not in self._steps or self._closed:
                    return
                self._state = "stalled"
                self._write_status()
            scenario = step.get("scenario")
            where = f"[{scenario}] " if scenario else f"[{self.name}] "
            message = (
                f"{where}{step['label']} is taking much longer than usual: "
                f"{format_duration(step['threshold_s'])} so far, "
                f"usually {format_duration(step['expected_s'])}"
            )
            self._print(f"WARNING: {message}")
            self._log_line(f"stall warning: {message}")
            self._emit(
                "stalled",
                {
                    "kind": step["kind"],
                    "label": step["label"],
                    "expected_s": step["expected_s"],
                    "threshold_s": round(step["threshold_s"], 1),
                },
                scenario=scenario,
            )
        except Exception as exc:  # noqa: BLE001
            self._report_progress_error(exc)

    def _emit(self, kind: str, data: dict[str, Any], scenario: str | None = None) -> None:
        """Send an event to ``on_event``, Discord and internal handlers; never raises."""
        try:
            from .notify import SeriesEvent

            event = SeriesEvent(
                kind=kind, series=self.name, run=self.run, scenario=scenario, data=data
            )
        except Exception as exc:  # noqa: BLE001
            self._report_progress_error(exc)
            return
        for handler in list(self._signals):
            try:
                handler(kind, {**data, "scenario": scenario})
            except Exception as exc:  # noqa: BLE001
                self._report_progress_error(exc)
        if self.on_event is not None:
            try:
                self.on_event(event)
            except Exception as exc:  # noqa: BLE001
                self._log_line(f"on_event callback error in {kind}: {type(exc).__name__}")
        if self._discord is not None:
            try:
                self._discord.send(event)
            except Exception as exc:  # noqa: BLE001
                self._log_line(f"discord notification failed: {type(exc).__name__}")

    def _progress_fraction(self) -> float | None:
        """Share of the series done: on estimated time when fully measured, else on count."""
        total = len(self._planned)
        if total == 0:
            return None
        finished = self._done + self._failed
        estimate = self._estimate
        if estimate is not None and not estimate.lower_bound:
            medians = [self._scenario_estimate(name).seconds for name in self._planned]
            known = [m for m in medians if m is not None]
            whole = sum(known)
            if len(known) == total and whole > 0:
                done_time = sum(known[: min(finished, total)])
                return min(1.0, done_time / whole)
        return min(1.0, finished / total)

    def _check_milestones(self) -> None:
        if not self.milestones:
            return
        try:
            fraction = self._progress_fraction()
            if fraction is None:
                return
            with self._lock:
                eta, _ = self._eta()
            for percent in self.milestones:
                if percent in self._milestones_fired or fraction * 100 < percent:
                    continue
                self._milestones_fired.add(percent)
                self._emit(
                    "milestone",
                    {
                        "percent": percent,
                        "done": self._done,
                        "failed": self._failed,
                        "eta_s": None if eta is None else round(eta, 1),
                    },
                )
        except Exception as exc:  # noqa: BLE001
            self._report_progress_error(exc)

    def _log_line(self, msg: str) -> None:
        with suppress(Exception):
            if self._log is not None:
                self._log(msg)
            elif self.output is not None:
                from .status import _append_log

                _append_log(self.output, msg)

    def _finish(self, kind: str, label: str, t0: float, outcome: str) -> float | None:
        try:
            cleaned = timing.clean_label(label, self.output or Path.cwd())
            record = timing.StepRecord(
                id=0,
                parent=None,
                at=timing._now().isoformat(timespec="seconds"),
                kind=kind,
                label=cleaned,
                seconds=timing._clock() - t0,
                ok=(outcome == "passed"),
                pk=timing.pk_version(),
                series=self.name,
                run=self.run,
                scenario=(label if kind == "scenario" else None),
                game=self._game_version,
                outcome=outcome,
            )
        except Exception as exc:  # noqa: BLE001
            self._report_write_error(exc)
            return None
        self._write(record)
        return record.seconds

    def _report_write_error(
        self,
        exc: Exception,
        log: Callable[[str], None] | None = None,
    ) -> None:
        if self._write_error_logged:
            return
        self._write_error_logged = True
        msg = f"timing journal write error: {type(exc).__name__}"
        with suppress(Exception):
            target_log = log or self._log
            if target_log is not None:
                target_log(msg)
            elif self.output is not None:
                self.output.mkdir(parents=True, exist_ok=True)
                timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
                with (self.output / "pilot_log.txt").open("a", encoding="utf-8") as f:
                    f.write(f"[{timestamp}] {msg}\n")

    def _write(
        self,
        record: StepRecord,
        log: Callable[[str], None] | None = None,
    ) -> None:
        try:
            self.journal.append(record)
        except Exception as exc:  # noqa: BLE001
            self._report_write_error(exc, log=log)


__all__ = ["Series"]
