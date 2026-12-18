"""Named benchmark or test series and sequential scenarios.

A :class:`Series` groups one or more named scenarios run one after another.
Each scenario represents a single named trial inside the series. When a
:class:`~puppetking.Game` is launched with ``series=...``, every completed
game step is appended to the series' JSON Lines timing journal as it finishes,
tagged with the series name, run identifier, and active scenario. Exiting a
scenario or the series itself writes a summary record with its outcome.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import TYPE_CHECKING, Literal, Self

from . import timing
from .timing import Journal, StepRecord

if TYPE_CHECKING:
    from .estimate import SeriesEstimate

_ABS_PATH_RE = re.compile(r"^(?:[A-Za-z]:|[\\/])")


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

    def __enter__(self) -> Self:
        if self._closed:
            raise RuntimeError("series already finished")
        if self.run is not None:
            raise RuntimeError("series already started")
        start = timing._now()
        t0 = timing._clock()
        self.run = start.strftime("%Y%m%d-%H%M%S")
        self._t0 = t0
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
        self._finish("series", self.name, t0, _outcome(exc_type))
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
        self.current_scenario = checked
        t0 = timing._clock()
        outcome = "passed"
        try:
            yield
        except BaseException as exc:
            outcome = _outcome(type(exc))
            raise
        finally:
            self.current_scenario = None
            self._finish("scenario", checked, t0, outcome)

    def _finish(self, kind: str, label: str, t0: float, outcome: str) -> None:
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
                outcome=outcome,
            )
        except Exception as exc:  # noqa: BLE001
            self._report_write_error(exc)
            return
        self._write(record)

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
