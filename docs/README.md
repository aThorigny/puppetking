# Documentation

Index of Puppet King documentation. See also the [main README](../README.md) ([version française](../README.fr.md)).

## Guides and Reference

- [Getting Started](getting-started.md) — installation, `python -m puppetking doctor`, first scripted run step by step, and where produced files are written.
- [Testing a Mod Without Writing Code](scenarios.md) — describe a test in a small `.ck3test.toml` file, check it, and run it with `python -m puppetking run` or pytest.
- [Recording a Test](recording.md) — type commands in the game console and get the matching scenario file or Python script with `python -m puppetking record`.
- [Testing a Mod with pytest](pytest.md) — install, `--run-game` and the other options, the game shared by all tests of a run, and what the guardian protects.
- [Reading the HTML Report](report.md) — finding a failed test in `report.html`, replaying it step by step, choosing a `--ck3-trace` mode, and what to know before you share a report.
- [Testing a Mod: ck3-tiger, then Puppet King](mods.md) — recommended flow from ck3-tiger static checks to launching your mod with Puppet King, verifying it loaded, reading `error.log`, showing only new errors, and finding which mods cause a crash.
- [Reading and Checking Saves](saves.md) — opening non-Ironman saves offline, reading metadata, raw paths, and characters, running soft checks, comparing two saves with `Save.diff`, and format limits.
- [Checking and Following Values](values.md) — comparing the values of a test with a reference text file (`ck3_snapshot`), and following values over time as CSV or a chart (`track_values`), with what it costs.
- [Asking the Running Game](live-questions.md) — reading conditions and numbers from the running game without a save (`is_true`, `value`, `values`), and finding which condition of an event is false (`explain`).
- [Timing a Series, Progress and Notifications](timing.md) — the timing journal and CSV export, duration estimates, `status.json` and `python -m puppetking status`, the stall warning, events, milestones, and the optional Discord webhook.
- [Driving the Game from an AI Agent](mcp.md) — the optional MCP server: client setup, the limits you set, the tools, and what an agent cannot do.
- [API Reference](api.md) — public classes, methods, helper functions, and exceptions (`Game`, `Save`, `Character`, `SaveDiff`, `SoftCheck`, `Track`, `CleanupPolicy`, `Series`, `Screen`, `Mouse`, `Loan`, `Guardian`, `Report`, `PilotError`), pytest options, and commands.
- [Save Safety and Crash Recovery](safety.md) — pre-launch checks, what `Guardian` backs up and restores, and recovery after an interrupted run.
- [Disk Space and Old Runs](disk-space.md) — showing and deleting the files of old runs, size limit, compressed saves, and what a cleanup never touches.
- [Keyboard Handling](keyboard.md) — Unicode console input, named shortcuts from `shortcuts.shortcuts`, and `console_scancode` overrides.
- [Measured Game Facts](measured-facts.md) — verified game-file facts (`[V]`), in-game measurements (`[T]` on CK3 1.21.1.1), and open measurements (`[?]`).
- [Frequently Asked Questions](faq.md) — Ironman, multiplayer, Steam achievements, Steam Cloud, macOS/Linux, mods, game updates, and crash recovery.
- [Examples](../examples/README.md) — runnable scripts for advancing time, running `run/` effect files, reading tooltips with OCR, inspecting saves offline, and an example pytest suite.

## Project Policies and Metadata

- [Security Policy](../SECURITY.md) — details on Windows hooks (`WH_MOUSE_LL`, `WH_KEYBOARD_LL`), `PostMessageW`, and reporting vulnerabilities.
- [Contributing](../CONTRIBUTING.md) — local dev setup, offline tests, Conventional Commits, and the game facts rule.
- [Code of Conduct](../CODE_OF_CONDUCT.md) — community guidelines.
- [Changelog](../CHANGELOG.md) — release history.
- [Visual Credits](assets/CREDITS.md) — source and license for the project logo.
