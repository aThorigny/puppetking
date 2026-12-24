# Reading the HTML Report

After a run with `--run-game`, Puppet King writes `report.html` in the output folder (`puppetking-results` by default), next to `report.md`. Both come from the same data: `report.md` is easy to paste into an issue, `report.html` is easier to search, and lets you replay a failed test step by step.

Open it with a double-click. It works offline: the page starts no server, opens no network port, and loads nothing from the internet.

The replay of a failed test looks like this (invented data):

```text
Back to all tests           [Copy summary] [Show failure save] [Next failure]
test_harvest_gives_gold   ✕ Failed   Started from a fresh save

=====================================================================
   |          |          |            |           |           |
   |         (2)        (3)          (4)         (5)         (✕)
  (1)      Command    Advance      Advance      Save     Failed here
 Reload     1.4 s       13 s     14 s, Game     5.9 s
  38 s                             error

[Side by side] [Before] [After] [Blink]      Step 4: Advance
+-----------------+ +-----------------+      Result        Time advanced
|                 | |                 |      Time          14 s, usually 13 s
|  screen before  | |  screen after   |      In-game date  1066.9.18 to 1066.10.18
|                 | |                 |      New game errors during this step
+-----------------+ +-----------------+      Console reply
[Play slideshow]                             Sent to the game
```

## Read the List

The top of the page gives the date, results, duration (with the estimate made before the run), game version, starting save, in-game dates, and disk space of the run.

Tests that failed come first, each with its error, the step where it failed, and the game screen at that moment. From there:

- **Replay this test** opens the test on the step where it failed.
- **Copy summary** copies a short text for an issue: test, game version, step, in-game date, error, and new game errors.
- **Show failure save** gives the name of the save written when the test failed, and how to [open it in the game](pytest.md#reopen-the-game-at-the-point-of-failure).

Use the search box to find a test by its name or by a command it sent, and the buttons to show only failed, passed, or skipped tests. Tests in error are counted with the failed ones. `xfailed` and `xpassed` tests are only under **All**.

With [`--ck3-retries`](pytest.md#try-a-failed-test-again---ck3-retries), a test that was tried again has one line per attempt (`attempt 1`, `attempt 2`), each with its own replay. When the last attempt did not fail, its line says **Flaky**. The results at the top count the test once.

The closed sections at the bottom show what takes disk space, which player files the guardian put back, and the errors the game wrote while loading or closing.

If the game did not start, the page says so and shows the launch error first.

## Replay a Failed Test

Each step hangs from a bar like a puppet on its string: the longer the string, the longer the step took. Click a step, or use the left and right arrow keys. Your browser's back button returns to the list, with your search still in place.

For each step you see the screen before and after it, and what is known about it: result, duration and usual duration, in-game dates, new game errors, console reply, lines from `debug.log`, and the commands sent. Commands marked `(probe)` were sent by Puppet King itself.

A good way to find the cause of a failure:

1. Read the error on the step where the test failed. **Failed here** means that no step failed: a check in your test did, right after the step before it.
2. If the page says that the game wrote an error at an earlier step, go there. It is often the real cause.
3. Go back step by step with the left arrow and look for the first screen that is not what you expected. **Blink** shows the two screens in turn at the same place, so that a small change stands out.
4. **Play slideshow** shows the whole test, one screen per step.

The line under the test name says whether the test started from a fresh save. If it continued from another test, that test may have changed the game: see [One Game for the Whole Run](pytest.md#one-game-for-the-whole-run).

### What Can Be Late or Missing

- The game writes `error.log` a little late, so an error can be shown one step after the one that caused it: see [Game Errors](pytest.md#game-errors).
- The game holds back some `debug.log` lines while it is paused, so the last reply of a run can be missing. The page then says `No reply found in debug.log.` See [Held-back lines](api.md#gameresponse).
- CK3 can stop writing its normal lines to `debug.log`, often for the rest of the session. A line above the list of tests then says from which step, for example `debug.log was silent from step 4 of tests/test_my_mod.py::test_harvest (advance 360) to the end.` No reply and no log line can be shown for these steps, and that says nothing about your mod: the commands were still sent, and the game errors are still complete. See [Silent `debug.log`](api.md#gameresponse).

## Choose When to Record the Screen

`--ck3-trace` records the screen at the start of each test and after each step:

| Mode | What is kept |
|---|---|
| `off` (default) | No capture for each step. The screen is still captured when a test fails. |
| `on-failure` | The captures of failed tests. The others are deleted when the test ends. |
| `on` | The captures of every test. |

`on-failure` saves disk space, not time: nobody knows in advance which test will fail, so the screen is captured during every test. Expect about 0.6 s and 100 KB per step in 1920×1080 (`[T]` CK3 1.21.1.1, see [Measured Game Facts](measured-facts.md)), which is why the default is `off`. See [Capture Every Step](pytest.md#capture-every-step---ck3-trace) for the details.

There is one capture per step, not two. The game stays paused between two commands, so the screen after a step is also the screen before the next one. A second capture is taken only when the screen may have changed in between: after a short advance, whose last days can still be passing, and after a keyboard shortcut or a mouse click.

### Without the Screen Extra

Captures need the screen extra:

```bash
pip install "puppetking[screen]"
```

Without it, the report is still written, with everything but the images, and says why they are missing.

### Remarks of ck3-tiger

When ck3-tiger [checked the mod files before the launch](mods.md#checking-before-each-launch), its remarks are in `report.md`, in the section **Mod files checked by ck3-tiger**. The page does not show them yet.

## What Takes Disk Space

Saves take far more room than anything else: 167 MB each for a new game in 1066. That includes the save written when a test fails (`--ck3-no-failure-save` turns it off). The **Disk space** section shows the share of the saves made by your tests, of the failure saves, and of the captures. Files left by earlier runs in the same folder are not counted.

## Compare Two Runs

After an update of the game or of your mod, you want to know which tests changed. Each run also writes `results.json` in the output folder: the versions of the game and of Puppet King, the date, the save, the mods, and the result of each test. Run the same tests before and after, then compare:

```bash
python -m puppetking compare-runs puppetking-results/results-20261220-210412.json puppetking-results
```

The older run comes first. Give two results files, or two output folders. The command only reads the files: it never launches the game.

The output looks like this (invented data):

```text
Old run: 2026-12-20 21:04, CK3 1.21.1.1, Puppet King 0.3.0
  save: MyMod_Test_1066_09_15
  mods: mod/my_mod.mod
New run: 2026-12-23 18:30, CK3 1.21.2, Puppet King 0.3.0
  save: MyMod_Test_1066_09_15
  mods: mod/my_mod.mod

Newly failing (1)
  tests/test_my_mod.py::test_event_fires: passed -> failed
    now:    AssertionError: expected text not found after 10 s: 'My event'

New: in the new run only (1)
  tests/test_my_mod.py::test_new_decision: passed

Totals: 1 newly failing, 0 failing with another error, 0 newly flaky, 0 newly passing, 0 missing, 1 new, 12 unchanged
```

A notice says when the two runs did not use the same save or the same mods: a change can then come from them, not from the update.

- **The run before is kept.** A new run renames the `results.json` it finds after the date of the run that wrote it, and prints the new name. To choose the file yourself, pass `--ck3-results before-update.json`.
- **Failing** means failed or in error. A test that failed both times is listed only when the first line of its error changed. A number in that line, such as a date or an amount, is enough to make it different.
- **Missing** tests were in the old run and are not in the new one: renamed, deleted, or left out with `-k` or `-m`. Use the same selection both times.
- **A stopped run** (Ctrl+C, `-x`, `--ck3-keep-open`, or an error while pytest collected the tests) is marked. The tests it did not reach are listed as not run, not as missing.
- **Tests that are now skipped or expected to fail** are listed apart: nothing checks them any more.

| Exit code | Meaning |
|---|---|
| `0` | No test is newly failing or missing. A new test that fails, a flaky test, or a test now skipped does not change this. |
| `1` | A test is newly failing, or missing. |
| `2` | A file cannot be read. |

Scenarios started with `python -m puppetking run` write no `results.json`. [Run them with pytest](scenarios.md#running-scenarios-with-pytest) to compare them.

## Before You Share a Report

- **Send the images too.** `report.html` reads its images from the `report-files` folder next to it, and links to the `captures` folder for the images left by text waits. Without these folders the page still opens, without the images.
- **Captures are images of the game.** They show whatever was on screen, including the names of the characters in your save.
- **Read the texts first.** Your home folder is replaced by `~` and other full paths are shortened, but an error message, a command, or a test name can hold any other text.
- **`results.json`** holds no folder of your computer, but it has the names of your save, mods, and tests, and the first line of each error.
- **To send text only**, use **Copy summary**: it has no image.

## See Also

- [Testing a Mod with pytest](pytest.md)
- [API Reference: pytest plugin](api.md#pytest-plugin)
- [Documentation Index](README.md)
