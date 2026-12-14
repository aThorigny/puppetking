# Testing a Mod

Check your mod files statically with ck3-tiger first, then launch the real game with Puppet King to verify that the mod loads cleanly and behaves as expected.

## Recommended Flow: ck3-tiger, then Puppet King

1. **Run [ck3-tiger](https://github.com/amtep/tiger) first.** It checks your mod files without launching Crusader Kings III, so you can run it quickly after every edit to catch issues before waiting on a game launch. See the ck3-tiger README for installation and usage.
2. **Run Puppet King second.** Once static checks are clean, launch the real game with your mod enabled to see what the game reports and how your mod behaves in play.

## Launching the Game with Your Mod

Identify each mod by its descriptor path inside the `mod` folder of the CK3 user directory: `mod/<name>.mod` (`[T]` CK3 1.21.1.1).

With the Python API:

```python
from puppetking import Game

with Game.launch("MyMod_Test_1066_09_15", output="run", mods=("mod/my_mod.mod",)) as game:
    ...
```

With pytest, pass `--ck3-mods` (repeat the option to enable several mods):

```bash
python -m pytest --run-game --ck3-save MyMod_Test_1066_09_15 --ck3-mods mod/my_mod.mod
```

Before launching `ck3.exe`, Puppet King writes `enabled_mods` in `dlc_load.json` while keeping your existing `disabled_dlcs`. After the save finishes loading, it confirms every requested mod from its `<display name>|mod/<name>.mod|Enabled` line in `logs/debug.log`. If any mod is not confirmed, `Game.launch` raises `PilotError` naming the mod, closes the game, and restores your player files.

When the run ends, Puppet King restores `dlc_load.json` as it was before launch. If you did not have a `dlc_load.json` file, the one created for the run is moved to `<output>/dlc_load.created.json`, so it no longer affects your own games.

## Reading the Game's Errors

`game.errors()` returns the lines of `logs/error.log` written since the game was launched. CK3 recreates `error.log` on every launch and writes to it while the game runs (`[T]` CK3 1.21.1.1).

Because the base game writes errors of its own, snapshot the count before an action and check the new lines added afterward:

```python
before = len(game.errors())
game.run("...")  # any console command that exercises your mod
new_errors = game.errors()[before:]
assert not new_errors
```

When running with pytest, `report.md` lists the new `error.log` lines added during each test under `#### Game errors`, and lists lines written while loading separately under `## Game errors during loading`. Lines written while the game closes are listed under `## Game errors during shutdown` and never fail a test. Pass `--ck3-fail-on-errors` to fail any test that adds lines to `error.log` (see [Testing a Mod with pytest](pytest.md) for how lines are attributed to tests):

```bash
python -m pytest --run-game --ck3-save MyMod_Test_1066_09_15 --ck3-mods mod/my_mod.mod --ck3-fail-on-errors
```

Script errors in your mod's own files are written while the game loads, so they appear under `## Game errors during loading`, not under a test. `--ck3-fail-on-errors` does not fail any test for these lines; pass `--ck3-fail-on-mod-loading-errors` to fail the run (exit code 1, without marking any test as failed) when loading lines name a file inside a mod given with `--ck3-mods`, and list them under `## Mod errors during loading` in `report.md`:

```bash
python -m pytest --run-game --ck3-save MyMod_Test_1066_09_15 --ck3-mods mod/my_mod.mod --ck3-fail-on-mod-loading-errors
```

## Quick Load Check Without a Window

To verify that a mod loads through history without opening a window or loading a save, call `check_load()` (see [`check_load` and `LoadCheckResult`](api.md#check_load-and-loadcheckresult)):

```python
from puppetking import check_load

result = check_load(output="run", mods=("mod/my_mod.mod",))
assert result.ok
```

This runs CK3 with `-nographics -shutdown_after_history`, waits for it to exit on its own, confirms each requested mod in `debug.log`, returns the `error.log` lines from that launch, and restores player files. Measured `[T]` on CK3 1.21.1.1 (exits with code 0 in ~36 s); note that players report `-nographics` crashing on startup on CK3 1.16 through 1.20 (`[?]`, not measured).

## Limits

- **Base-game errors are not filtered.** The base game already writes errors to `error.log`. Compare `game.errors()` before and after an action rather than expecting an empty list; Puppet King does not filter known errors. `--ck3-fail-on-mod-loading-errors` only matches loading lines whose `in file: "..."` names a file inside a requested mod's folder (errors a mod triggers inside base-game files are not caught, and other line formats such as localization or GUI errors are not measured `[?]`).
- **One game for the whole run.** All tests in a pytest run share the same running game, so changes made by one test stay in place for the next.
- **Installed mods only.** Puppet King enables descriptors already present in the `mod` folder of the CK3 user directory (local mods, and Workshop mods once installed). It does not download or subscribe to mods (Paradox Launcher, Steam Workshop).
- **Windows only.** Puppet King runs on Windows only.
- **Never use an Ironman save.** Console commands are disabled in Ironman; always test with a plaintext throwaway save.

## See Also

- [Testing a Mod with pytest](pytest.md)
- [API Reference](api.md)
- [Save Safety and Crash Recovery](safety.md)
- [Measured Game Facts](measured-facts.md)
