"""pytest plugin: drive Crusader Kings III from your own test suite.

Registered by any install of ``puppetking`` through the ``pytest11`` entry point (the
``[pytest]`` extra only adds pytest), so pytest loads it in every project of that
environment. Turn it off with ``-p no:puppetking``, for one run or in ``addopts``.

It adds the ``game`` marker, a ``game`` fixture and these options:

``--run-game``
    Run the tests that use the game. Without it they are skipped.
``--ck3-save NAME``
    Throwaway save to load (name inside ``save games``, without ``.ck3``).
    Defaults to the ``PUPPETKING_TEST_SAVE`` environment variable.
``--ck3-output DIR``
    Folder for saves and guardian backups, relative to the rootdir
    (default: ``puppetking-results``).
``--ck3-mods NAME``
    Mod to enable; repeat the option for several mods.

Warning: the ``game`` fixture is session-scoped. The game is launched once and every
test that uses it shares the same running game: whatever a test changes (date, console
commands, characters) is still there for the next one. Write tests that do not depend
on their order, or launch your own ``Game`` when a test needs a fresh save.

Loading this plugin imports no Windows-only module: ``puppetking.game`` is imported
only when the ``game`` fixture is first used.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from puppetking.game import Game

SAVE_ENV = "PUPPETKING_TEST_SAVE"
SKIP_REASON = "launches the real game: pass --run-game to run"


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
        help="mod to enable when launching the game; repeat for several mods",
    )


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers",
        "game: launches the real Crusader Kings III; skipped unless --run-game is passed",
    )
    if config.getoption("--run-game") and not config.getoption("--ck3-save"):
        raise pytest.UsageError(
            f"--run-game needs a throwaway save: pass --ck3-save NAME or set {SAVE_ENV}"
        )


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


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    run_game = config.getoption("--run-game")
    for item in items:
        if _uses_plugin_game(item) and item.get_closest_marker("game") is None:
            item.add_marker(pytest.mark.game)
        if not run_game and item.get_closest_marker("game") is not None:
            item.add_marker(pytest.mark.skip(reason=SKIP_REASON))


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
    return pytestconfig.rootpath / pytestconfig.getoption("--ck3-output")


@pytest.fixture(scope="session")
def ck3_mods(pytestconfig: pytest.Config) -> tuple[str, ...]:
    """Mods given with --ck3-mods, in order."""
    return tuple(pytestconfig.getoption("--ck3-mods"))


@pytest.fixture(scope="session")
def game(
    pytestconfig: pytest.Config, ck3_save: str, ck3_output: Path, ck3_mods: tuple[str, ...]
) -> Iterator[Game]:
    """The running game, launched once for the whole session.

    The game state is shared between all tests that use this fixture: see the
    module docstring. The game is closed and the player files restored at the end of
    the session, also after a failed test or Ctrl+C.
    """
    if not pytestconfig.getoption("--run-game"):
        pytest.skip(SKIP_REASON)
    from puppetking.game import Game

    running = Game.launch(ck3_save, output=ck3_output, mods=ck3_mods)
    try:
        yield running
    finally:
        running.close()
