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

### v0.4 (released 26 December 2026)

Results you can trust, patch after patch. See the [changelog](CHANGELOG.md) for the full list and the known issues.

- **[Your files come back after a sudden stop](docs/safety.md#when-python-is-killed)**: when a script is killed or its terminal is closed, saves, settings, and the mod list are restored once the game is closed. One command restores what an older run left behind.
- **[Right answers when `debug.log` goes silent](docs/live-questions.md)**: questions to the running game still get an answer, and what cannot work without the log says so.
- **[Patch-day safety net](docs/game-updates.md)**: one command checks in the real game that Puppet King still works, and another compares two runs of the same tests.
- **[Repeat and compare experiments](docs/experiments.md)**: run two cases several times from the same save, and see the difference and how sure it is.
- **Faster commands**: about 5 s less for each console command, measured on one laptop.
- **Your folder and your keyboard, everywhere**: one option for the CK3 user folder, one for the console key.
- **Fewer runs lost for a small reason**: a second try when the load menu is too dark, and experiments that wait while you use the mouse.

## Next: v0.5

v0.5 is about **a useful result on your own mod, from the first day**.

- **A first test of your own mod in minutes**: one command lists the saves that work, another writes a first test for your mod, and one guide leads from the installation to the first result, without writing code. The aim is about ten minutes; the real time will be measured with someone who never used Puppet King. When something fails, one command prepares a file to attach to a bug report.
- **Every event of a mod, tried** `[?]` *(study first)*: one command would fire each event of a mod, list those that write an error, and show an image of each window.
- **A change checked without starting the game again** `[?]` *(study first)*: save a file of your mod, and the test would run again in the game that is already open.
- **Reload a save in other game languages**: reloading needs the game in English today. The aim is to read the words of the menus from the installed game `[?]`. First comes a check that they can be found there and read on the screen in other languages; only the languages where a reload was measured will be supported.

The second and third topics start as **studies**, with rules written before measuring. Is firing many events in a row reliable, and does it show errors that loading the mod does not? Does the running game really use the changed files, and is it at least twice as fast as a new launch? A feature follows only if the measurements allow it. The results go to [`docs/measured-facts.md`](docs/measured-facts.md), even when they are negative.

## Left from v0.4

These measurements were planned for v0.4 and are not finished. Their results go to [`docs/measured-facts.md`](docs/measured-facts.md); a feature follows only if they allow it.

- **The recorder in the real game**, with commands typed by hand, and the MCP server when the game itself crashes.
- **What makes `debug.log` go silent**.
- **Faster test runs**: on one laptop, the launch and the reloads took about two thirds of a run of 20 short tests. The speed of the commands on a second computer is still to be measured.
- **A full session without a game window** `[?]`: `check_load()` already starts the game with `-nographics` to check that mods load. The study asks whether a whole session can run that way. First answer, in CK3 1.21.2: with a played character, no, because time stops after a while, probably on an event that waits for an answer. With nobody playing (observe mode), 7 launches out of 7, from two saves, ran 20 years in game without a stop. This is a measurement, not a feature of Puppet King: whether to build one, for observe mode only, is not decided yet. Large saves, other mods, and other computers were not tried. Console commands and screen captures are not available in this mode, so it would suit long tests of a mod that writes its own results. Details in the [measured facts](docs/measured-facts.md#launch-console-time-and-saves-t).
- **Multiplayer detection** `[?]`: Puppet King launches the game itself and refuses to start when CK3 is already running, so it cannot take over a multiplayer game in progress. The study will look for a reliable multiplayer signal in saves and logs. If none exists, the docs will say so and explain why Puppet King cannot drive a multiplayer game by design.

## Later

- **Unattended batches**: chain dozens of runs overnight, with automatic restart after a game crash and a morning report.
- **Demo GIF recorded by Puppet King itself**: assemble a sequence of background captures into the README animation. *(good first issue)*
- **Community examples gallery**: ready-to-use scripts and scenarios contributed by users. *(good first issue)*
- **Ready-to-use GitHub Action**: run a mod's Puppet King tests automatically on each push, on a self-hosted Windows runner where the game is installed (the game is not installed on GitHub's hosted runners).
- **Documentation site**.
- **Other Paradox games**: make the core game-independent so it can later be adapted to other Paradox titles. This is a large project and needs maintainers who play those games.

## Not planned

- **Botting or playing for you**: Puppet King is a testing and research tool for mod and content creators, not a way to automate a campaign.
- **Multiplayer and Ironman**: console commands are disabled in Ironman, and automation has no place in multiplayer games. Ironman saves are refused before launch; until the study above says otherwise, staying out of multiplayer is up to you.
- **Bundling game files**: Puppet King never ships or redistributes anything from Paradox Interactive.
