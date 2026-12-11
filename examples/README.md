# Examples

Runnable scripts demonstrating Puppet King workflows. Before running any script, make sure Crusader Kings III is closed, edit `SAVE_NAME` to match one of your non-Ironman saves (without `.ck3`), and adjust `OUTPUT_DIR` if needed.

- [`advance_and_save.py`](advance_and_save.py) — Launches a save in observe mode, advances to a target date (`1067.1.2`), saves a checkpoint, advances 60 more days, and saves a second checkpoint.
- [`test_run_file.py`](test_run_file.py) — Executes a CK3 `run/` effect script via the console, reads its reply from `debug.log`, and captures before/after saves.
- [`read_screen.py`](read_screen.py) — Opens a game panel with `game.shortcut`, waits for OCR text, borrows the mouse to hover a tooltip, and reads the tooltip with Windows OCR (requires `pip install "puppetking[screen]"`).

See [`docs/getting-started.md`](../docs/getting-started.md) for setup instructions and [`docs/api.md`](../docs/api.md) for the full API reference.
