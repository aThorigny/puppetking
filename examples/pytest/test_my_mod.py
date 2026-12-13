"""Example pytest suite: two tests that share one running game.

Usage (CK3 closed, throwaway non-Ironman save, name without ``.ck3``):
    python -m pytest examples/pytest --run-game --ck3-save MyMod_Test_1066_09_15

Without ``--run-game`` both tests are skipped. The ``game`` fixture comes from the
Puppet King pytest plugin (``pip install "puppetking[pytest]"``): no conftest.py needed.

The game is launched once for the whole run, so each test reads what it needs at
its start and does not depend on what the other test did. See docs/pytest.md.
"""

import time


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
