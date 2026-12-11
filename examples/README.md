# Examples

Runnable scripts demonstrating Puppet King workflows. Before running any script, make sure Crusader Kings III is closed and pick one of your non-Ironman saves (name without `.ck3`). `advance_and_save.py` takes the save name on the command line; the other scripts use their `SAVE_NAME` constant. Adjust `OUTPUT_DIR` if needed.

- [`advance_and_save.py`](advance_and_save.py) — Launches a save in observe mode, advances 30 days, saves a checkpoint, advances 60 more days, and saves a second checkpoint. Time is relative, so any save date works:

  ```bash
  python examples/advance_and_save.py "MySave_1180_03_02"
  ```
- [`test_run_file.py`](test_run_file.py) — Executes a CK3 `run/` effect script via the console, reads its reply from `debug.log`, and captures before/after saves.
- [`read_screen.py`](read_screen.py) — Opens a game panel with `game.shortcut`, waits for OCR text, borrows the mouse to hover a tooltip, and reads the tooltip with Windows OCR (requires `pip install "puppetking[screen]"`).

See [`docs/getting-started.md`](../docs/getting-started.md) for setup instructions and [`docs/api.md`](../docs/api.md) for the full API reference.
