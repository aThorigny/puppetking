"""Soft checks: collect every failed check in a block and report them together.

A CK3 test run can take minutes, so stopping at the first ``assert`` hides every
other failure in the same test. Wrap checks in :func:`soft_checks` to run all of
them and raise one :class:`SoftCheckError` (a subclass of ``AssertionError``) on
exit::

    from puppetking import soft_checks

    with soft_checks() as check:
        check.equal(culture, 162, "culture id")
        check.at_least(gold, 100, "gold after the event")
        check.true("brave" in traits, "brave trait")
"""

from __future__ import annotations

import math
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType
from typing import Any, Literal, Self

_MAX_REPR = 200
_MAX_FAILURES = 15


class SoftCheckError(AssertionError):
    """Raised when one or more checks recorded by :class:`SoftCheck` failed."""


@dataclass(frozen=True)
class Failure:
    """Record of one failed soft check."""

    index: int
    label: str
    expected: str
    actual: str
    file: str
    line: int

    def format(self) -> str:
        """Format this failure as one indented report line."""
        return (
            f"  {self.index}. {self.label}: "
            f"{self.expected}, got {self.actual} ({self.file}:{self.line})"
        )


def _format_error(exc: Exception) -> str:
    detail = str(exc)
    if detail:
        return f"{type(exc).__name__}: {detail}"
    return type(exc).__name__


def _short_repr(value: object, limit: int = _MAX_REPR) -> str:
    try:
        text = repr(value)
    except Exception as exc:
        text = f"<repr failed: {_format_error(exc)}>"
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


class SoftCheck:
    """Collect soft checks and raise :class:`SoftCheckError` if any failed.

    Can be used as a context manager (usually through :func:`soft_checks`) or on
    its own with :meth:`raise_if_failed`.
    """

    def __init__(self) -> None:
        self._failures: list[Failure] = []
        self._total: int = 0

    @property
    def failures(self) -> list[Failure]:
        """Recorded failures, in the order the checks ran."""
        return list(self._failures)

    @property
    def total(self) -> int:
        """Total number of checks run so far."""
        return self._total

    @property
    def passed(self) -> int:
        """Number of checks that passed so far."""
        return self._total - len(self._failures)

    def _check(
        self,
        method: str,
        label: str | None,
        expected_text: str,
        actual: object,
        predicate: Callable[[], object],
    ) -> bool:
        error: Exception | None = None
        try:
            ok = bool(predicate())
        except Exception as exc:
            ok = False
            error = exc
        self._total += 1
        if ok:
            return True
        actual_text = _short_repr(actual)
        if error is not None:
            actual_text = f"{actual_text} (error: {_format_error(error)})"
        try:
            frame = sys._getframe(2)
            filename = Path(frame.f_code.co_filename).name or "<unknown>"
            lineno = frame.f_lineno
        except (AttributeError, ValueError):
            filename = "<unknown>"
            lineno = 0
        self._failures.append(
            Failure(
                index=len(self._failures) + 1,
                label=label or method,
                expected=expected_text,
                actual=actual_text,
                file=filename,
                line=lineno,
            )
        )
        return False

    def true(self, value: object, label: str | None = None) -> bool:
        """Check that ``bool(value)`` is true."""
        return self._check("true", label, "expected true", value, lambda: value)

    def false(self, value: object, label: str | None = None) -> bool:
        """Check that ``bool(value)`` is false."""
        return self._check("false", label, "expected false", value, lambda: not value)

    def equal(self, actual: object, expected: object, label: str | None = None) -> bool:
        """Check that ``actual == expected``."""
        return self._check(
            "equal",
            label,
            f"expected {_short_repr(expected)}",
            actual,
            lambda: actual == expected,
        )

    def not_equal(self, actual: object, expected: object, label: str | None = None) -> bool:
        """Check that ``actual != expected``."""
        return self._check(
            "not_equal",
            label,
            f"expected not {_short_repr(expected)}",
            actual,
            lambda: actual != expected,
        )

    def at_least(self, actual: Any, minimum: Any, label: str | None = None) -> bool:
        """Check that ``actual >= minimum``."""
        return self._check(
            "at_least",
            label,
            f"expected at least {_short_repr(minimum)}",
            actual,
            lambda: actual >= minimum,
        )

    def at_most(self, actual: Any, maximum: Any, label: str | None = None) -> bool:
        """Check that ``actual <= maximum``."""
        return self._check(
            "at_most",
            label,
            f"expected at most {_short_repr(maximum)}",
            actual,
            lambda: actual <= maximum,
        )

    def between(self, actual: Any, low: Any, high: Any, label: str | None = None) -> bool:
        """Check that ``low <= actual <= high``."""
        return self._check(
            "between",
            label,
            f"expected between {_short_repr(low)} and {_short_repr(high)}",
            actual,
            lambda: low <= actual <= high,
        )

    def approx(
        self,
        actual: Any,
        expected: Any,
        label: str | None = None,
        rel: float = 1e-6,
        abs: float = 1e-9,
    ) -> bool:
        """Check that ``actual`` is close to ``expected`` via :func:`math.isclose`."""
        return self._check(
            "approx",
            label,
            f"expected about {_short_repr(expected)}",
            actual,
            lambda: math.isclose(actual, expected, rel_tol=rel, abs_tol=abs),
        )

    def contains(self, container: Any, item: Any, label: str | None = None) -> bool:
        """Check that ``item in container``."""
        return self._check(
            "contains",
            label,
            f"expected to contain {_short_repr(item)}",
            container,
            lambda: item in container,
        )

    def not_contains(self, container: Any, item: Any, label: str | None = None) -> bool:
        """Check that ``item not in container``."""
        return self._check(
            "not_contains",
            label,
            f"expected not to contain {_short_repr(item)}",
            container,
            lambda: item not in container,
        )

    def _format_message(self) -> str:
        n = len(self._failures)
        lines = [f"{n} of {self._total} checks failed:"]
        shown = self._failures[:_MAX_FAILURES]
        for failure in shown:
            lines.append(failure.format())
        remaining = n - len(shown)
        if remaining > 0:
            lines.append(f"  … and {remaining} more")
        return "\n".join(lines)

    def raise_if_failed(self) -> None:
        """Raise :class:`SoftCheckError` if any recorded check failed."""
        if self._failures:
            raise SoftCheckError(self._format_message())

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> Literal[False]:
        if not self._failures:
            return False
        if exc_val is None:
            self.raise_if_failed()
        else:
            exc_val.add_note(self._format_message())
        return False


def soft_checks() -> SoftCheck:
    """Create a :class:`SoftCheck` collector for use in a ``with`` block or directly."""
    return SoftCheck()


__all__ = [
    "Failure",
    "SoftCheck",
    "SoftCheckError",
    "soft_checks",
]
