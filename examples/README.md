# Examples

Runnable scripts demonstrating Puppet King workflows. `pip` does not install them: [download the repository as a ZIP](https://github.com/aThorigny/puppetking/archive/refs/heads/main.zip), extract it, and run the commands below from the extracted folder. Before running any in-game script, make sure Crusader Kings III is closed and pick one of your non-Ironman saves (name without `.ck3`). They take the save name on the command line, except `read_screen.py`, which uses its `SAVE_NAME` constant. `assert_on_save.py` runs offline on any `.ck3` file without launching CK3. Adjust `OUTPUT_DIR` if needed.

- [`smoke_test.py`](smoke_test.py) — Quick setup check: launches a save, advances one day with `tick_day 1` and prints the console reply, advances 3 days, saves a checkpoint, and prints the guardian report:

  ```bash
  python examples/smoke_test.py "MySave_1180_03_02"
  ```
- [`advance_and_save.py`](advance_and_save.py) — Launches a save in observe mode, advances 30 days, saves a checkpoint, advances 60 more days, and saves a second checkpoint. Time is relative, so any save date works:

  ```bash
  python examples/advance_and_save.py "MySave_1180_03_02"
  ```
- [`run_effect_file.py`](run_effect_file.py) — Runs the sample effect file [`run/puppetking_sample.txt`](run/puppetking_sample.txt) (gives 100 gold to the played character; runs as the played character rather than in observe mode, where the gold would go to another character) via the `run` console command, prints the console reply read from `debug.log`, and captures before/after saves. Copy the sample to `<CK3 user directory>\run\` first (create the `run` folder if it is missing), then:

  ```bash
  python examples/run_effect_file.py "MySave_1180_03_02"
  ```
- [`ask_the_game.py`](ask_the_game.py) — Asks the running game for the gold and prestige of the played character, then which condition of a trigger is false, without writing a save (needs a played character):

  ```bash
  python examples/ask_the_game.py "MySave_1180_03_02"
  ```

  See [`docs/live-questions.md`](../docs/live-questions.md).
- [`read_screen.py`](read_screen.py) — Opens a game panel with `game.shortcut`, waits for OCR text, borrows the mouse to hover a tooltip, and reads the tooltip with Windows OCR (requires `pip install "puppetking[screen]"`).
- [`assert_on_save.py`](assert_on_save.py) — Offline example (does not launch CK3, works on any platform): opens a plain-text `.ck3` save file given on the command line, prints its header metadata and played character, and runs two soft checks with `save.check()` (exits with code `1` if any check fails):

  ```bash
  python examples/assert_on_save.py results/checkpoint_t0.ck3
  ```

  See [`docs/saves.md`](../docs/saves.md).
- [`scenarios/sample_effect.ck3test.toml`](scenarios/sample_effect.ck3test.toml) — A test without code: saves, runs the sample effect file, saves again, and checks that the played character gained 100 gold. Copy the sample to `<CK3 user directory>\run\` first, then:

  ```bash
  python -m puppetking run examples/scenarios/sample_effect.ck3test.toml --save "MySave_1180_03_02"
  ```

  See [`docs/scenarios.md`](../docs/scenarios.md).
- [`track_stress.py`](track_stress.py) — Follows the stress and gold of the played character for 90 days, one point every 30 days, and writes `results/stress.csv` and the chart `results/stress.svg`. Each point writes a full save, then deletes it:

  ```bash
  python examples/track_stress.py "MySave_1180_03_02"
  ```

  See [`docs/values.md`](../docs/values.md).
- [`compare_gold.py`](compare_gold.py) — Repeats a year from the same save, twice with a gift of 100 gold and twice without, prints the comparison, and writes a CSV file. Each run reloads the save, so expect at least 3 to 5 minutes for the reloads alone (requires `pip install "puppetking[screen]"` and the English user interface; not run in the game yet):

  ```bash
  python examples/compare_gold.py "MyThrowaway_1066_09_15"
  ```

  See [`docs/experiments.md`](../docs/experiments.md).
- [`mod/pk_sample`](mod/pk_sample) — A small mod of 30 events, some that work and some with a mistake planted in them, to try the commands that need a mod. Copy the content of `examples/mod` (the folder and `pk_sample.mod`) to `<CK3 user directory>\mod\` first, then:

  ```bash
  python -m puppetking try-events --mod mod/pk_sample.mod --save "MyThrowaway_1066_09_15"
  ```

  See [`docs/mods.md`](../docs/mods.md#looking-at-the-window-of-every-event).
- [`pytest/test_my_mod.py`](pytest/test_my_mod.py) — Three pytest tests that share one running game: one checks the console reply to `tick_day`, one advances a week and saves (the save's date is checked), and one starts from the reloaded starting save (`fresh_save`, needs the screen extra). Install `pip install "puppetking[pytest,screen]"`, then:

  ```bash
  python -m pytest examples/pytest --run-game --ck3-save "MySave_1180_03_02"
  ```

  Without `--run-game`, all three are skipped. See [`docs/pytest.md`](../docs/pytest.md).

See [`docs/getting-started.md`](../docs/getting-started.md) for setup instructions and [`docs/api.md`](../docs/api.md) for the full API reference.
