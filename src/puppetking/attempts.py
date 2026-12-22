"""Run one game test the way pytest does, with a pause between its call and its teardown.

pytest runs the setup, the call and the teardown of a test in one go. To try a test again
in the same game, or to leave the game open after a failure, something has to happen before
the teardown: that of the last test of a run closes the game. :func:`run_test` is that
loop; what to do at each point is decided by its ``owner``, the pytest plugin.

It uses three internals of pytest, as pytest-rerunfailures does: ``call_and_report``,
``item._initrequest`` and ``item._report_sections``. tests/test_pytest_plugin.py fails if
one of them changes.
"""

from __future__ import annotations

from typing import Protocol

import pytest
from _pytest.runner import call_and_report


class Owner(Protocol):
    """What :func:`run_test` asks and tells."""

    def wants_retry(self, item: pytest.Item, attempt: int) -> bool:
        """Whether a test that just failed is tried again. Its fixtures are still set up."""

    def start_retry(self, item: pytest.Item, attempt: int) -> None:
        """Attempt number ``attempt`` (2 or more) is about to start."""

    def note_report(self, report: pytest.TestReport) -> None:
        """Receive a report of an attempt that will be tried again: pytest never sees it."""

    def before_teardown(self, item: pytest.Item, report: pytest.TestReport) -> None:
        """The test ended with ``report`` and is not tried again. May stop the session."""


def _run_attempt(
    item: pytest.Item, nextitem: pytest.Item | None, owner: Owner, attempt: int
) -> bool:
    """Run one attempt and return whether to try again."""
    ihook = item.ihook
    if hasattr(item, "_request") and not item._request:
        item._initrequest()  # type: ignore[attr-defined]
    item._report_sections.clear()  # captured output of the attempt before
    held: list[pytest.TestReport] = []

    def log(report: pytest.TestReport) -> None:
        if attempt > 1:
            report.puppetking_attempt = attempt  # type: ignore[attr-defined]
        ihook.pytest_runtest_logreport(report=report)

    try:
        report = call_and_report(item, "setup", log=False)
        if report.passed:
            log(report)
            report = call_and_report(item, "call", log=False)
        held.append(report)
        if report.failed and owner.wants_retry(item, attempt):
            # Down to its parent: the fixtures shared with other tests stay, the game first
            held.append(call_and_report(item, "teardown", log=False, nextitem=item.parent))
            for report in held:
                owner.note_report(report)
            return True
        if attempt > 1:
            item.user_properties.append(("ck3_attempts", str(attempt)))
            if not report.failed:
                item.user_properties.append(("ck3_flaky", "true"))
        log(report)
        owner.before_teardown(item, report)
        if item.session.shouldfail or item.session.shouldstop:
            nextitem = None  # as pytest does
        log(call_and_report(item, "teardown", log=False, nextitem=nextitem))
        return False
    finally:
        if hasattr(item, "_request"):
            item._request = False
            item.funcargs = None  # type: ignore[attr-defined]


def run_test(item: pytest.Item, nextitem: pytest.Item | None, owner: Owner) -> bool:
    """Stand in for pytest's own ``pytest_runtest_protocol``."""
    item.ihook.pytest_runtest_logstart(nodeid=item.nodeid, location=item.location)
    attempt = 1
    properties = len(item.user_properties)
    while _run_attempt(item, nextitem, owner, attempt):
        attempt += 1
        del item.user_properties[properties:]  # those recorded by the attempt before
        owner.start_retry(item, attempt)
    item.ihook.pytest_runtest_logfinish(nodeid=item.nodeid, location=item.location)
    return True
