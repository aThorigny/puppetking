"""Example pytest suite: three tests on one running game, one with ``fresh_save``.

Usage (CK3 closed, throwaway non-Ironman save, name without ``.ck3``):
    python -m pytest examples/pytest --run-game --ck3-save MyMod_Test_1066_09_15

Without ``--run-game`` all three tests are skipped. The ``game`` fixture comes from
the Puppet King pytest plugin (``pip install "puppetking[pytest]"``): no conftest.py
needed.

The first two tests share the same running game, so each reads what it needs at its
start and does not depend on what earlier tests did. The third test is marked
``@pytest.mark.fresh_save``, so the plugin reloads the starting save before it runs
(requires ``pip install "puppetking[screen]"`` and the English UI; pass
``-m "not fresh_save"`` to run only the shared-game tests). See docs/pytest.md.
"""

import time

import pytest


def test_tick_day_reply(game):
    game.advance(1)
    assert game.response("tick_day 1") == "Game ticked 1 days."


def test_save_after_a_week(game):
    game.advance(7)
    # save() fails if the date written in the save is not the date Puppet King
    # expects after advancing, so this checks that the week really passed.
    # A unique name, because a save of that name must not exist yet.
    path = game.save(f"my_mod_week_{int(time.time())}")
    assert path.exists()


@pytest.mark.fresh_save
def test_starts_from_starting_date(game):
    # Reloaded through the pause menu before this test runs (needs the [screen]
    # extra and the English UI), so earlier advances are undone.
    assert game.date == game.save_date
    game.advance(1)
    assert game.date != game.save_date
