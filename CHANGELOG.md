# Changelog

All notable changes to Puppet King are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).
While the major version is `0`, the public API may change between minor releases.

## [Unreleased]

## [0.4.0] - 2026-12-26

Results you can trust, patch after patch: your files come back even when a script is killed, questions to the game still get an answer when its log goes silent, each command is about 5 s faster, and new commands compare two cases or check that everything still works after a game update.

### Before you upgrade from 0.3

- **A launch is refused while an earlier run still has files to put back**, even with another output folder. The message gives the command to run: `python -m puppetking restore <output folder>`. `python -m puppetking doctor` lists these runs. Runs made by 0.3.1 or earlier are only noticed in their own output folder.
- **A starting save outside `save games` is refused**, because it could not be put back after a sudden stop. Copy it into `save games` first.
- **The game and Puppet King must use the same CK3 user folder.** A launch is refused with `-userdir=` or `CK3_USER_DIR` alone when they name different folders, with a relative, repeated, or badly written `-userdir=`, and with a folder that does not exist. Use the new `user_dir=`, `--user-dir`, or `--ck3-user-dir` instead: one option for both.
- **A launch that stays on the main menu raises `PilotError`** after about one minute on the menu, or more on a slow computer, instead of `LogTimeout` after 10 minutes. If you answer a message of the game by hand at that point, you now have about one minute.
- **`Game.run("save ...")` is refused after a command that the game did not confirm**, with `PilotError`, because what is left of that command could change the name of the save. Use `Game.save("<name>")`: it first checks that the console line is empty.
- **`Pause` pressed right after the last click of a mouse loan raises `MouseRefused`**, also from `Game.reload`. Before, it was only written in `pilot_log.txt`.
- **`Guardian.resume` raises `ValueError`** when `snapshot.json` is not valid, as in 0.3.1.
- **New files.** Each game test run writes `results.json` next to `report.md`, and keeps the one of the run before. While your files are not back yet, a small record stays in `%LOCALAPPDATA%\puppetking\sessions`.
- **Time estimates are too long at first**: they come from your older, slower runs.

### Added

#### Your files after a sudden stop

- When your script is killed, for example by closing its terminal, your saves, settings, and mod list come back by themselves once the game is closed. The game is left open. See [When Python Is Killed](docs/safety.md#when-python-is-killed).
- `python -m puppetking restore <output folder>` puts back your files after a run that was stopped abruptly. It shows the plan first; add `--apply` to do it.

#### Experiments

- `compare` runs several cases several times from the same save, and shows the difference with an interval. It gives no conclusion when some runs are copies of each other. If you use the mouse, it waits, for up to 30 minutes per run. `compare_launches` compares cases that need different mods. See the [guide](docs/experiments.md).
- `measure_speed` gives the speed of the game in days per second.
- A refused mouse loan raises the new `MouseRefused`, a subclass of `PilotError`.

#### The day of a game update

- `python -m puppetking selfcheck` launches the game once and says, step by step, what works.
- `python -m puppetking compare-runs OLD NEW` shows which tests changed between two pytest runs, for example before and after an update.
- `python -m puppetking doctor`, `pilot_log.txt`, and the head of a pytest run show the version of the game, and say when Puppet King was never measured on it.
- A [guide](docs/game-updates.md): what to keep before an update, and which checks to run after it, in which order.

#### Your folder and your keyboard

- `Game.launch(user_dir=...)`, `--user-dir` for `run`, `record`, and `mcp`, and `--ck3-user-dir` for pytest: choose the CK3 user folder with one option.
- `--console-scancode` for `run` and `record`, and `--ck3-console-scancode` for pytest, for keyboards whose console key is not the one left of `1`.

#### Other

- The reports say from which step the game stopped writing to `debug.log`, so that a missing console reply is not taken for a bug of your mod.
- Python 3.13 and 3.14 are tested and listed as supported.

### Changed

- Console commands are about 5 s faster each, measured on one laptop: Puppet King empties the console line faster.
- Questions to the running game (`is_true`, `value`, `values`, `explain`) are answered through `error.log`, so they still work when the game stops writing to `debug.log`.
- When `debug.log` is silent, everything that needs it (reply checks, speed measures, recordings) says so, and fails in seconds instead of waiting for the whole timeout each time.
- `Game.close()`, `check_load`, and `restore` share one lock per backup. If another process already restored the files, `Game.close()` changes nothing and `game.report.already_restored` is true.
- The temporary files that a stopped run left in the `run` folder are deleted when your files are restored.

### Fixed

#### Your files

- Two protected saves with the same name (the starting save in a subfolder, and an autosave) each get their own content back.
- Saves you make in your own game after an interrupted run stay in `save games`, and a later run never replaces them. Files changed long after the game of a run had ended are kept in the output folder instead of being overwritten.
- One file that cannot be read no longer stops the restoration of the others, and a read-only file no longer keeps the backup from being deleted.
- When Windows cannot say whether CK3 is running, nothing is launched and nothing is restored, and the message says why.
- A launch that fails early always puts the mod list back, and no longer leaves a damaged backup that prevents the next launches.
- A launch is refused when `save games` is a link to a drive that is not connected.
- The check of a `save` command tells apart names such as `strasse` and `straße`.
- Pressing Ctrl+C twice while a save is loading no longer leaves the game open and your files not restored.
- MCP server: when the client is closed or killed, or the server is killed, the game is closed and your files come back at once, not at the next start of the server. The server no longer restores on its own when a save was copied or renamed after the interruption.

#### The game and the results

- When the game stays on its main menu because the save cannot be loaded, for example with Steam closed, the launch fails after about one minute on the menu, or more on a slow computer, and says which DLCs are missing, instead of a plain timeout after 10 minutes. This was tried once in the game with Steam closed; the wait in that case was made shorter since, which was checked without the game.
- `Game.reload()` no longer gives up when the load menu is still too dark for the save name to be read: it looks at a second image, then closes the menus and tries once more. **Load** is still never clicked before the name is read.
- `Game.reload()` reads a save name such as `pk_lab` over more parts of the map seen through the load menu, instead of refusing the save. When a name stays unclear, the error says what to change. This was measured on images of the menu; the new reading has not been needed in the game yet.
- Screen captures no longer fill the memory during a long run: about 3 GB was kept after 1,000 captures. The fix was measured on Windows, but not with the game open.
- A damaged save, scenario file, error baseline, or JSON file of an earlier session gives a clear message in more cases, and does not stop the recovery of the other sessions.

### Known issues

- CK3 crashed once right after a reload, for an unknown reason; the next 9 reloads worked. Puppet King said that the game had exited, and the player files were back.
- How long the game stays on its main menu before it loads a very large save, or with a big mod, was not measured. In 59 launches on one laptop, it was 12 s at most; a launch is stopped after 60 s or more.
- Some parts of the map behind the load menu can still make `Game.reload()` refuse a save whose name has an `l`, and probably an `i` or a `1`. It never clicks **Load** in that case. Prefer a name without these characters, such as `demo`.
- On some computers, `pilot_log.txt` says that Windows may end the process that restores your files together with the terminal, although the files do come back.
- The return of the files after a sudden stop was tried in the real game with Python killed, the console window closed, and Windows Terminal closed, with one or two tries each, and once with the game left from its menu by a program that imitated the player. Not tried: the terminal of an editor, signing out, and a computer that shuts down. In these cases, use `restore`.
- `python -m puppetking record` has not been tried in the real game yet.
- The MCP server is still experimental: its sudden stops were tried once each, with one client, and a crash of the game only with a simulated game. If everything is killed at once, your files may come back only at the next start of the server.
- `compare` waiting for the mouse, and stopping with `Pause`, were tried once in the game with a program that imitated the mouse and the key, not with a person.
- The faster commands were measured on one laptop, not on a second computer. The time saved over a whole run of tests was not measured.
- `compare_launches` was not tried in the real game, and `find-mod` not on a real crash.
- Why CK3 stops writing to `debug.log` is not known. `measure_speed` needs this log and fails when it is silent.
- Multiplayer sessions are not detected: never use Puppet King in one.

## [0.3.1] - 2026-12-23

A small release with fixes only. Everyone who uses 0.3.0 should upgrade.

### Security

- `Guardian.resume` and the MCP server only restore the files that Puppet King looks after, and refuse any other backup. With an earlier version, do not restore a results folder that comes from someone else, and do not put one in the output folder of the MCP server.
- A small zip save that unpacks to an unreasonable size is refused, and long runs of blanks in a save no longer use a lot of memory.

### Fixed

- In a scenario file, `equals` no longer accepts a close number: `equals = 50331701` passed when the save held `50331700`. A test that passed by mistake can now fail.
- `report.md` no longer shows your home folder, and so your Windows user name, in test names and commands. An odd character in an error no longer prevents the report from being written.

## [0.3.0] - 2026-12-23

Tests without writing code, a report you can replay step by step, saves you can read and check, and tools to find which mods reproduce an error. Your own saves are also better protected: upgrading from 0.2.0 is recommended.

### Before you upgrade from 0.2.0

- **`Game.run` refuses more commands.** `autosave`, `pause_and_save_on`, and a `save` that could overwrite one of your saves (no name, a path or quotes, the name of an existing save without a backup, or on the same line as a `;`) raise `PilotError`. Use `Game.advance_to(...)`, then `Game.save("<new name>")`. Text the console cannot take (control and invisible characters, emoji) raises `ValueError`.
- **Files already in the output folder are kept.** A save that no earlier run wrote is renamed to `<name>_kept1.ck3` instead of being overwritten. Saves written by 0.2.0 are not recognised, so each one is kept once: delete the `_kept` files you do not need. Two small files, `puppetking-saves.json` and `puppetking-files.jsonl`, now list there what Puppet King wrote.
- **`Game.advance` and `Game.advance_to` fail sooner.** They raise `PilotError` after 90 s without progress, instead of waiting for the whole `timeout`. The message says what to check: an open event window, or an open console.
- **`Guardian.resume(...).restore()` keeps what you played since the crash**: the current files are moved to `_replaced_by_restore` in the output folder.
- **With `--run-game`, the pytest plugin writes more files**: `report.html`, `status.json`, a screen capture when a test fails (with the screen extra; `--ck3-no-failure-capture` turns it off), and step durations in `%LOCALAPPDATA%\puppetking\timings.jsonl`. The layout of `report.md` changed: check any script that reads it.
- **pytest collects `*.ck3test.toml` files** as tests.

### Added

#### Tests without code

- `python -m puppetking run <file>` runs a test described in a small `*.ck3test.toml` file. The file is checked before the game starts, with the line and a suggested fix for each mistake; `--check` only checks it. pytest runs these files too. See the [guide](docs/scenarios.md).
- A JSON schema (`schemas/ck3test.schema.json`) lets editors complete the keys of these files.
- Experimental: `python -m puppetking record <file> --save <name>` writes a scenario or a Python script from the commands you type in the game console. See the [guide](docs/recording.md).

#### Reports

- `report.html`, one offline page: the tests of a run, failures first, with a filter, a search, and a summary to copy into an issue. A failed test can be replayed step by step, with the screen before and after, console replies, `debug.log` lines, and new game errors, or watched as a slideshow. See the [guide](docs/report.md).
- `--ck3-trace` captures the screen after each step, for all tests (`on`) or failed ones only (`on-failure`). Off by default.
- The screen is captured when a game test fails (screen extra).
- `report.md` shows the steps of each test, the date, the series, the game version, and the disk space used. `TestRecord.steps` gives the steps to scripts.
- With `--junitxml`, the results record the versions of the game and of Puppet King, and the name of the save.

#### Reliable tests

- Tests marked `fresh_save`, or every game test with `--ck3-isolation=reload`, start from the reloaded starting save.
- `Game.wait_until` advances day by day until a condition is true, and `Game.expect_text` until a text is on screen, within a number of game days.
- `--ck3-retries N` tries a failed game test again from the starting save. A test that then passes is reported as flaky and still fails the run, unless `--ck3-allow-flaky` is passed.
- `--ck3-keep-open` leaves the game open after a failed test, to look around before your files are restored.
- Soft checks (`soft_checks`, `Save.check`) report every wrong value at once instead of stopping at the first one.

#### Saves and values

- `Save.open` reads a non-Ironman text save without the game: header, any value by its path (`Save.raw`), and common fields of a character (`Save.character`). `Save.diff` shows what changed between two saves. See the [guide](docs/saves.md).
- `check_snapshot`, and the `ck3_snapshot` fixture with `--ck3-update-snapshots`, compare values with a reference text file. `read_values` reads several values in one call.
- `track_values` follows values every N days and exports them as CSV or as a chart; `track_saves` does it from existing saves. See the [guide](docs/values.md).

#### Questions to the running game

- `Game.is_true`, `Game.value` and `Game.values` check a condition or read numbers in the running game, without writing a save.
- `Game.explain` shows which condition of a trigger is false. See the [guide](docs/live-questions.md), starting with "Why does my event not fire?".

#### Mods

- `python -m puppetking errors` loads mods without a window and shows their errors by mod and file, or only the new ones since a saved baseline.
- `python -m puppetking find-mod` finds the smallest group of mods that makes the game crash while loading, or write a given error. Your mod list is never changed. See the [guide](docs/mods.md).
- `check_load(user_dir=...)` checks a load in a separate CK3 user folder; a load that takes too long raises `LoadTimeout`, a kind of `PilotError`.

#### Long series

- `Series` and the pytest plugin record how long each step takes. `python -m puppetking estimate` gives the expected duration of the next run, and `python -m puppetking timings` exports the durations as CSV.
- `python -m puppetking status <folder>` shows the progress of a running series, and a warning is shown when a step runs far longer than usual.
- `Game.timings` lists how long each action of a session took, and `Game.game_version` gives the version of the installed game.
- Events can call a Python function or send a Discord message; milestones are optional. See the [guide](docs/timing.md).
- `python -m puppetking clean` shows, and with `--apply` deletes or compresses, the files of old runs; `python -m puppetking unpack` writes back a compressed save. Also available as `Game.launch(cleanup=...)` and as pytest options. Off by default; files that Puppet King did not write itself are never touched. See the [guide](docs/disk-space.md).

#### AI agents

- Experimental: `python -m puppetking mcp` lets an AI agent drive a test session through the Model Context Protocol, within limits you set at startup (optional extra `puppetking[mcp]`). See the [guide](docs/mcp.md).

### Changed

- `Game.launch` accepts binary autosaves that are not Ironman, and says clearly why it refuses a save.
- `python -m puppetking --help` groups what to do first and links to the guides.
- `Game.reload()` sends one more console command, which adds about 6 to 13 s to each reload, so that a save that was loaded is recognised even when `debug.log` stops.
- The in-game test suite was run on CK3 1.21.2; most measurements were made on 1.21.1.1.

### Fixed

- `Game.reload()` reads the save name on the load menu when OCR splits it from its label or misreads the label, or takes an italic `l` for a `/`, and keeps the image and the text read when it fails. It is refused when another save has a look-alike name.
- A save already in the output folder is no longer overwritten, and `Game.save` works when the output folder is on another drive.
- A crash of the window capture no longer stops Puppet King with the game open and the player files not restored.
- `Game.run` no longer sends a console command that could overwrite one of your saves.
- `Game.reload()` works when a window, such as the character finder, is still open.
- Restoring after a crash no longer overwrites what you played since.
- `Game.advance()` and `Game.reload()` keep working when CK3 stops writing to `debug.log` during a long advance or a reload; the date is then read from `error.log`.
- `Game.reload()` no longer leaves the load menu open when the mouse is refused for the click on **Load**.
- When one of your files cannot be restored, the others still are, and `game.report.anomalies` names it.

### Security

- Puppet King starts the Windows tools `tasklist` and `taskkill` with their full path.

### Known issues

- `Game.reload()` may fail to read the save name when the load menu stays dark (seen once in 10 reloads on a laptop). It never clicks **Load** in that case: it closes the menus and raises `PilotError`. Calling it again worked. With pytest, every later game test of the same run fails without touching the game.
- `python -m puppetking record` has not been tried in the real game yet.
- The MCP server ran one full session in the real game, and three sudden stops (client disconnected, server killed, everything killed at once) were tried once each: your files came back only at the next start of the server, so start it again before you play. A crash of the game was only tried with a simulated game.
- `find-mod` found an error in the real game, but was not tried on a real crash.
- Sudden stops were tried in the real game once each: `Ctrl+C` with `run`, `find-mod` and `--ck3-keep-open`, and Python killed with the last two. When Python is killed during a script, `puppetking run`, or a pytest run whose game was not left open by `--ck3-keep-open`, your files are not restored on their own: follow [Recovery After a Crash](docs/safety.md#recovery-after-a-crash-or-interrupted-script).
- Multiplayer sessions are not detected: never use Puppet King in one.

## [0.2.0] - 2026-12-16

Adds a pytest plugin with a Markdown report, error and mod checks, and a first end-to-end run of the package in CK3 1.21.1.1. This release changes some return values and arguments: see **Changed** before upgrading.

### Added

- pytest plugin (`pip install "puppetking[pytest]"`): a session-scoped `game` fixture and the `--run-game`, `--ck3-save`, `--ck3-output` and `--ck3-mods` options.
- With `--run-game`, the pytest plugin writes `report.md` in the output folder, listing new game errors per test.
- The pytest plugin saves the game when a game test fails and links the save in `report.md` (`--ck3-no-failure-save` turns it off); `Game.save` accepts `check_date=False`.
- pytest options `--ck3-fail-on-errors` (fail a test that produced new game errors), `--ck3-fail-on-mod-loading-errors` (fail the run on loading errors in the mod's own files) and `--ck3-option` (pass extra command-line options to the game, for example `-userdir=`).
- `Game.step(name)` labels console commands and screenshots with the current step (`HistoryEntry.step`, `Screen.captures`, `Game.current_step_path`).
- `Game.errors()` returns the lines the game wrote to `error.log` since launch.
- `Game.launch(mods=...)` checks that each mod is loaded.
- `advance()` and `advance_to()` accept a `timeout`.
- `Mouse.borrow(park=...)` leaves the pointer at a given point instead of moving it back, and `Mouse.scroll()` scrolls the mouse wheel.
- `check_load()` checks that the game and your mods load, without a window and without a save, and returns the errors written to `error.log`.
- `Game.reload()` reloads the starting save in a running game from the pause menu (English UI), with a check of the selected save before loading. It borrows the mouse; it has been measured in 1920×1080 fullscreen and borderless modes and in a 1280×720 window. `Screen.find()` and `Screen.wait_for_position()` locate text on screen.
- In-game test suite (`tests/test_game_live.py`) for launching, console commands, advancing time, saving, shortcuts, capture and OCR, and run files; the package itself has now been run in CK3 1.21.1.1.
- Guides and examples: testing a mod with ck3-tiger and Puppet King, `docs/pytest.md` with an example suite in `examples/pytest/`, `examples/smoke_test.py`, and a sample `run/` effect file with a step-by-step guide.

### Changed

- `Game.response` returns the bare reply, without the `console_success: ` prefix, and the reply to the latest run of a repeated command. It explains when a command logs no reply.
- `Game.run` confirms a repeated console command by sending a separator first; the `duplicate_timeout` argument is removed.
- `Game.history` also lists the probes and separators Puppet King sends on its own, marked `.probe == True`; code that counts or replays `history` should skip them.
- `CaptureEntry` now has four fields (`time`, `path`, `step`, `step_path`): code that unpacks it into three names must read its attributes instead.
- The pytest plugin docs explain that it loads in every pytest run where `puppetking` is installed, and how to turn it off with `-p no:puppetking`.
- Measured facts document repeated console commands, OCR after a mouse loan, reloading a save from the pause menu, and the `debug.log` lines the paused game holds back.

### Fixed

- `advance()` and `advance_to()` wait until the game has finished a long advance, so a `save()` right after it lands on the expected date.
- `Game.response` returns replies that CK3 holds back in `debug.log` while paused, by sending one date probe after 2 s; probes are marked `(probe)` in `report.md`.
- `Game.reload()` closes the pause and load menus when it fails before loading.
- `Game.reload()` no longer leaves a map tooltip open in windowed mode after loading the save.
- `report.md` lists, under each test, the commands and captures sent inside the test's own `game.step(...)` blocks.
- `Game.launch(mods=...)` no longer leaves a `dlc_load.json` behind when the player had none, and after a crash `Guardian.resume(...).restore()` moves a `dlc_load.json` created by Puppet King out of the user directory.
- The pytest plugin only marks and skips tests that use its own `game` fixture, not a project's own.
- The quick-start example works with saves of any date and takes the save name on the command line; the sample `run/` file is saved as UTF-8 with BOM, as CK3 expects.

### Security

- GitHub releases carry the wheel and the sdist signed with Sigstore; see `SECURITY.md` to verify them.
- The release workflow refuses to publish when the release tag does not match the package version, and installs its build tools from a hash-pinned requirements file.
- GitHub Actions are pinned to full commit SHAs, and an OpenSSF Scorecard workflow runs on the repository.

## [0.1.1] - 2026-12-11

First release published on PyPI.

### Added

- Release workflow that builds and checks the sdist and wheel, then publishes to PyPI (on a published GitHub release) or TestPyPI (manual run) with trusted publishing.
- PyPI badge in `README.md` and `README.fr.md`.

### Changed

- Install instructions and the optional-dependency hints printed by `doctor`, `Screen` and `OcrService` now use `pip install puppetking` and `pip install "puppetking[screen]"`; contributors keep the editable install described in `CONTRIBUTING.md`.
- README links are absolute so they work on the PyPI project page.
- `SECURITY.md` lists supported versions and response times.
- Issue forms, epic form and the issue, branch and pull request workflow are documented in `CONTRIBUTING.md`.

### Security

- The CI workflow token is restricted to read-only permissions.

## [0.1.0] - 2026-12-09

First public release.

### Added

- Core `Game` API to launch Crusader Kings III in `-debug_mode`, execute console commands in the background, read `debug.log` responses, advance in-game days (`advance`, `advance_to`), send named shortcuts (`game.shortcut`), and collect saves (`save`).
- `Guardian` backup and restoration protecting player saves, autosaves, and launcher/settings files, with crash recovery via `Guardian.resume`.
- Pre-launch safety guards: refuse launch when CK3 is already running, refuse Ironman/binary saves, refuse `output` inside `save games`, and require at least 2x free disk space before copying.
- Automatic game discovery via `CK3_EXE`, Steam registry (`HKCU\Software\Valve\Steam`), and `libraryfolders.vdf`, plus user directory discovery via `CK3_USER_DIR` and Windows `SHGetKnownFolderPath`.
- Configurable console toggle scancode (`console_scancode`, default `0x29`).
- Experimental bounded mouse loans (`Mouse`, policies `"shared"`, `"autonomous"`, `"keyboard_only"`), using only the Python standard library.
- `python -m puppetking doctor` diagnostic command.
- Experimental `[screen]` extra: Windows Graphics Capture (`Screen`) and out-of-process Windows OCR worker (`OcrService`, `ocr_service.py`) with automatic game language detection from `pdx_settings.txt` (`ocr_language="auto"`).
- Project logo (`docs/assets/logo.svg`, `docs/assets/CREDITS.md`) and restructured bilingual README (`README.md`, `README.fr.md`) with badges, features table, architecture diagram, feedback, and roadmap sections.
- Documentation index (`docs/README.md`), getting started guide (`docs/getting-started.md`), API reference (`docs/api.md`), FAQ (`docs/faq.md`), and examples index (`examples/README.md`).
- GitHub issue template configuration (`.github/ISSUE_TEMPLATE/config.yml`) and `[project.urls]` metadata in `pyproject.toml`.

[Unreleased]: https://github.com/aThorigny/puppetking/compare/v0.4.0...HEAD
[0.4.0]: https://github.com/aThorigny/puppetking/compare/v0.3.1...v0.4.0
[0.3.1]: https://github.com/aThorigny/puppetking/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/aThorigny/puppetking/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/aThorigny/puppetking/compare/v0.1.1...v0.2.0
[0.1.1]: https://github.com/aThorigny/puppetking/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/aThorigny/puppetking/releases/tag/v0.1.0
