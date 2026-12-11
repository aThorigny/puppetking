# Changelog

All notable changes to Puppet King are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).
While the major version is `0`, the public API may change between minor releases.

## [Unreleased]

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

[Unreleased]: https://github.com/aThorigny/puppetking/compare/v0.1.1...HEAD
[0.1.1]: https://github.com/aThorigny/puppetking/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/aThorigny/puppetking/releases/tag/v0.1.0
