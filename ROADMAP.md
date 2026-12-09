# Roadmap

Puppet King aims to be for Crusader Kings III what Playwright is for the web: a simple way to write end-to-end tests for mods and tools, a lab to measure poorly documented game mechanics, and a safe entry point for AI agents.

This roadmap is a direction, not a promise. Priorities shift with your feedback: open a [Discussion](https://github.com/aThorigny/puppetking/discussions) to suggest an idea or vote for one.

Items marked **good first issue** are a good place to start contributing.

## Now: v0.1 (alpha)

The core works: launch a save, run console commands in the background, advance time, collect saves, and restore every player file afterwards.

- **Real-world feedback**: QWERTY and other keyboard layouts, loaded mods, different Windows setups.
- **Close the open questions**: measure in game the items still marked `[?]` in [`docs/measured-facts.md`](docs/measured-facts.md).
- **Demo GIF recorded by Puppet King itself**: assemble a sequence of background captures into the README animation. *(good first issue)*

## Next: v0.2 and v0.3

### Test like Playwright

- **Markdown report**: at the end of a scenario, a readable report of what passed, what failed, and the related captures.
- **Keep the save at the point of failure**: when a check fails, save the game into the output folder so you can reopen it at the exact moment of the problem.
- **pytest integration**: a `game` fixture that launches one session for a whole test run, with a clear report of what passed and what broke.
- **Save reading and assertions**: read values from produced saves (`assert save.character(...).gold > 100`) and diff two saves to see exactly what changed.
- **Traces and video**: record every command with a capture before and after, then replay a failed test step by step, like Playwright's trace viewer.
- **No-code scenarios**: describe a test in a small text file (starting save, commands, dates, expected checks) and let Puppet King run it, for modders who do not write Python.

### Built for modders

- **Mod and compatibility checks**: load one or several mods reliably (live loading via `dlc_load.json` is still `[?]`), check the game starts cleanly, and flag new errors in the game's error log.
- **Patch-day safety net**: after each CK3 update, re-run the whole test suite and get a report of what broke, with the game version recorded for every run (where the game exposes it).
- **Script recorder**: type commands in the in-game console and get the matching Python script. Commands come from `console_history.txt`. A command identical to the previous one is not written there again, so the recorder falls back to `debug.log`, which is recreated at each launch and whose handling of repeated commands is still `[?]` (see [`docs/measured-facts.md`](docs/measured-facts.md)). Mouse clicks and time passed while unpaused are not recorded.
- **Publish on PyPI**: `pip install puppetking`.

### Measure the game

- **Track values over time**: follow one or more values day after day and export them as CSV or a chart (for example stress, dread, county control, or development), as long as the value can be read from a save or from the screen.

### Safety

- **Multiplayer detection** `[?]`: detect a multiplayer session and refuse to drive it. Not proven possible yet. Leads to check in game: a flag in the save's metadata or header, network session or lobby lines in `debug.log` or `game.log`, or the network connections of the game process. Until then, staying out of multiplayer is up to you.

### Disk footprint and performance

Automated runs produce many saves and captures and can fill a disk quickly.

- **Automatic cleanup** of old outputs, with a retention policy.
- **Compression** of captures and collected saves.
- **Disk budget**: a size limit set by the user, checked before and during a run.
- **Footprint report**: how much space each run used, in `game.report`.
- **Headless mode** `[?]`: run without the game window, if CK3 accepts it. Not verified in game yet; it would save disk space and help long series of tests.
- **Speed**: find and remove slow steps between commands, saves, and restores.

## Later

- **MCP server**: let an AI agent (Claude or any MCP client) launch a session, run commands, advance time, and read the screen and the saves, with the same safety rules as a script.
- **Unattended batches**: chain dozens of runs overnight, with automatic restart after a game crash and a morning report.
- **Community examples gallery**: ready-to-use scripts and scenarios contributed by users. *(good first issue)*
- **Ready-to-use GitHub Action**: run a mod's Puppet King tests automatically on each push, on a self-hosted Windows runner where the game is installed (the game is not installed on GitHub's hosted runners).
- **Documentation site**.
- **Other Paradox games**: make the core game-independent so it can later be adapted to other Paradox titles. This is a large project and needs maintainers who play those games.

## Not planned

- **Botting or playing for you**: Puppet King is a testing and research tool for mod and content creators, not a way to automate a campaign.
- **Multiplayer and Ironman**: console commands are disabled in Ironman, and automation has no place in multiplayer games. Ironman saves are refused before launch; Puppet King cannot detect a multiplayer session, so that rule is up to you.
- **Bundling game files**: Puppet King never ships or redistributes anything from Paradox Interactive.
