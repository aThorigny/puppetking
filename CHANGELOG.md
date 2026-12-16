# Changelog

All notable changes to Puppet King are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).
While the major version is `0`, the public API may change between minor releases.

## [Unreleased]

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

[Unreleased]: https://github.com/aThorigny/puppetking/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/aThorigny/puppetking/compare/v0.1.1...v0.2.0
[0.1.1]: https://github.com/aThorigny/puppetking/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/aThorigny/puppetking/releases/tag/v0.1.0
