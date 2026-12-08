<div align="center">

<img src="docs/assets/logo.svg" alt="Puppet King logo" width="120">

# Puppet King

**Script Crusader Kings III from Python, without risking your saves**

[![CI](https://github.com/aThorigny/puppetking/actions/workflows/ci.yml/badge.svg)](https://github.com/aThorigny/puppetking/actions/workflows/ci.yml)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)
![Windows](https://img.shields.io/badge/platform-Windows-0078D6)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![CK3 1.21.1.1 tested](https://img.shields.io/badge/CK3-1.21.1.1%20tested-7A1424)](docs/measured-facts.md)
![Status: alpha](https://img.shields.io/badge/status-alpha-orange)

[Installation](#installation) · [Quick start](#quick-start-in-5-minutes) · [Docs](docs/README.md) · [Feedback](#feedback)

*[Version française](README.fr.md)*

</div>

> Puppet King is an unofficial, fan-made tool. It is not affiliated with, endorsed by, or sponsored by Paradox Interactive. Crusader Kings III is a trademark of Paradox Interactive AB.

<!-- ![Puppet King running a scripted test](docs/assets/demo.gif) -->

Puppet King drives **Crusader Kings III** from Python scripts: launch a save in `-debug_mode`, run console commands in the background, advance in-game days, collect clean saves, and automatically restore every modified player file when the run finishes.

## Why Puppet King?

- **Reproducible experiments**: re-run the same scenario ten times from the exact same save and compare the resulting saves.
- **No manual clicking**: console commands, time advance, and saves run in the background while you keep using your computer.
- **No risk to your real campaign**: `Guardian` snapshots `save games` and backs up your saves and launcher files before launch, then restores them on exit.
- **Clean output separation**: saves created during a run are moved to your `output` folder, away from `save games` and Steam Cloud.
- **End-of-run report**: `game.report` lists every restored file, every moved save, and any unexpected anomaly.

## Installation

Requires **Windows** and **Python 3.11+**.

Puppet King is not yet published on PyPI (planned for v0.2). Clone the repository and install in editable mode:

```bash
git clone https://github.com/aThorigny/puppetking.git
cd puppetking
pip install -e .
```

To include the experimental screen capture and Windows OCR layer:

```bash
pip install -e ".[screen]"
```

## Quick Start in 5 Minutes

1. **Check your environment** without launching CK3:

   ```bash
   python -m puppetking doctor
   ```

   Verify that `ck3.exe` and your CK3 user directory report `[OK]` (set `CK3_EXE` or `CK3_USER_DIR` if needed).

2. **Prepare a non-Ironman save**: make sure CK3 is closed and pick an existing non-Ironman save in your `save games` folder.

3. **Run the starter script**: open [`examples/advance_and_save.py`](examples/advance_and_save.py), set `SAVE_NAME` to your save name (without `.ck3`), and run:

   ```bash
   python examples/advance_and_save.py
   ```

4. **Inspect the output**: your checkpoints (`checkpoint_t0.ck3`, `checkpoint_t1.ck3`) and `pilot_log.txt` are written to `results/`, while your `save games` folder and launcher files are restored automatically.

The core script pattern looks like this:

```python
from puppetking import Game

with Game.launch("MySave_1066_09_15", output="results") as game:
    game.run("observe")
    game.advance_to("1067.1.2")
    t0 = game.save("checkpoint_t0")       # saved and moved to results/
    game.run("run my_test.txt")           # effect file in your CK3 run/ folder
    game.advance(60)                      # 60 days while paused
    t1 = game.save("checkpoint_t1")

print(game.report)                        # player files restored
```

See [`docs/getting-started.md`](docs/getting-started.md) for a step-by-step walkthrough and [`examples/README.md`](examples/README.md) for more runnable scripts.

## Features

| Core (zero dependencies) | Experimental UI layer |
|---|---|
| Background launch in `-debug_mode` & console commands ([API](docs/api.md#game)) | Background window capture via Windows Graphics Capture ([API](docs/api.md#screen)) |
| Paused time advance (`advance`, `advance_to`) & `debug.log` replies ([API](docs/api.md#game)) | Out-of-process Windows OCR with auto game-language detection ([API](docs/api.md#screen)) |
| Save collection, `meta_date` verification & output isolation ([API](docs/api.md#game)) | Fuzzy text matching & `wait_for_text` with failure screenshots ([API](docs/api.md#screen)) |
| `Guardian` pre-launch backup, restore & crash recovery ([Safety](docs/safety.md)) | Bounded mouse loans with `Pause` abort & cursor restore ([API](docs/api.md#mouse), [Security](SECURITY.md)) |
| Layout-independent console text & named shortcuts ([Keyboard](docs/keyboard.md)) | Runnable UI & tooltip OCR example ([Examples](examples/README.md)) |
| Environment diagnostics via `python -m puppetking doctor` ([Getting started](docs/getting-started.md)) | — |

Only screen capture and OCR require `pip install -e ".[screen]"`; mouse loans and named shortcuts use only the Python standard library.

## How It Works

```mermaid
flowchart LR
    A["Python script"] --> B["Game.launch"]
    B --> C["Guardian (snapshot & backups)"]
    C --> D["CK3 in -debug_mode (background console)"]
    D --> E["Saves moved to output/"]
    E --> F["Player files restored"]
```

## Protecting Your Saves

Before launching CK3, `Guardian` snapshots your `save games` folder and backs up the loaded save, `autosave*.ck3`, `last_save.ck3`, `continue_game.json`, `pdx_settings.txt`, `dlc_load.json`, and `console_history.txt`. Launch is refused if CK3 is already running, if the save is Ironman or binary, if `output` points inside `save games`, if an un-restored backup already exists, or if free disk space is below twice the backup size.

When the `with` block exits, newly created saves are moved to `output` and every modified player file is restored. See [`docs/safety.md`](docs/safety.md) for full details and crash recovery instructions.

## Keyboard and Experimental UI

- **Keyboard**: console text is sent as Unicode (`WM_CHAR`) and named letter shortcuts use virtual key codes, so only the console toggle key depends on physical position (`console_scancode=0x29` by default) — see [`docs/keyboard.md`](docs/keyboard.md).
- **Screen capture, OCR, and mouse loans**: install `pip install -e ".[screen]"` to capture the client area and run isolated Windows OCR (auto-detecting the game language from `pdx_settings.txt`); bounded mouse loans (`"shared"`, `"autonomous"`, or `"keyboard_only"`) use only the Python standard library — see [`docs/api.md`](docs/api.md#screen) and [`SECURITY.md`](SECURITY.md).

## Limitations

- **Windows only**: relies on Win32 window messages, `SHGetKnownFolderPath`, Windows Graphics Capture, Windows OCR, and low-level hooks.
- **`-debug_mode` required**: Steam achievements are disabled during automated runs.
- **Never use on Ironman or multiplayer**: Ironman/binary saves are rejected before launch because console commands are disabled in Ironman.
- **Experimental UI layer**: screen capture and OCR require a non-minimized game window and the `[screen]` extra.

See [`docs/faq.md`](docs/faq.md) for answers to common questions.

## Measured Game Facts

All assumptions about CK3 behavior (launch flags, `debug.log` lines, background window messages, capture borders, and OCR worker isolation) are documented with the tested game version (**CK3 1.21.1.1**) in [`docs/measured-facts.md`](docs/measured-facts.md).

## Feedback

Puppet King is in **alpha** and early real-world feedback is very welcome. We are especially interested in hearing about:

- **Your use cases**: mod-testing setups, balance experiments, or workflows that feel awkward today.
- **Game updates**: anything that breaks after a Crusader Kings III patch.
- **QWERTY and other keyboard layouts**: real-world reports on named shortcuts (`game.shortcut`) and `console_scancode`.
- **Loaded mods**: testing `Game.launch(..., mods=(...))` with real mods.

Where to reach us:

- Ask questions or share ideas in **[GitHub Discussions](https://github.com/aThorigny/puppetking/discussions)**.
- Report bugs or patch breakages in **[GitHub Issues](https://github.com/aThorigny/puppetking/issues)** and include the output of `python -m puppetking doctor`.

## Roadmap

- **v0.2**: publish Puppet King on PyPI (`pip install puppetking`).
- **In-game measurements**: measure and verify the remaining `[?]` items in [`docs/measured-facts.md`](docs/measured-facts.md) (repeated console commands, OCR after mouse loans, QWERTY letter shortcuts, live mod loading via `dlc_load.json`, and calendar leap years).
- **Later**: dedicated documentation site.

## Related Projects

Puppet King complements existing CK3 modding tools:

- **[pdx-test-runner](https://github.com/kaiser-chris/pdx-test-runner)** (Go, MIT): runs scripted game tests headlessly without console sessions, save management, or screen capture.
- **[ck3-tiger](https://github.com/amtep/tiger)**: validates mod files statically without launching the game.

Puppet King covers the live-session layer: loading a real save, driving console commands, advancing time, collecting saves, and optionally reading the UI.

## Acknowledgements

The code and documentation of Puppet King were written with the help of AI coding assistants: Claude (Anthropic) and Gemini (Google). Every change is reviewed and tested before it is merged. No generative AI was used to create images, sounds or any other media. The logo is adapted from the *Puppet* icon by Lorc ([game-icons.net](https://game-icons.net/1x1/lorc/puppet.html), CC BY 3.0); see [`docs/assets/CREDITS.md`](docs/assets/CREDITS.md).

## License

[MIT](LICENSE)
