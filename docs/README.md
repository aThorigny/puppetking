# Documentation

Index of Puppet King documentation. See also the [main README](../README.md) ([version française](../README.fr.md)).

## Start Here

- [Getting Started](getting-started.md) — a first test of your own mod, from a computer without Python to the result (`doctor`, `saves`, `init`, `run`), and what to do when it does not work.
- [Checking Your Setup](setup-checks.md) — every line of `python -m puppetking doctor`, and checking that everything works in the game with `python -m puppetking selfcheck`.
- [Save Safety and Crash Recovery](safety.md) — pre-launch checks, what `Guardian` backs up and restores, and recovery after an interrupted run.
- [Frequently Asked Questions](faq.md) — Ironman, multiplayer, Steam achievements, Steam Cloud, macOS/Linux, mods, game updates, crash recovery, and preparing a bug report with `python -m puppetking support-file`.
- [Examples](../examples/README.md) — runnable scripts for advancing time, running `run/` effect files, reading tooltips with OCR, inspecting saves offline, a scenario without code, and an example pytest suite.

## Write Tests

- [Testing a Mod Without Writing Code](scenarios.md) — get a first test for your mod with `python -m puppetking init`, describe a test in a small `.ck3test.toml` file, check it, and run it with `python -m puppetking run` or pytest.
- [Writing a Script in Python](scripts.md) — optional extras, a first script step by step, where produced files are written, and testing an effect file.
- [Testing a Mod with pytest](pytest.md) — install, `--run-game` and the other options, the game shared by all tests of a run, and what the guardian protects.
- [Testing a Mod: ck3-tiger, then Puppet King](mods.md) — recommended flow from ck3-tiger static checks to launching your mod with Puppet King, verifying it loaded, reading `error.log`, showing only new errors, finding which mods cause a crash, listing the events of a mod, and looking at the window of every event.
- [Recording a Test](recording.md) *(experimental)* — type commands in the game console and get the matching scenario file or Python script with `python -m puppetking record`.

## Understand a Result

- [Reading the HTML Report](report.md) — finding a failed test in `report.html`, replaying it step by step, choosing a `--ck3-trace` mode, what to know before you share a report, and comparing two runs with `python -m puppetking compare-runs`.
- [When Crusader Kings III Updates](game-updates.md) — what to keep before an update, the checks to run after it and in which order, old saves, and how a new version is added to the measured ones.
- [Reading and Checking Saves](saves.md) — which saves can start a test, listing yours with `python -m puppetking saves`, opening non-Ironman saves offline, reading metadata, raw paths, and characters, running soft checks, comparing two saves with `Save.diff`, and format limits.
- [Checking and Following Values](values.md) — comparing the values of a test with a reference text file (`ck3_snapshot`), and following values over time as CSV or a chart (`track_values`), with what it costs.
- [Asking the Running Game](live-questions.md) — reading conditions and numbers from the running game without a save (`is_true`, `value`, `values`), and finding which condition of an event is false (`explain`).

## Run Long Series

- [Timing a Series, Progress and Notifications](timing.md) — the timing journal and CSV export, duration estimates, `status.json` and `python -m puppetking status`, the stall warning, events, milestones, and the optional Discord webhook.
- [Measuring a Mechanic: Repeat and Compare](experiments.md) — repeated runs from the same save, how to read the result and its limits, comparing with and without a mod, and game speed.
- [Sharing the Game Between Programs](queue.md) — several scripts, terminals, or AI agents on one computer: the order, `python -m puppetking queue`, reserving the game for yourself, and what happens when a program stops suddenly.
- [Disk Space and Old Runs](disk-space.md) — showing and deleting the files of old runs, size limit, compressed saves, and what a cleanup never touches.

## AI Agents

- [Driving the Game from an AI Agent](mcp.md) *(experimental)* — the optional MCP server: client setup, the limits you set, the tools, and what an agent cannot do.

## Reference

- [API Reference](api.md) — public classes, methods, helper functions, and exceptions (`Game`, `Save`, `Character`, `SaveDiff`, `SoftCheck`, `Track`, `CleanupPolicy`, `Series`, `Screen`, `Mouse`, `Loan`, `Guardian`, `Report`, `PilotError`, `MouseRefused`), pytest options, and commands.
- [Keyboard Handling](keyboard.md) — Unicode console input, named shortcuts from `shortcuts.shortcuts`, and `console_scancode` overrides.
- [Measured Game Facts](measured-facts.md) — verified game-file facts (`[V]`), in-game measurements (`[T]` on CK3 1.21.1.1 or 1.21.2), and open measurements (`[?]`).

## Project Policies and Metadata

- [Security Policy](../SECURITY.md) — details on Windows hooks (`WH_MOUSE_LL`, `WH_KEYBOARD_LL`), `PostMessageW`, and reporting vulnerabilities.
- [Contributing](../CONTRIBUTING.md) — local dev setup, offline tests, Conventional Commits, and the game facts rule.
- [Code of Conduct](../CODE_OF_CONDUCT.md) — community guidelines.
- [Changelog](../CHANGELOG.md) — release history.
- [Visual Credits](assets/CREDITS.md) — source and license for the project logo.
