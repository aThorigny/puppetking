# Changelog

All notable changes to Puppet King are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).
While the major version is `0`, the public API may change between minor releases.

## [0.1.0] - 2026-12-07

### Added

- Core `Game` API to launch Crusader Kings III in `-debug_mode`, execute console commands in the background, read `debug.log` responses, advance in-game days (`advance`, `advance_to`), and collect saves (`save`).
- `Guardian` backup and restoration protecting player saves, autosaves, and launcher/settings files, with crash recovery via `Guardian.resume`.
- Pre-launch safety guards: refuse launch when CK3 is already running, refuse Ironman/binary saves, refuse `output` inside `save games`, and require at least 2x free disk space before copying.
- Automatic game discovery via `CK3_EXE`, Steam registry (`HKCU\Software\Valve\Steam`), and `libraryfolders.vdf`, plus user directory discovery via `CK3_USER_DIR` and Windows `SHGetKnownFolderPath`.
- Configurable console toggle scancode (`console_scancode`, default `0x29`).
- `python -m puppetking doctor` diagnostic command.
- Experimental `[screen]` extra: Windows Graphics Capture (`Screen`), out-of-process Windows OCR worker (`OcrService`, `ocr_service.py`) with automatic game language detection from `pdx_settings.txt` (`ocr_language="auto"`), named shortcuts (`game.shortcut`), and bounded mouse loans (`Mouse`, policies `"shared"`, `"autonomous"`, `"keyboard_only"`).
