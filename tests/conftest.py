"""Shared pytest configuration: opt-in tests that drive the real game."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

SAVE_ENV = "PUPPETKING_TEST_SAVE"


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("puppetking")
    group.addoption(
        "--run-game",
        action="store_true",
        default=False,
        help="run tests marked 'game', which launch the real Crusader Kings III",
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
        "--ck3-output",
        default="puppetking-results",
        help=(
            "folder for the saves and guardian backups of 'game' tests, "
            "relative to the rootdir (default: puppetking-results)"
        ),
    )


def pytest_configure(config: pytest.Config) -> None:
    if config.getoption("--run-game") and not config.getoption("--ck3-save"):
        raise pytest.UsageError(
            f"--run-game needs a throwaway save: pass --ck3-save NAME or set {SAVE_ENV}"
        )


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if config.getoption("--run-game"):
        return
    skip_game = pytest.mark.skip(reason="launches the real game: pass --run-game to run")
    for item in items:
        if item.get_closest_marker("game") is not None:
            item.add_marker(skip_game)


@pytest.fixture
def ck3_save(request: pytest.FixtureRequest) -> str:
    """Name of the throwaway save given with --ck3-save."""
    return request.config.getoption("--ck3-save")


@pytest.fixture
def ck3_output(request: pytest.FixtureRequest) -> Path:
    """Fixed output folder for 'game' tests.

    Not pytest's tmp_path: pytest deletes old temporary folders, and the guardian
    keeps its backup of the player files here until they are restored.
    """
    return request.config.rootpath / request.config.getoption("--ck3-output")
