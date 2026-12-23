# When Crusader Kings III Updates

After an update, a failed test can come from Puppet King, from your mod, or from the game. This page gives the checks to run, in an order that tells them apart. Puppet King never starts them by itself.

- [For mod authors](#for-mod-authors)
- [Old saves](#old-saves)
- [For maintainers of Puppet King](#for-maintainers-of-puppet-king)

## For Mod Authors

The examples use the save `MyMod_Test_1066_09_15` and the mod `mod/my_mod.mod`: replace them with yours. Use a throwaway, non-Ironman save (see [Which Saves Work](getting-started.md#which-saves-work)), and close the game before each command. Run every command from the same folder, the one that holds your pytest configuration file: pytest writes the results files there.

### Before the Update

Keep two files from the version of the game you have now. Make them on a day when your tests pass: once the game is updated, it is too late.

1. **A run of your tests**, in `before-update.json`:

   ```bash
   python -m pytest --run-game --ck3-save MyMod_Test_1066_09_15 --ck3-mods mod/my_mod.mod --ck3-results before-update.json
   ```

2. **The errors written while your mod loads**, in `errors-before-update.json`:

   ```bash
   python -m puppetking errors --mod mod/my_mod.mod --save-baseline errors-before-update.json
   ```

   This is not the baseline [made without any mod](mods.md#showing-only-the-new-errors): it holds the errors of the game **and** of your mod, so that only what the update changed is shown later.

Run both again when your mod or your tests change. `--overwrite` lets the second command replace its file; the first one keeps the older file under a dated name.

### After the Update

Do these four steps in order. Each one relies on the one before.

#### 1. Check Puppet King

```bash
python -m puppetking selfcheck --save MyMod_Test_1066_09_15
```

It launches the game once and says, step by step, what works (see [Check that everything works in the game](getting-started.md#check-that-everything-works-in-the-game)). The mods of your current mod list are loaded too: to leave them out of this check, first choose a playset without mods in the game's launcher, and use a save made without them.

| Result | What it means |
|---|---|
| No step `failed` | Everything that was tried still works. A test that fails later points more to your mod, your test, or the game. |
| `launch the game and load the save` failed | The game, the save, or your mods can be the cause. Start the game by hand and load the save. If that works, Puppet King is the likely cause. |
| Another step `failed` | Puppet King may no longer work with this version. Do not trust the tests that use this step. |
| A step was `not tried` | The reason is on its line, such as a missing extra. Nothing is known about this step. |

If a step failed and the game works by hand, please open a [Game update compatibility](https://github.com/aThorigny/puppetking/issues/new?template=game_update.yml) issue with the whole output.

`python -m puppetking doctor` says, without starting the game, whether Puppet King was already measured on the new version. A version that was never measured is not refused: it may work.

#### 2. Compare the Errors of the Game

```bash
python -m puppetking errors --mod mod/my_mod.mod --baseline errors-before-update.json
```

| Exit code | What it means |
|---|---|
| `0` | No new error while loading. |
| `1` | New errors. Those in files of your mod are listed under its name: start with them. Errors in files of the game can come from the update alone, or from your mod. |
| `2` | The load failed, or a file cannot be read. The message says why. |

A warning says that the baseline was made with another version of the game: that is expected here.

To tell the errors of the game from those of your mod, load the game without any mod:

```bash
python -m puppetking errors --no-mods
```

If the game closes while it loads with your mods, see [Finding Which Mods Cause a Crash](mods.md#finding-which-mods-cause-a-crash).

#### 3. Run Your Tests Again

```bash
python -m pytest --run-game --ck3-save MyMod_Test_1066_09_15 --ck3-mods mod/my_mod.mod --ck3-results after-update.json
```

Use the same save, the same mods, and the same tests as before the update. Otherwise a difference can come from them.

#### 4. Compare the Two Runs

```bash
python -m puppetking compare-runs before-update.json after-update.json
```

It never launches the game. It starts with the version of the game of each run: check that they are the two you wanted to compare.

| Result | What to do |
|---|---|
| Nothing newly failing | Your tests see no change. This says nothing about what they do not test. |
| Newly failing, and step 1 had a failure | Look at Puppet King first: the test may fail only because of it. |
| Newly failing, and step 2 showed new errors in your mod | Correct these errors, then do steps 2 to 4 again. |
| Newly failing, and nothing else changed | The update may have changed the game, or a text or a value that your test expects. Read the test in [`report.html`](report.md). |

[Compare Two Runs](report.md#compare-two-runs) explains each list and the exit codes.

When everything is settled, make the two files of [Before the Update](#before-the-update) again, for the next one.

## Old Saves

**Puppet King cannot say whether a save made before an update loads after it.** This was not measured from one version to the next `[?]`. The only case written in [Measured Game Facts](measured-facts.md) is a save made with an older version (which one was not noted) that loaded and answered commands on CK3 1.21.1.1 `[T]` (12 December 2026).

So, for each update:

- Keep a copy of your test save outside `save games`.
- Let step 1 tell you whether it loads. A save that loads may still not hold what the new version expects.
- If it does not load, or if the game behaves strangely with it, make a new test save with the new version, and try step 1 with it. `compare-runs` then says that the two runs did not use the same save, if its name is different: a difference between them can come from the save.

## For Maintainers of Puppet King

A version enters the list of measured versions only after the **whole in-game test suite** passed on it. `selfcheck` is not enough: the suite runs the same steps, then longer ones.

### 1. Run the In-Game Test Suite

Use a throwaway save with a played character, the game in English, the `[screen]` extra, and the source code of Puppet King. A [separate user folder](safety.md#running-tests-on-a-separate-copy-of-the-game) is safer: add `--ck3-user-dir FOLDER`. Copy [`examples/run/puppetking_sample.txt`](../examples/run/puppetking_sample.txt) to the `run` folder of the user folder first, or one test is skipped. The reload borrows the mouse.

```bash
python -m pytest tests/test_game_live.py --run-game --ck3-save PK_Test_1066_09_15 -v
```

The run counts only if every test passed, with none skipped. The output folder then has `live-facts-<date>.json`, with the versions and the durations.

### 2. Repeat the Measurements That Need It

[Measured Game Facts](measured-facts.md) gives the version of each fact. The suite measures again those it uses. When one of its steps fails, repeat the measurements behind it:

| Failed step | Facts to measure again |
|---|---|
| `launch the game and load the save` | [Launch options and end of loading](measured-facts.md#launch-console-time-and-saves-t), [mod list](measured-facts.md#mods-and-error-log-t), [settings files](measured-facts.md#game-configuration-files-v) |
| `send a command`, `read its reply`, `read the date`, `advance time` | [Console key, replies, dates, and silent `debug.log`](measured-facts.md#launch-console-time-and-saves-t) |
| `save and read the save back` | [Save files](measured-facts.md#save-files-t) |
| `ask the running game` | [Live questions, `run` files, and `error.log`](measured-facts.md#launch-console-time-and-saves-t) |
| `send a shortcut` | [Keyboard shortcuts](measured-facts.md#keyboard-shortcuts-t) |
| `capture the window`, `read text on the screen`, `reload the save` | [Captures, OCR, mouse, and load menu](measured-facts.md#screen-capture-ocr-and-mouse-loans-t) |

The suite does not cover everything. After each update, also run once:

- `python -m puppetking errors --mod mod/my_mod.mod` with a small mod: loading without a window, the line of a loaded mod, and the form of `error.log`;
- a launch with a save made before the update, to add one case to [Old Saves](#old-saves).

The other facts keep the version they were measured on. Do not change that version without a new measurement.

### 3. Add the Version

Only after a full pass, in one pull request:

1. Write the run in [Measured Game Facts](measured-facts.md): the date, the computer, and `passed N out of N on CK3 <version>`.
2. Add the version at the end of `MEASURED_VERSIONS` in `src/puppetking/measured_versions.py`.
3. Run the check below. It names every place that does not match yet: the badge and one sentence in `README.md` and `README.fr.md`, the FAQ, and the documentation index.

   ```bash
   python -m pytest tests/test_version.py
   ```

**The badge changes in that same pull request, never before.** Until then, users of the new version see a notice that it was never measured. If the suite does not pass, leave the list and the badge as they are, and open a [Game update compatibility](https://github.com/aThorigny/puppetking/issues/new?template=game_update.yml) issue.

## See Also

- [Frequently Asked Questions](faq.md#what-happens-when-crusader-kings-iii-updates)
- [Testing a Mod](mods.md)
- [Testing a Mod with pytest](pytest.md)
- [Reading the HTML Report](report.md)
- [Documentation Index](README.md)
