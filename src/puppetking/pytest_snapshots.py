"""pytest support for reference text files: the ``ck3_snapshot`` fixture.

Loaded by :mod:`puppetking.pytest_plugin`. It adds one option:

``--ck3-update-snapshots``
    Write the reference files that are missing or different instead of failing.

References are kept next to the tests, in ``snapshots/<test file>/<test>.txt``, and are
meant to be committed. When a check fails, the values read are written under
``<--ck3-output>/snapshots/``, so that a long run does not have to be played again to
accept them. The fixture does not need the game: it also works on existing saves.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from puppetking.snapshot import SnapshotError, Tolerance, check_snapshot

UPDATE_OPTION = "--ck3-update-snapshots"
_MAX_TEST_NAME = 80


@dataclass
class _SnapshotState:
    """What the session did with its reference files."""

    written: list[tuple[str, Path]] = field(default_factory=list)
    owners: dict[str, str] = field(default_factory=dict)


_STATE_KEY: pytest.StashKey[_SnapshotState] = pytest.StashKey()


def _file_name(nodeid: str, name: str | None) -> str:
    """Stable file name for one test, unique also when characters are replaced."""
    test = nodeid.partition("::")[2] or nodeid
    readable = test.replace("::", ".")
    if readable.endswith("]"):
        readable = readable[:-1].replace("[", "-", 1)
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", readable)[:_MAX_TEST_NAME]
    if cleaned != readable:
        cleaned += "-" + hashlib.sha256(test.encode("utf-8", "replace")).hexdigest()[:8]
    return f"{cleaned}--{name}.txt" if name else f"{cleaned}.txt"


def _shown(path: Path, config: pytest.Config) -> str:
    try:
        return path.relative_to(config.rootpath).as_posix()
    except ValueError:
        return str(path)


class SnapshotChecker:
    """Callable given by the ``ck3_snapshot`` fixture, for one test."""

    def __init__(self, node: pytest.Item, state: _SnapshotState) -> None:
        self._node = node
        self._state = state
        self._used: set[str] = set()

    def __call__(
        self,
        values: Mapping[str, Any],
        name: str | None = None,
        *,
        tolerance: Tolerance = 0.0,
    ) -> None:
        """Compare ``values`` with the reference file of this test.

        ``name`` tells apart several checks in one test. See
        :func:`puppetking.snapshot.check_snapshot` for the values and ``tolerance``.
        """
        __tracebackhide__ = True
        if name is not None and not re.fullmatch(r"[A-Za-z0-9_-]+", name):
            raise ValueError("snapshot name must contain only letters, digits, _ and -")
        config = self._node.config
        folder = Path(self._node.path)
        relative = Path(folder.stem) / _file_name(self._node.nodeid, name)
        reference = folder.parent / "snapshots" / relative
        self._claim(reference, name)

        module = _shown(folder.parent, config)
        output = config.rootpath / config.getoption("--ck3-output") / "snapshots"
        if not Path(module).is_absolute():
            output /= module
        update = config.getoption(UPDATE_OPTION)
        try:
            status = check_snapshot(
                values,
                reference,
                update=update,
                tolerance=tolerance,
                received=output / relative,
            )
        except SnapshotError as exc:
            raise SnapshotError(
                f"{exc}\nIf these values are right, run again with {UPDATE_OPTION}."
            ) from None
        if status != "matched":
            self._state.written.append((status, reference))

    def _claim(self, reference: Path, name: str | None) -> None:
        """Refuse two checks that would share one file (Windows ignores the case)."""
        key = str(reference).casefold()
        if key in self._used:
            raise ValueError(
                "ck3_snapshot was already called in this test "
                + (f"with the name {name!r}" if name else "without a name")
                + ": give each check its own name"
            )
        self._used.add(key)
        owner = self._state.owners.setdefault(key, self._node.nodeid)
        if owner != self._node.nodeid:
            raise ValueError(f"{owner} already uses the reference file {reference.name}")


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.getgroup("puppetking", "Puppet King (Crusader Kings III)").addoption(
        UPDATE_OPTION,
        action="store_true",
        default=False,
        help="write the reference files of 'ck3_snapshot' that are missing or different",
    )


@pytest.fixture
def ck3_snapshot(request: pytest.FixtureRequest) -> SnapshotChecker:
    """Compare values with a reference text file kept next to the tests."""
    state = request.config.stash.setdefault(_STATE_KEY, _SnapshotState())
    return SnapshotChecker(request.node, state)


def pytest_terminal_summary(
    terminalreporter: pytest.TerminalReporter, config: pytest.Config
) -> None:
    state = config.stash.get(_STATE_KEY, None)
    if state is None or not state.written:
        return
    terminalreporter.write_sep("-", "Puppet King snapshots")
    for status, path in state.written:
        terminalreporter.write_line(f"{status}: {_shown(path, config)}")
    terminalreporter.write_line("Read the changes before you commit them.")
