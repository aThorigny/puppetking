"""Shared pytest configuration: opt-in tests that drive the real game."""

from __future__ import annotations

import os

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
        "--game-save",
        default=os.environ.get(SAVE_ENV),
        help=(
            "throwaway save used by 'game' tests: name inside 'save games', without .ck3 "
            f"(default: ${SAVE_ENV})"
        ),
    )


def pytest_configure(config: pytest.Config) -> None:
    if config.getoption("--run-game") and not config.getoption("--game-save"):
        raise pytest.UsageError(
            f"--run-game needs a throwaway save: pass --game-save NAME or set {SAVE_ENV}"
        )


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if config.getoption("--run-game"):
        return
    skip_game = pytest.mark.skip(reason="launches the real game: pass --run-game to run")
    for item in items:
        if item.get_closest_marker("game") is not None:
            item.add_marker(skip_game)


@pytest.fixture
def game_save(request: pytest.FixtureRequest) -> str:
    """Name of the throwaway save given with --game-save."""
    return request.config.getoption("--game-save")
