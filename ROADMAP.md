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

### v0.3 (released 23 December 2026)

Reliable test series, and tests without writing code. See the [changelog](CHANGELOG.md) for the full list and the known issues.

- **[Tests without code](docs/scenarios.md)**: a small TOML file, run from the command line or through pytest.
- **[HTML report](docs/report.md)**: one offline page, with a step-by-step replay of a failed test.
- **[Reliable tests](docs/pytest.md#one-game-for-the-whole-run)**: reload the starting save before a test, wait in game days, retry a failed test, keep the game open after a failure.
- **[Saves](docs/saves.md) and [values](docs/values.md)**: read a save, check its content, compare two saves, compare values with a reference file, or follow them over time.
- **[Questions to the running game](docs/live-questions.md)**, such as why an event does not fire.
- **[New errors only, and the mods behind a crash](docs/mods.md)**, without touching your mod list.
- **[Timings](docs/timing.md)**: estimate a series before it starts, follow it, and be told when it ends.
- **[Disk space](docs/disk-space.md)**: clean or compress the files of old runs.
- **First versions, experimental**: the [recorder](docs/recording.md) and the [MCP server](docs/mcp.md) for AI agents.

## Next: v0.4

v0.4 is about **results you can trust, patch after patch**.

- **Finish trying the experimental parts in the real game**: the recorder with commands typed by hand, and the MCP server when the game crashes, or when its client or the server stops suddenly.
- **Repeat and compare experiments**: run two cases (with and without an event, an effect, or a mod) several times from the same save, and get a table with the difference and how sure it is.
- **Patch-day safety net**: after each CK3 update, re-run the whole test suite and get a report of what broke, with the game version recorded for every run.
- **Speed**: profile a full run and remove slow steps between commands, saves, and restores.
- **Run a full session without a game window** `[?]`: `check_load()` already starts the game with `-nographics` to check that mods load. The next step is to load a save and run a whole session that way, which would suit long series of tests. Early measurements in CK3 1.21.1.1 are mixed: the save loads, but time runs unpaused and one run froze for an unknown reason. These results still need to be confirmed and added to [`docs/measured-facts.md`](docs/measured-facts.md). Console commands and screen captures are not available in this mode.
- **Multiplayer detection** `[?]`: Puppet King launches the game itself and refuses to start when CK3 is already running, so it cannot take over a multiplayer game in progress. A short in-game study will look for a reliable multiplayer signal in saves and logs. If one exists, the guardian will stop the run; if not, the docs will explain why Puppet King cannot drive a multiplayer game by design.

## Later

- **Unattended batches**: chain dozens of runs overnight, with automatic restart after a game crash and a morning report.
- **Demo GIF recorded by Puppet King itself**: assemble a sequence of background captures into the README animation. *(good first issue)*
- **Community examples gallery**: ready-to-use scripts and scenarios contributed by users. *(good first issue)*
- **Ready-to-use GitHub Action**: run a mod's Puppet King tests automatically on each push, on a self-hosted Windows runner where the game is installed (the game is not installed on GitHub's hosted runners).
- **Documentation site**.
- **Other Paradox games**: make the core game-independent so it can later be adapted to other Paradox titles. This is a large project and needs maintainers who play those games.

## Not planned

- **Botting or playing for you**: Puppet King is a testing and research tool for mod and content creators, not a way to automate a campaign.
- **Multiplayer and Ironman**: console commands are disabled in Ironman, and automation has no place in multiplayer games. Ironman saves are refused before launch; until the study planned for v0.4 says otherwise, staying out of multiplayer is up to you.
- **Bundling game files**: Puppet King never ships or redistributes anything from Paradox Interactive.
