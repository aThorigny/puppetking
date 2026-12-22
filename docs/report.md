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

## Choose When to Record the Screen

`--ck3-trace` records the screen at the start of each test and after each step:

| Mode | What is kept |
|---|---|
| `off` (default) | No capture for each step. The screen is still captured when a test fails. |
| `on-failure` | The captures of failed tests. The others are deleted when the test ends. |
| `on` | The captures of every test. |

`on-failure` saves disk space, not time: nobody knows in advance which test will fail, so the screen is captured during every test. The time and size of one capture have not been measured in the game yet (`[?]`, see [Measured Game Facts](measured-facts.md)), which is why the default is `off`. See [Capture Every Step](pytest.md#capture-every-step---ck3-trace) for the details.

There is one capture per step, not two. The game stays paused between two commands, so the screen after a step is also the screen before the next one. A second capture is taken only when the screen may have changed in between: after a short advance, whose last days can still be passing, and after a keyboard shortcut or a mouse click.

### Without the Screen Extra

Captures need the screen extra:

```bash
pip install "puppetking[screen]"
```

Without it, the report is still written, with everything but the images, and says why they are missing.

## What Takes Disk Space

Saves take far more room than anything else: 167 MB each for a new game in 1066. That includes the save written when a test fails (`--ck3-no-failure-save` turns it off). The **Disk space** section shows the share of the saves made by your tests, of the failure saves, and of the captures. Files left by earlier runs in the same folder are not counted.

## Before You Share a Report

- **Send the images too.** `report.html` reads its images from the `report-files` folder next to it, and links to the `captures` folder for the images left by text waits. Without these folders the page still opens, without the images.
- **Captures are images of the game.** They show whatever was on screen, including the names of the characters in your save.
- **Read the texts first.** Your home folder is replaced by `~` and other full paths are shortened, but an error message, a command, or a test name can hold any other text.
- **To send text only**, use **Copy summary**: it has no image.

## See Also

- [Testing a Mod with pytest](pytest.md)
- [API Reference: pytest plugin](api.md#pytest-plugin)
- [Documentation Index](README.md)
