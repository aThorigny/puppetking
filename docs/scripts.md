# Writing a Script in Python

A script drives the game step by step from Python: launch a save, run commands, advance time, and keep the saves it makes. To test a mod without writing Python, start with [Getting Started](getting-started.md) instead.

You need Puppet King installed and `python -m puppetking doctor` without a `[MISSING]` line for `ck3.exe` and the user directory (see [Getting Started](getting-started.md)). See also the [API Reference](api.md) and the [Documentation Index](README.md).

## Optional Extras

`pip install puppetking` installs the core package (`Game`, `Guardian`, `Mouse`, named shortcuts, and `doctor`), without any third-party dependency. Three extras add the rest:

| Command | What it adds |
|---|---|
| `pip install "puppetking[screen]"` | The experimental screen capture and Windows OCR layer (`Screen`), with `pillow`, `numpy`, `windows-capture`, and `winocr`. |
| `pip install "puppetking[pytest]"` | Tests in Python: see [Testing a Mod with pytest](pytest.md). |
| `pip install "puppetking[mcp]"` | The experimental [MCP server](mcp.md). |

They can be combined: `pip install "puppetking[pytest,screen]"`.

## Run Your First Script

`pip` does not install the example files. [Download the repository as a ZIP](https://github.com/aThorigny/puppetking/archive/refs/heads/main.zip), extract it, and open a terminal in the extracted folder (the one that holds `examples`): the commands below start from there.

1. **Close Crusader Kings III** if it is open. `Game.launch()` never starts a second instance and never closes yours: it [waits](queue.md) until you quit the game.
2. **Pick a non-Ironman save** inside `<CK3 user directory>\save games\` (see [Which Saves Work](saves.md#which-saves-work)). `python -m puppetking saves` lists the names to use, **without** the `.ck3` extension (for example `MySave_1180_03_02`). Any in-game date works: the starter script advances time relative to the save date.
3. **Run [`examples/advance_and_save.py`](../examples/advance_and_save.py)** with your save name:

   ```bash
   python examples/advance_and_save.py "MySave_1180_03_02"
   ```

   Without an argument the script uses its `SAVE_NAME` constant. Edit `OUTPUT_DIR` in the script if you want the results somewhere else (any directory **outside** `save games`).

What happens automatically during the run:

1. `Guardian` verifies pre-launch safety rules (no running CK3, non-Ironman save, `output` outside `save games`, no leftover un-restored backup, at least 2x free disk space).
2. `Guardian` snapshots `save games` and backs up your loaded save, autosaves, and launcher/settings files into `<output>/_guardian_backup/`.
3. CK3 starts with `-gdpr-compliant -debug_mode -loadsave=<save>` (and `-disable_ai` by default). With `background=True` (default), Puppet King restores focus to your previous foreground window once the game loads.
4. Puppet King waits for `Setting idler 'In Game'` in `logs/debug.log`, then sends console commands (`observe`, `tick_day`, `save`) directly to the game window.
5. When the `with` block exits, Puppet King closes CK3, moves newly created saves into `output`, restores every backed-up player file, and deletes `_guardian_backup/` if no anomalies were detected.

> **Keyboard note:** If your keyboard layout binds the CK3 debug console to a physical key other than the key to the left of `1` (`0x29`), pass `console_scancode=...` to `Game.launch()`, `--console-scancode` to the `run`, `record`, `selfcheck`, `try-events`, and `mcp` commands, or `--ck3-console-scancode` to pytest. See [Keyboard Handling](keyboard.md).

## Where to Find the Produced Files

Everything written by the session is collected inside your `output` directory (for example `results/`):

- **`results/<name>.ck3`**: saves created with `game.save("<name>")` (and any other new saves written to `save games` during the run, moved out by `Guardian`). A file of the same name that no earlier run wrote is renamed to `<name>_kept1.ck3`, never overwritten.
- **`results/puppetking-saves.json`**: list of the saves written by your runs, so that running a script again can replace them.
- **`results/pilot_log.txt`**: timestamped log of operational events (version of the game, foreground restoration, OCR service restarts, and mouse loans).
- **`results/puppetking-files.jsonl`**: list of the files written by each run, used to recognise them when you [clean old runs](disk-space.md).
- **`results/captures/`**: failure screenshots saved automatically if `game.screen.wait_for_text(...)` times out (when using `[screen]`).
- **`results/_guardian_backup/`**: temporary backup directory removed automatically when `game.close()` finishes cleanly with `game.report.anomalies == []`. If a script is killed mid-run, a second process restores your files once you quit the game; if it could not, this folder stays intact for manual recovery (see [Save Safety and Crash Recovery](safety.md)).

## Test an Effect File

Testing an effect is the main reason to drive the game from a script. The repository ships a tiny effect file to try it:

1. **Copy** [`examples/run/puppetking_sample.txt`](../examples/run/puppetking_sample.txt) to `<CK3 user directory>\run\`. Create the `run` folder if it does not exist:

   ```powershell
   New-Item -ItemType Directory -Force "$env:USERPROFILE\Documents\Paradox Interactive\Crusader Kings III\run"
   Copy-Item examples\run\puppetking_sample.txt "$env:USERPROFILE\Documents\Paradox Interactive\Crusader Kings III\run\"
   ```

   Adjust the path if your CK3 user directory is elsewhere (the one `doctor` reports).
2. **Run** [`examples/run_effect_file.py`](../examples/run_effect_file.py) with your save name:

   ```bash
   python examples/run_effect_file.py "MySave_1180_03_02"
   ```

3. **Check the result**: the script prints the console reply, then saves `before_effect` and `after_effect` in `results/`. The played character should have 100 more gold after the effect. If nothing changed, the file was probably not found: check its location.

CK3 expects `run/` files to be saved in UTF-8 with BOM, so save your own effect files in that encoding as well.

> What the console prints when a file is missing is still to be measured in game (see [Measured Game Facts](measured-facts.md#not-yet-measured-)).

## See Also

- [Examples](../examples/README.md)
- [Testing a Mod with pytest](pytest.md)
- [API Reference](api.md)
- [Documentation Index](README.md)
