"""Collect ``*.ck3test.toml`` files as pytest tests.

:mod:`puppetking.pytest_plugin` calls :func:`collect_scenario_file` for each file. A
scenario becomes an ordinary test function that uses the plugin's ``game`` fixture, so
the options, the shared game, the failure save, the timings and ``report.md`` work as
for a test written in Python.

An invalid file is a collection error, also without ``--run-game``: a suite can be
checked on a computer (or in a CI) that does not have the game.
"""

from __future__ import annotations

import re
import types
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from .extras import SCREEN_INSTALL, missing_screen_modules
from .scenario import SUFFIX, Scenario, ScenarioFileError, load_scenario

if TYPE_CHECKING:
    from .game import Game

__all__ = ["ScenarioFile", "ScenarioItem", "collect_scenario_file"]


def collect_scenario_file(file_path: Path, parent: pytest.Collector) -> ScenarioFile | None:
    """Return a collector for a scenario file, or ``None`` for any other file."""
    if not file_path.name.endswith(SUFFIX):
        return None
    return ScenarioFile.from_parent(parent, path=file_path)


class ScenarioFile(pytest.Module):
    """A scenario file, seen by pytest as a module holding one test function."""

    def _getobj(self) -> types.ModuleType:
        return types.ModuleType(self.path.name.removesuffix(SUFFIX))

    def collect(self) -> Iterator[pytest.Item]:
        try:
            scenario = load_scenario(self.path)
        except ScenarioFileError as exc:
            raise self.CollectError(str(exc)) from None

        def run(game: Game) -> None:
            from .scenario_run import run_scenario

            run_scenario(game, scenario, save_prefix=_save_prefix(self.nodeid)).raise_if_failed()

        item = ScenarioItem.from_parent(self, name="scenario", callobj=run)
        item.scenario = scenario
        if scenario.fresh_save:
            item.add_marker("fresh_save")
        yield item


class ScenarioItem(pytest.Function):
    """The test of a scenario file."""

    scenario: Scenario
    # Set when this run cannot play the scenario: the plugin then neither tries it again
    # nor leaves the game open, because the game has nothing to do with it.
    ck3_refused = False

    def setup(self) -> None:
        # Before the game fixture: a scenario that cannot run must not launch the game.
        reason = _mismatch(self.scenario, self.config)
        if reason is not None:
            self.ck3_refused = True
            pytest.fail(f"{self.path.name}: {reason}", pytrace=False)
        super().setup()

    def repr_failure(self, excinfo: pytest.ExceptionInfo[BaseException]) -> object:
        from .scenario_run import ScenarioFailed

        if isinstance(excinfo.value, ScenarioFailed):
            return str(excinfo.value)
        return super().repr_failure(excinfo)

    def reportinfo(self) -> tuple[Path, int, str]:
        return self.path, 0, self.scenario.name


def _mismatch(scenario: Scenario, config: pytest.Config) -> str | None:
    """Why the game shared by this pytest run cannot run ``scenario``, or ``None``."""
    alone = f"or run this file alone: python -m puppetking run {scenario.path.name}"
    save = config.getoption("--ck3-save")
    if scenario.save is not None and scenario.save != save:
        return (
            f'the scenario starts from the save "{scenario.save}" and this run uses "{save}": '
            f"pass --ck3-save {scenario.save}, {alone}"
        )
    missing = [mod for mod in scenario.mods if mod not in config.getoption("--ck3-mods")]
    if missing:
        options = " ".join(f'--ck3-mods "{mod}"' for mod in missing)
        return f"the scenario needs mods that this run does not enable: pass {options}, {alone}"
    if scenario.ai:
        return f"the scenario needs ai = true, which the pytest plugin does not offer: {alone}"
    if scenario.screen_line is not None:
        packages = missing_screen_modules()
        if packages:
            return (
                f"line {scenario.screen_line} reads the screen, and packages are missing: "
                f"{', '.join(packages)} ({SCREEN_INSTALL})"
            )
    return None


def _save_prefix(nodeid: str) -> str:
    """Prefix with the folders of the file: all the tests of a run share one output folder."""
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "_", nodeid.removesuffix(SUFFIX)).strip("_")
    return f"{cleaned[-60:].lstrip('_')}_" if cleaned else ""
