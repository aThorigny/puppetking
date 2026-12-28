# Testing a Mod with pytest

Puppet King ships a pytest plugin, so you can write Crusader Kings III tests as plain pytest functions and run a whole suite with one command and one game launch. This guide takes you from install to a first passing suite. The exact options and fixtures are listed in the [API Reference](api.md#pytest-plugin).

## Install

```bash
pip install "puppetking[pytest]"
```

The `[pytest]` extra adds pytest itself; the plugin is part of every `puppetking` install and pytest loads it on its own, with no `conftest.py` to copy. To leave it out of a run, pass `-p no:puppetking`.

The plugin ships with Puppet King 0.2.0 and later.

Puppet King runs on Windows only (see the [prerequisites](getting-started.md#before-you-start)). Run `python -m puppetking doctor` once to check your setup (see [Getting Started](getting-started.md)).

## Prepare a Throwaway Save

Game tests load a save and play on from it. Use a save made for testing, never one of your campaigns:

1. Start a new game in CK3 (not Ironman: console commands are disabled in Ironman).
2. Save under a clear name, for example `MyMod_Test_1066_09_15`, and quit the game.

Pass the save name without `.ck3`. Close the game before every test run: Puppet King [waits](queue.md) while CK3 is already running, up to one hour.

## Write Tests

Ask for the `game` fixture in a test function. It is the running game, a [`Game`](api.md#game) object, so every `Game` method is available: `run`, `response`, `advance`, `advance_to`, `save`, `shortcut`.

```python
def test_one_day_passes(game):
    game.advance(1)
    assert game.response("tick_day 1") == "Game ticked 1 days."
```

If `game.response` raises `LogSilent`, the game has [stopped writing console replies](api.md#gameresponse): this is not a failure of your mod, but every later test of the same run that reads a reply fails too. A reload does not help: run these tests again in a new launch. The silence has been seen during long advances, so read replies before them when you can, and check their result in a save.

A complete example with three tests (including one marked `fresh_save`) is in [`examples/pytest/test_my_mod.py`](../examples/pytest/test_my_mod.py).

## Wait for an Event

Mod events often fire "within N days" rather than on a known day. `game.expect_text` advances the game one day at a time and stops as soon as a text is read on screen; it needs the screen extra (`pip install "puppetking[screen]"`):

```python
def test_my_event_fires(game):
    game.run("run start_my_event.txt")  # a run file that schedules your event
    days = game.expect_text("My Event", within_days=10)
    assert days <= 5
```

If the text is not read within the budget, the test fails with `WaitTimeout`, the last lines read on screen, and a screenshot linked in `report.md`. Each day costs two console commands (about 5 s expected `[?]`, 14 s before they were typed faster `[T]`), so keep `within_days` small or raise `step_days`. For conditions that are not on screen, use [`game.wait_until`](api.md#gamewait_until) with your own check.

## Check What Changed in a Save

To assert on game state after an action, save with `game.save(...)`, open the file with [`Save.open`](api.md#saveopen), and group assertions in `save.check()` so one run reports every failure together (copy `examples/run/puppetking_sample.txt` into the `run` folder of the CK3 user directory first):

```python
from puppetking import Save


def test_effect_adds_gold(game):
    game.run("run puppetking_sample.txt")
    saved = game.save("after_effect")
    with Save.open(saved) as save:
        me = save.character(save.player_id)
        with save.check() as check:
            check.true(me.alive, "played character is alive")
            check.at_least(me.gold, 100, "gold after effect")
```

See [Reading and Checking Saves](saves.md) for raw paths, `Save.diff`, and format limits.

To compare many values with a reference file kept next to your tests, use the `ck3_snapshot` fixture. To follow a value over several months, use `track_values`. Both are explained in [Checking and Following Values](values.md).

## Run the Suite

Game tests only run when you ask for them:

```bash
python -m pytest --run-game --ck3-save MyMod_Test_1066_09_15
```

| Option | Meaning |
|---|---|
| `--run-game` | Run the tests that use the game. Without it, they are skipped. |
| `--ck3-save NAME` | Throwaway save to load, without `.ck3`. Required with `--run-game`. You can set the `PUPPETKING_TEST_SAVE` environment variable instead. |
| `--ck3-output FOLDER` | Folder for the saves made during the run and the guardian backup, relative to the pytest rootdir (the folder that holds your `pytest.ini`, `pyproject.toml` or other pytest config file), not to the folder you start pytest from. Default: `puppetking-results`. |
| `--ck3-mods NAME` | Mod descriptor to enable for the run, `mod/<name>.mod`, written to `dlc_load.json` before launch and restored afterwards. Repeat the option for several mods. |
| `--ck3-option OPTION` | Extra command-line option passed to the game. Repeat for several options, and write it with `=` (a value starting with `-` is refused after a space). See [Running Tests on a Separate Copy of the Game](safety.md#running-tests-on-a-separate-copy-of-the-game). |
| `--ck3-user-dir FOLDER` | Existing CK3 user folder to use instead of the one in Documents, relative to the rootdir. Its saves, settings and mods are used, backed up and restored. See [a separate copy of the game](safety.md#running-tests-on-a-separate-copy-of-the-game). |
| `--ck3-console-scancode CODE` | Code of the console key, when it is not the one left of `1`. Default: `0x29`. See [Keyboard Handling](keyboard.md#3-console-toggle-key-console_scancode-t). |
| `--ck3-wait MINUTES` | How long to wait while another program or you use the game. Default: `60`; `0` gives up at once. See [Sharing the Game](queue.md). |
| `--ck3-no-failure-save` | Do not save the game when a test fails. |
| `--ck3-no-failure-capture` | Do not capture the screen when a test fails. |
| `--ck3-trace {off,on,on-failure}` | Capture the screen at the start of each game test and after each of its steps (needs the screen extra). `on` keeps every image, `on-failure` keeps those of failed tests and deletes the others. Default: `off`. See [Capture Every Step](#capture-every-step---ck3-trace). |
| `--ck3-fail-on-errors` | Fail a test that adds lines to the game's `error.log`. |
| `--ck3-fail-on-mod-loading-errors` | Fail the run (exit code 1) when `error.log` lines written while loading name a file of a mod given with `--ck3-mods`. |
| `--ck3-no-tiger` | Do not check the mod files with ck3-tiger, if it is installed, before the launch. See [Checking Before Each Launch](mods.md#checking-before-each-launch). |
| `--ck3-tiger-baseline FILE` | Show only the ck3-tiger remarks that are not in this record, saved by `python -m puppetking tiger`. Relative to the pytest rootdir. |
| `--ck3-tiger-stop` | Do not launch the game when ck3-tiger has a new `error` or `fatal` remark, or could not check: pytest then stops with exit code 2, and no test is marked as failed. Needs `--ck3-tiger-baseline`. |
| `--ck3-isolation {none,reload}` | `reload` reloads the starting save before every game test (about 45 s to over a minute each), as if each one were marked `fresh_save`. Default `none`: only tests marked `@pytest.mark.fresh_save` are reloaded. See [One Game for the Whole Run](#one-game-for-the-whole-run) and [the API reference](api.md#starting-a-test-from-the-starting-save-fresh_save). |
| `--ck3-retries N` | Try a failed game test again, up to `N` times, each time from the starting save. A test that then passes is reported as flaky, and the run still fails. Default: `0`. Needs the screen extra. See [Try a Failed Test Again](#try-a-failed-test-again---ck3-retries). |
| `--ck3-allow-flaky` | Do not fail the run because of flaky tests. |
| `--ck3-keep-open` | After the first failed game test, leave the game open until you press Enter or quit the game (30 minutes at most), then restore your files and end the run. See [Look Around After a Failure](#look-around-after-a-failure---ck3-keep-open). |
| `--ck3-series NAME` | Series name in the timing journal. Default: the name of the pytest root folder. See [Timing and Progress](#timing-and-progress). |
| `--ck3-journal FILE` | Timing journal file, relative to the pytest rootdir. Default: the per-user journal `%LOCALAPPDATA%\puppetking\timings.jsonl`. |
| `--ck3-results FILE` | Results file to compare with another run, relative to the pytest rootdir. Default: `results.json` in the output folder. An existing file is kept under a dated name. See [Compare Two Runs](report.md#compare-two-runs). |
| `--ck3-max-runs N`, `--ck3-max-age-days DAYS`, `--ck3-max-size SIZE`, `--ck3-compress` | Before the launch, delete or compress the files of old runs in the output folder. Off by default. See [Disk Space and Old Runs](disk-space.md). |
| `--ck3-milestones 25,50,75` | Percentages of the run (whole numbers from 1 to 99) that send a milestone event, for example to Discord. Off by default. |
| `--ck3-update-snapshots` | Write the reference files of `ck3_snapshot` that are missing or different, instead of failing. See [Snapshots](values.md#snapshots). |

Without `--run-game`, every test that uses the `game` fixture, or is marked `@pytest.mark.game`, is skipped with the reason `launches the real game: pass --run-game to run`. Your other tests still run, so the same suite works in CI where the game is not installed.

Tests that use the fixture also get the `game` marker, so you can select or leave them out:

```bash
python -m pytest -m "not game"
```

Loading the save takes one to three minutes. The game is launched once, when the first game test starts, and closed after the last test of the run.

## One Game for the Whole Run

The `game` fixture is session-scoped: by default, **every test shares the same running game**. Whatever a test changes — the date, console effects, characters — is still there in the next test. pytest does not reset the game between tests unless you ask for it.

- Write each test so it passes whatever ran before it whenever you can. For example, compare against values read at the start of the test, not against the date of the starting save, and do not rely on the order of the tests.

### Isolating One Test (`@pytest.mark.fresh_save`)

When a test needs the untouched starting save, mark it with `@pytest.mark.fresh_save` (the marker also works on a class or on a whole module with `pytestmark = pytest.mark.fresh_save`, and works with `--strict-markers`):

```python
import pytest


@pytest.mark.fresh_save
def test_starts_from_starting_date(game):
    assert game.date == game.save_date
    game.advance(1)
```

Before the test runs, the plugin calls [`game.reload()`](api.md#gamereload), which reloads the starting save through the pause menu without restarting CK3. The very first game test of the run (whose setup just launched the game) is not reloaded when `game.history` is still empty, because the game is already on the starting save. The marker does nothing on tests that do not use the plugin's `game` fixture, and marked tests are still skipped without `--run-game`.

### Isolating the Whole Run (`--ck3-isolation=reload`)

To reload the starting save before every game test without marking each one, pass `--ck3-isolation=reload`:

```bash
python -m pytest --run-game --ck3-save MyMod_Test_1066_09_15 --ck3-isolation=reload
```

This follows the exact same rules as `@pytest.mark.fresh_save` (including skipping the reload on the first game test when nothing was sent to the game yet). With the default `--ck3-isolation=none`, only tests marked `fresh_save` are reloaded.

### Cost and Rule of Thumb

Reloading is not free: expect **about 45 s to over a minute per reload depending on the machine and on how far down the list the save is** (measured on a laptop with CK3 1.21.2: 46 to 74 s `[T]`, and 1 min 40 s to 1 min 50 s when CK3 stops writing to `debug.log`, see [Measured Game Facts](measured-facts.md)), so **20 isolated tests add roughly 15 to 25 minutes**.

Rule of thumb: keep most tests on the shared game, and isolate only where one test changes something that other tests read. The reload runs **before** the marked test, not after it, so mark the tests that read that state and need it unmodified. Save `--ck3-isolation=reload` for thorough runs (such as nightly runs) where total duration matters less.

### What Reloading Needs

- **The `[screen]` extra** (`pip install "puppetking[screen]"`): `game.reload()` uses screen capture and OCR. With `--run-game`, if any collected game test needs a fresh save (via `fresh_save` or `--ck3-isolation=reload`) and the screen packages are missing, pytest stops with a usage error before launching CK3.
- **The English UI**: OCR matches the English pause and load menu labels (`Load Game`, `Show Invalid Savegames`, `Filename:`, `Load`).
- **The mouse borrowed three times per reload**: once each to click `Load Game`, the starting save entry, and `Load` (plus brief scroll loans if the starting save is further down the list, and two or three more loans if the load menu was [too dark to be read](api.md#when-the-load-menu-is-too-dark)). Under the default `shared` mouse policy (see [Mouse policies](api.md#policies-mouse_policy)), each loan waits for the mouse to be idle, emits a beep with a short warning, and can be refused or cut short with the `Pause` key.
- **A throwaway save that is not an Ironman save**: `Game.launch()` rejects Ironman saves upfront, and `reload()` checks `Filename: <save>` before clicking `Load`.

### When a Reload Fails

If `game.reload()` fails during a test's setup:

- That test is reported as an **error** in setup (its body does not run and no failure save is written).
- Every remaining test that uses `game` fails fast at setup (`game not trusted after a failed reload in <test>`) before its fixtures run, and **nothing more is sent to the game**.
- Tests that do not use `game` still run, and the game is still closed and player files restored by the guardian at the end of the session.

In `report.md`, the header records the isolation mode, the number of reloads and their total time; each reloaded test lists its reload commands with `(step: reload)` and a `Fresh save:` status line. Lines written to `error.log` during a reload appear under **Game errors during reload** and do not trigger `--ck3-fail-on-errors`.

### What the Reload Does Not Reset (Fixture Scope)

The reload runs during setup **after** the `game` fixture and any session-, module-, or class-scoped fixtures, and **before** the test's own function-scoped fixtures:

- Whatever a class-, module-, or session-scoped fixture changed in the game is **undone** by the reload (and any Python state held in those fixtures is not reset).
- Put in-game setup needed by isolated tests in **function-scoped fixtures**, or do not mark tests that rely on wider-scoped in-game setup with `fresh_save` (and do not run them with `--ck3-isolation=reload`).
- Keyboard shortcuts and mouse actions are not recorded in `game.history`, so on the first game test a wider-scoped fixture that only used them will not trigger a reload.

## Try a Failed Test Again (`--ck3-retries`)

A test can fail for a reason that has nothing to do with your mod: an event that came first, a slow screen. To find out, try it again from a clean start:

```bash
python -m pytest --run-game --ck3-save MyMod_Test_1066_09_15 --ck3-retries 1
```

When a game test fails, Puppet King reloads the starting save, as for [`fresh_save`](#isolating-one-test-pytestmarkfresh_save), and runs the test again with new function-scoped fixtures. A test that fails and then passes is **flaky**.

A retry never hides a failure:

- A flaky test is shown as `FLAKY`, not as passed, and **the run still ends with exit code 1**. Pass `--ck3-allow-flaky` to end with 0 when flaky tests are the only problem; they are reported all the same.
- pytest prints the error of each failed attempt at the end of the run, under `Puppet King: tests tried again`.
- `report.md` and `report.html` show every attempt, each with its own steps, commands, error, failure capture and failure save. With `--ck3-trace=on-failure`, the images of all the attempts of a flaky test are kept, so you can compare the one that failed with the one that passed.
- In the [timing journal](timing.md), `status.json` and Discord messages, a flaky test counts as failed, so the time of its two attempts does not disturb the estimates.
- With `--junitxml`, each failed attempt is in the test case, as Maven Surefire writes it: `flakyFailure` (or `flakyError` for a failed setup) when the last attempt did not fail, `rerunFailure` (`rerunError`) when it did. The test case also has the properties `ck3_attempts` and `ck3_flaky`. As with Surefire, a flaky test is not counted in `failures`: a tool that does not know these elements shows it as passed, even though the run failed.

Before you use it:

- **A retry changes the game for the tests that follow.** With the shared game, they continue from the starting save plus what the retried test did, and no longer from what the earlier tests left. The reload also undoes what class-, module- and session-scoped fixtures changed in the game. If your tests depend on one of these, use `--ck3-isolation=reload` or mark them `fresh_save`.
- A test can also pass the second time because it needed a clean start all along. If it is always flaky, mark it `fresh_save`, or look for the earlier test that disturbs it.
- Each retry costs one reload (see [Cost and Rule of Thumb](#cost-and-rule-of-thumb)) plus the duration of the test, and has the [same needs](#what-reloading-needs) as a reload.

**pytest-rerunfailures.** Its `--reruns` option does not apply to the tests that use the game when `--ck3-retries` is passed: Puppet King tries them again itself, and pytest-rerunfailures still handles the other tests. Without `--ck3-retries`, `--reruns` runs a failed game test again in the same game, without reloading the save, and `report.md` shows it as passed if it passes then; pytest warns about it at the start of the run.

A test is not tried again when its teardown fails, when a class-, module- or session-scoped fixture failed, when only subtests failed, or when the game is no longer running. If the reload before a retry fails, the remaining game tests stop, as described in [When a Reload Fails](#when-a-reload-fails).

## Timing and Progress

With `--run-game`, the whole pytest run is a **series** and each test that uses the game is a **scenario**, named after its pytest node id (for example `tests/test_my_mod.py::test_event_fires`). The game launch, during the first test, and the close, after the last one, belong to the series but to no test, so a test's duration does not include them. Everything described in [Timing a Series, Progress and Notifications](timing.md) then works without writing any `Series` code:

- After collection, pytest prints how long the run should take, from the timings of past runs of the same series:

  ```text
  [my-mod] estimated duration: about 12 min
  ```

- To see the estimate without launching the game, add `--collect-only` (`--ck3-save` is still required with `--run-game`):

  ```bash
  python -m pytest --run-game --ck3-save MyMod_Test_1066_09_15 --collect-only
  ```

- A short progress line is printed at the start of each game step, such as `[2/5 tests/test_my_mod.py::test_event_fires] advance 30 days - about 6 min left`.
- `status.json` in the output folder shows the progress at any time; read it from another terminal with `python -m puppetking status puppetking-results`.
- A step that runs far longer than usual prints one warning; nothing is stopped.
- Set `PUPPETKING_DISCORD_WEBHOOK` to be told on Discord when the run ends, a test fails or a step looks stuck. The webhook is read only from that environment variable, never from a command-line option: see [Discord Webhook](timing.md#discord-webhook) for how to keep it safe. Add `--ck3-milestones 25,50,75` to be told along the way.

The plugin's own per-test steps are not written to the journal; the steps you open with `game.step(...)` are.

Only finished runs feed later estimates: a run that selects no game test records nothing, a test cut short by Ctrl+C is recorded as interrupted, and a run whose game did not start is recorded as failed.

Without `--run-game`, nothing is timed and no journal, status file or extra line is written.

## Report

When you pass `--run-game`, Puppet King writes `report.md` in the output folder at the end of the run (overwriting any previous report) and pytest prints its path. Without `--run-game`, no report is written.

It also writes `report.html` from the same data: a page to open in your browser, offline, to search the tests and replay a failed one step by step. See [Reading the HTML Report](report.md). The rest of this section is about `report.md`.

A third file, `results.json`, holds only the result of each test. `python -m puppetking compare-runs` reads two of them to show what changed, for example after a game update: see [Compare Two Runs](report.md#compare-two-runs).

The report lists the Puppet King version, the start time of the run, the series name, the version of the game that ran (`unknown` when it cannot be read from the install folder), the loaded save, the in-game dates at the start and end of the run, the test totals, the real duration of the run next to the estimate given at the start (or "no estimate"), the disk space taken by the saves and captures of this run (files left by earlier runs, reports and logs are not counted), the steps from which CK3 [stopped writing to `debug.log`](report.md#what-can-be-late-or-missing) if it did, and the guardian summary. When [ck3-tiger checked the mod files](mods.md#checking-before-each-launch) before the launch, its remarks have their own section, **Mod files checked by ck3-tiger**: they come from that program, not from the game, and can be wrong. For each test it records the status, duration, the game steps with their duration (a step that ran far longer than usual is marked **slow**), console commands sent during that test (automatic probes and separators sent by `run()`, `advance()`, and `response()` are listed with the mark `(probe)`), the screen at the moment of failure, links to any other screen captures, the failure save if one was taken, and the error. Commands and captures recorded inside a `game.step(...)` block opened by the test stay under that test, followed by the step path, outermost first, written `(step: outer > inner)` (after `(probe)` for a probe). Paths inside the output folder are relative, your home folder becomes `~` and other absolute paths are shortened. Read the file before you share it: an error message can contain any text.

````markdown
# Puppet King report

- Puppet King: 0.4.0
- Date: 2026-12-22 02:14:05 +01:00
- Series: my-mod
- Game version: 1.21.1.1
- Save: MyMod_Test_1066_09_15
- In-game dates: 1066.9.15 -> 1066.10.16
- Results: 1 passed, 1 failed, 0 skipped, 0 error
- Duration: 3 min 12 s, estimated about 3 min
- Isolation: none
- Disk space: 167 MB: 1 failure save 167 MB, captures 0.3 MB

## Guardian

- Restored: `console_history.txt`

## Tests

### `tests/test_my_mod.py::test_one_day_passes`

Status: passed (0.84 s)

#### Step timings

- `tick_day 1` (run): 0.6 s

#### Commands

- `tick_day 1`

### `tests/test_my_mod.py::test_event_fires`

Status: failed (31.20 s)

#### Step timings

- `trigger_event my_mod.1` (run): 0.5 s
- `tick_day 30` (run): 13 s **slow**
- `one month` (step): 14 s
- `wait` (step): 14 s

Failure capture: [test_my_mod_test_event_fires_failure.webp](<report-files/captures/test_my_mod_test_event_fires_failure.webp>)

Failure save: [failure_tests_test_my_mod_py_test_event_fires_001.ck3](<failure_tests_test_my_mod_py_test_event_fires_001.ck3>)

#### Commands

- `trigger_event my_mod.1`
- `tick_day 30` (step: wait > one month)
- `effect debug_log_date = yes` (probe) (step: wait > one month)
- `save failure_tests_test_my_mod_py_test_event_fires_001`

#### Error

```text
AssertionError: expected text not found after 10 s: 'My event'
```
````

### See the Screen at the Point of Failure

When the body of a test that uses `game` fails and the screen extra is installed (`pip install "puppetking[screen]"`), Puppet King captures the game window before it writes the failure save, into `report-files/captures/` in the output folder (WebP, at most 1920 pixels wide). `report.md` links it as `Failure capture`, or says why there is none: extra not installed, game closed, or capture failed. A failed capture never changes the test result. The next run replaces the image of a test that fails again. Pass `--ck3-no-failure-capture` to turn this off.

A capture is an image of the game: look at it before you share the report.

### Capture Every Step (`--ck3-trace`)

```bash
python -m pytest --run-game --ck3-save MyMod_Test_1066_09_15 --ck3-trace=on-failure
```

Puppet King then captures the game window when a game test starts and after each `reload`, `run`, `advance`, `wait_until` or `expect_text`, into `report-files/captures/<test>/`. The image taken after a step also shows the screen before the next one. A new one is taken before a step when the screen may have changed since: after `game.shortcut(...)` or a mouse loan, and after an advance of 10 days or fewer or a `tick_day` command, because their days can still be passing when they return.

- With `on-failure`, every test is captured, since nobody knows which one will fail; the images of a test that did not fail are deleted at its end. Those of a test stopped by hand (Ctrl+C) are kept, since it is often the one that hung. Only images written by the current run are deleted.
- The option is `off` by default because captures take time: about 0.6 s and 100 KB per step in 1920×1080 `[T]` (22 December 2026, CK3 1.21.1.1).
- Without the screen extra, one warning is printed and the run goes on without captures. After 3 capture errors in a row, captures stop for the run and `report.md` says so.
- The time spent capturing is left out of the step durations, so the warnings about slow steps do not change. It is part of the duration of each test and of the whole run: after you change the mode, the estimate is off for the first runs.
- These images are shown in `report.html`, where you can [replay a test](report.md#replay-a-failed-test), not in `report.md`, which only shows the mode on its `Step captures` line.

### Look Around After a Failure (`--ck3-keep-open`)

```bash
python -m pytest --run-game --ck3-save MyMod_Test_1066_09_15 --ck3-keep-open
```

At the first game test that fails in its setup or its body, Puppet King stops sending commands and leaves the game open, as the test left it: open windows, use the console, let time pass. The failure capture and the failure save are already written, and the fixtures of the test have not been torn down yet. With `--ck3-retries`, this happens only after the last attempt.

When you have seen enough, press Enter in the terminal or quit the game. Puppet King then closes the game, restores your files, writes the reports and ends the run. **The remaining tests do not run**: you may have changed anything in the game. If nobody answers, the game is closed after 30 minutes, so that a run left alone still ends.

- **Your files are still protected.** They are restored only once the game is closed, so do not start CK3 again, or play one of your campaigns in that window, before the run has ended. Saves you make while looking around are moved to the output folder: give them a new name, because only the starting save and the autosaves are backed up, and a `save` over one of your other saves cannot be undone.
- If you close the terminal, the game stays open and your files are restored when you quit it. See [When Python Is Killed](safety.md#when-python-is-killed).
- Without a terminal that can read the keyboard (the test panel of an editor, some Git Bash windows), quit the game to go on.
- The time you spend looking is shown on its own line in the report (`Left open: ...`). It is not part of the durations or of the estimates.
- The option is refused when the `CI` environment variable is set, because nobody would be there to go on.

### Reopen the Game at the Point of Failure

When a test that uses `game` fails, Puppet King saves the game into the output folder as `failure_<test>_<n>.ck3` (pass `--ck3-no-failure-save` to turn this off). The `save` command also appears under the test's commands in `report.md`. If the game process had already exited (for example after a crash), no save is written and the report says why (`No failure save: ...`).

To inspect the game at that exact point:

1. Close any running Puppet King session.
2. Copy the `.ck3` file from the output folder into `Documents\Paradox Interactive\Crusader Kings III\save games`.
3. Launch CK3 and open it from **Load Game**.

**Puppet King never copies a save into `save games` itself** — it only moves out the saves it created during a run — so copying the file is always your choice. The next test run with the same throwaway save leaves that file alone; it is yours, and you can delete it from `save games` yourself when you no longer need it.

### Game Errors

New lines written to the game's `error.log` during a test are listed under that test in `report.md`. Lines written while the save was loading are reported separately under `Game errors during loading`, and lines written while the game is closing are reported separately under `Game errors during shutdown`; neither is attributed to any test or causes a test to fail.

Pass `--ck3-fail-on-errors` to fail any test that produces new lines in `error.log`. If new lines appear during a test's setup (for example, in a fixture that sends a console command), the setup fails and the test body is not run. The base game already logs many errors on its own, so this option is most useful with a known throwaway save and a controlled set of mods.

Pass `--ck3-fail-on-mod-loading-errors` to check the lines written while loading against the mods passed with `--ck3-mods`. Puppet King reads each mod's folder from `path=` in its `mod/<name>.mod` descriptor and keeps only the loading errors that name a file inside one of those folders, as the file with the mistake (`in file: "..."`) or as a script that was running (`file: ... line: ...`). If any error matches (or if a mod descriptor cannot be read), the run exits with code 1 without marking any individual test as failed, and the matching lines are listed under `## Mod errors during loading` in `report.md`. When a mod replaces a file of the base game, an error that only went through that file is left out. This check stops when the save is loaded: an error made by a script during a test is listed under that test, and only `--ck3-fail-on-errors` fails it. Other `error.log` line formats (such as localization or GUI errors) are not measured (`[?]`).

CK3 recreates `error.log` on every launch and writes errors as the game runs (`[T]` CK3 1.21.1.1), so lines from earlier sessions never show up. Because the game writes asynchronously, a line triggered near the end of one test can appear during the next test; likewise, lines written while a test that does not use `game` is running are attributed to the next test that uses `game`.

## JUnit XML for CI

Most CI services read test results as JUnit XML, which pytest writes itself:

```bash
python -m pytest --run-game --ck3-save MyMod_Test_1066_09_15 --junitxml=results.xml
```

When the run launches the game, the plugin adds three properties to the test suite: the version of the game (`unknown` when it cannot be read), the version of Puppet King, and the name of the save, without its folder. They are written even when the game does not start.

```xml
<testsuite name="pytest" errors="0" failures="1" skipped="0" tests="2">
  <properties>
    <property name="ck3_version" value="1.21.1.1" />
    <property name="puppetking_version" value="0.4.0" />
    <property name="ck3_save" value="MyMod_Test_1066_09_15" />
  </properties>
  <!-- one testcase element per test -->
</testsuite>
```

Crusader Kings III must be installed on the machine that runs the tests, so GitHub's hosted runners cannot run them: use a self-hosted Windows runner. On a hosted runner, leave `--run-game` out; the game tests are then skipped and your other tests still run.

## What the Guardian Protects

Before launching the game, Puppet King backs up your player files: the loaded save, autosaves, `last_save.ck3`, `continue_game.json`, `pdx_settings.txt`, `dlc_load.json` and `console_history.txt`. At the end of the run it closes the game, moves the saves made by the tests into the output folder, and puts every changed player file back.

This also happens when a test fails or when you stop the run with Ctrl+C. If the Python process itself is killed, a second process restores your files once you quit the game: see [When Python Is Killed](safety.md#when-python-is-killed). If that process was stopped too, the backup stays in `<output>/_guardian_backup`: see [Recovery After a Crash](safety.md#recovery-after-a-crash-or-interrupted-script) to restore it. Before the next run, Puppet King refuses to start while that backup is still there, so nothing is overwritten.

The full list of checks and restored files is in [Save Safety and Crash Recovery](safety.md).

## See Also

- [Reading the HTML Report](report.md) — finding out why a test failed, step by step.
- [API Reference: pytest plugin](api.md#pytest-plugin)
- [Testing a Mod Without Writing Code](scenarios.md) — tests in small TOML files, also collected by pytest.
- [Reading and Checking Saves](saves.md) — opening saves offline, character views, soft checks, and `Save.diff`.
- [Getting Started](getting-started.md)
- [Measured Game Facts](measured-facts.md) — console replies and other game behavior Puppet King relies on.
- [Documentation Index](README.md)
