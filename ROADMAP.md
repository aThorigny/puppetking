# Roadmap

Puppet King aims to be for Crusader Kings III what Playwright is for the web: a simple way to write end-to-end tests for mods and tools, a lab to measure poorly documented game mechanics, and a safe entry point for AI agents.

This roadmap is a direction, not a promise. Priorities shift with your feedback: open a [Discussion](https://github.com/aThorigny/puppetking/discussions) to suggest an idea or vote for one.

Items marked **good first issue** are a good place to start contributing.

## Done

### v0.1 (alpha)

The core: launch a save, run console commands in the background, advance time, collect saves, and restore every player file afterwards.

### v0.2 (released 16 December 2026)

Test mods like you test a web app. See the [changelog](CHANGELOG.md) for the full list.

- **pytest plugin**: a session-scoped `game` fixture and `--run-game`, `--ck3-save`, `--ck3-mods` options.
- **Markdown report**: `report.md` lists each test, its steps, commands, captures, and the new game errors.
- **Save at the point of failure**: a failing game test saves the game and links the save in the report.
- **Mods and the error log**: check that each mod is loaded, read `error.log`, fail a test on new errors, and `check_load()` to check that the game and your mods load without a window.
- **Reload the starting save** from the pause menu without restarting the game (`Game.reload()`).
- **Published on PyPI** (`pip install puppetking`), with signed release files.
- **First full run of the package in the game** (CK3 1.21.1.1).

## Now: v0.3

v0.3 is about **reliable test series, and understanding a failed run**. Epics come in this order:

### 1. Track the time of test series

Know how long a series will take before you start it, and follow it while it runs, without watching the screen.

- **Step timings**: every launch, load, command, advance, save, and close is recorded with its duration in a local JSON Lines journal (one per computer, no personal paths), with a CSV export.
- **Estimate before launch**: the median of the last runs of each scenario, and a clear message when there are not enough measurements.
- **Progress while running**: a `status.json` file and a short progress line, readable from another terminal with `python -m puppetking status <folder>`.
- **Stall warning**: a warning when a step runs far longer than usual.
- **Notifications**: a Python callback for each event, and an optional Discord webhook read from an environment variable. Milestones (for example 25, 50, 75 %) are off by default.
- **In the pytest plugin**: a series name, the estimate at the start, and step timings in the report.

No server, no network port, no new dependency.

### 2. Read saves and assert on their content

- Open a non-Ironman save and read its header (date, game version if present).
- Read any value by its path, with a convenient view for common character fields (`assert save.character(123).gold > 100`).
- Soft checks: list every wrong value at once instead of stopping at the first one.
- Diff two saves to see exactly what changed.
- Tests use only small hand-written saves: no game file in the repository.

### 3. Reliable tests

- **Test isolation**: today every test in a series shares the same game, so one test can change what the next one sees. Tests marked `fresh_save`, or every test with `--ck3-isolation=reload`, reload the starting save first with `Game.reload()`. The default stays as today.
- **Wait in game days**: `Game.wait_until(condition, max_days=30)` advances one day at a time until the condition is true, and a shortcut waits for a text on screen within a number of game days. When the limit is reached, the error says what was last seen.

### 4. HTML report and trace viewer

One page, like Playwright's HTML report: it lists the tests of a series and opens the trace of a failed test.

- **`report.html`** in the output folder, built from the same data as `report.md`: series header (date, game version, save, duration, disk space), tests with their status, a filter for failures, and search. It opens offline by double-click, with no server and no network port.
- **Traces**: every step (command, date, duration, result, console reply, `debug.log` excerpt) with one screen capture per step, in modes `off`, `on`, and `on-failure`. The page shows it as before and after: the game is paused between two commands, so the screen after a step is also the screen before the next one. A second capture is taken after a short advance, a keyboard shortcut, or a mouse click, when the screen may have changed in between. Replay a failed run step by step, with a slideshow mode and a before/after blink mode.
- **Screenshot on failure**, even with traces turned off.
- **JUnit XML for CI**: documented, with the game version recorded.
- **Disk space** used by each run, in the report.

### 5. Run a full session without a game window `[?]`

`check_load()` already starts the game with `-nographics` to check that mods load. The next step is to load a save and run a whole session that way, which would suit long series of tests. Early measurements in CK3 1.21.1.1 are mixed: the save loads, but time runs unpaused and one run froze for an unknown reason. These results still need to be confirmed and added to [`docs/measured-facts.md`](docs/measured-facts.md). Console commands and screen captures are not available in this mode.

### 6. Multiplayer detection spike `[?]`

Puppet King launches the game itself and refuses to start when CK3 is already running, so it cannot take over a multiplayer game in progress. A short in-game spike will look for a reliable multiplayer signal in saves and logs. If one exists, the guardian will stop the run; if not, the docs will explain why Puppet King cannot drive a multiplayer game by design.

## Next: v0.4

v0.4 is about **testing without writing code**.

First versions of the [no-code scenarios](docs/scenarios.md), [script recorder](docs/recording.md), [retries](docs/pytest.md#try-a-failed-test-again---ck3-retries), [save snapshots and tracked values](docs/values.md), [game left open on failure](docs/pytest.md#look-around-after-a-failure---ck3-keep-open), [disk cleanup](docs/disk-space.md) and [MCP server](docs/mcp.md) are already in the repository. They still have to be tried in the real game before the release.

- **No-code scenarios**: describe a test in a small TOML file (starting save, mods, commands, dates, expected checks) and run it with `python -m puppetking run <file>` or through pytest. Invalid files are refused before the game starts, with the line and a suggested fix. A scenario can only run console commands and Puppet King actions, never Python code or system commands. A JSON schema helps editors autocomplete.
- **MCP server**: let an AI agent (through any MCP client) launch a session, run commands, advance time, and read the screen and the saves, with the same safety rules as a script. The first version is in [`docs/mcp.md`](docs/mcp.md); it still has to be tried in the real game.
- **Script recorder**: type commands in the in-game console and get a matching scenario file (or Python script). Mouse clicks and time passed while unpaused are not recorded.
- **Automatic retries**: rerun a failed test from a fresh save and mark it flaky if it passes the second time.
- **Save snapshots**: compare the values a test produced with a reference text file, updated on request.
- **Keep the game open on failure**, to look around before the guardian restores your files.
- **Disk footprint**, guided by the v0.3 figures: automatic cleanup with a retention policy, a disk budget, compression of collected saves. Cleanup never touches anything outside the output folder.
- **Ask the running game** `[?]`: check a condition or read a number while the game runs, without writing a save (`game.is_true("gold >= 100")`), and find out which condition of an event is false (`game.explain(...)`). An unclear answer from the game is an error, never a silent "false". Still to be confirmed in the game.
- **Speed**: profile a full run and remove slow steps between commands, saves, and restores.
- **Patch-day safety net**: after each CK3 update, re-run the whole test suite and get a report of what broke, with the game version recorded for every run.
- **New errors only, and the mods behind a crash**: `python -m puppetking errors` loads mods without a window, groups the errors by mod and file, and hides those already in a saved baseline. `python -m puppetking find-mod` relaunches the game with fewer and fewer mods to find the smallest group that makes it crash while loading, or write a given error. Both use a separate user folder: your mod list is never changed. The result says which mods reproduce the problem, not whose fault it is.
- **Track values over time**: follow values day after day (for example stress, dread, county control, or development) and export them as CSV or a chart, using save reading.

## Later

- **Unattended batches**: chain dozens of runs overnight, with automatic restart after a game crash and a morning report.
- **Demo GIF recorded by Puppet King itself**: assemble a sequence of background captures into the README animation. *(good first issue)*
- **Community examples gallery**: ready-to-use scripts and scenarios contributed by users. *(good first issue)*
- **Ready-to-use GitHub Action**: run a mod's Puppet King tests automatically on each push, on a self-hosted Windows runner where the game is installed (the game is not installed on GitHub's hosted runners).
- **Documentation site**.
- **Other Paradox games**: make the core game-independent so it can later be adapted to other Paradox titles. This is a large project and needs maintainers who play those games.

## Not planned

- **Botting or playing for you**: Puppet King is a testing and research tool for mod and content creators, not a way to automate a campaign.
- **Multiplayer and Ironman**: console commands are disabled in Ironman, and automation has no place in multiplayer games. Ironman saves are refused before launch; until the v0.3 spike says otherwise, staying out of multiplayer is up to you.
- **Bundling game files**: Puppet King never ships or redistributes anything from Paradox Interactive.
