# Testing a Mod with pytest

Puppet King ships a pytest plugin, so you can write Crusader Kings III tests as plain pytest functions and run a whole suite with one command and one game launch. This guide takes you from install to a first passing suite. The exact options and fixtures are listed in the [API Reference](api.md#pytest-plugin).

## Install

```bash
pip install "puppetking[pytest]"
```

The `[pytest]` extra adds pytest itself; the plugin is part of every `puppetking` install and pytest loads it on its own, with no `conftest.py` to copy. To leave it out of a run, pass `-p no:puppetking`.

The plugin is not in a published release yet (it comes after 0.1.1). Until then, install from the repository:

```bash
pip install "puppetking[pytest] @ git+https://github.com/aThorigny/puppetking"
```

Puppet King runs on Windows only (see the [prerequisites](getting-started.md#prerequisites)). Run `python -m puppetking doctor` once to check your setup (see [Getting Started](getting-started.md)).

## Prepare a Throwaway Save

Game tests load a save and play on from it. Use a save made for testing, never one of your campaigns:

1. Start a new game in CK3 (not Ironman: console commands are disabled in Ironman).
2. Save under a clear name, for example `MyMod_Test_1066_09_15`, and quit the game.

Pass the save name without `.ck3`. Close the game before every test run: Puppet King refuses to launch while CK3 is already running.

## Write Tests

Ask for the `game` fixture in a test function. It is the running game, a [`Game`](api.md#game) object, so every `Game` method is available: `run`, `response`, `advance`, `advance_to`, `save`, `shortcut`.

```python
def test_one_day_passes(game):
    game.advance(1)
    assert game.response("tick_day 1") == "Game ticked 1 days."
```

A complete example with two tests is in [`examples/pytest/test_my_mod.py`](../examples/pytest/test_my_mod.py).

## Run the Suite

Game tests only run when you ask for them:

```bash
python -m pytest --run-game --ck3-save MyMod_Test_1066_09_15
```

| Option | Meaning |
|---|---|
| `--run-game` | Run the tests that use the game. Without it, they are skipped. |
| `--ck3-save NAME` | Throwaway save to load, without `.ck3`. Required with `--run-game`. You can set the `PUPPETKING_TEST_SAVE` environment variable instead. |
| `--ck3-output DIR` | Folder for the saves made during the run and the guardian backup, relative to the pytest rootdir (the folder that holds your `pytest.ini`, `pyproject.toml` or other pytest config file), not to the folder you start pytest from. Default: `puppetking-results`. |
| `--ck3-mods NAME` | Mod to enable for the run, written to `dlc_load.json` before launch and restored afterwards. Repeat the option for several mods. |

Without `--run-game`, every test that uses the `game` fixture, or is marked `@pytest.mark.game`, is skipped with the reason `launches the real game: pass --run-game to run`. Your other tests still run, so the same suite works in CI where the game is not installed.

Tests that use the fixture also get the `game` marker, so you can select or leave them out:

```bash
python -m pytest -m "not game"
```

Loading the save takes one to two minutes. The game is launched once, when the first game test starts, and closed after the last test of the run.

## One Game for the Whole Run

The `game` fixture is session-scoped: **every test shares the same running game**. Whatever a test changes, such as the date, effects run from the console or characters, is still there in the next test. pytest does not reset the game between tests.

- Write each test so it passes whatever ran before it. For example, compare against values read at the start of the test, not against the date of the save.
- Do not rely on the order of the tests.
- When a test really needs a fresh save, launch your own game in it with `Game.launch` (see [Run Your First Script](getting-started.md#3-run-your-first-script)). It costs another launch, and the session game must not be running at that moment: put such tests in a separate run.

## What the Guardian Protects

Before launching the game, Puppet King backs up your player files: the loaded save, autosaves, `last_save.ck3`, `continue_game.json`, `pdx_settings.txt`, `dlc_load.json` and `console_history.txt`. At the end of the run it closes the game, moves the saves made by the tests into the output folder, and puts every changed player file back.

This also happens when a test fails or when you stop the run with Ctrl+C. If the Python process itself is killed, the backup stays in `<output>/_guardian_backup`: see [Recovery After a Crash](safety.md#recovery-after-a-crash-or-interrupted-script) to restore it. Before the next run, Puppet King refuses to start while that backup is still there, so nothing is overwritten.

The full list of checks and restored files is in [Save Safety and Crash Recovery](safety.md).

## See Also

- [API Reference: pytest plugin](api.md#pytest-plugin)
- [Getting Started](getting-started.md)
- [Measured Game Facts](measured-facts.md) — console replies and other game behavior Puppet King relies on.
- [Documentation Index](README.md)
