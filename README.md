<div align="center">

<img src="https://raw.githubusercontent.com/aThorigny/puppetking/main/docs/assets/logo.svg" alt="Puppet King logo" width="160">

# Puppet King

### Playwright for Crusader Kings III

**Write end-to-end tests and game experiments for CK3 mods and tools in Python, without risking your saves.**

[![CI](https://github.com/aThorigny/puppetking/actions/workflows/ci.yml/badge.svg)](https://github.com/aThorigny/puppetking/actions/workflows/ci.yml)
[![Unit test coverage](https://codecov.io/gh/aThorigny/puppetking/graph/badge.svg "Unit tests only: tests in the real game are not counted")](https://app.codecov.io/gh/aThorigny/puppetking)
[![PyPI](https://img.shields.io/pypi/v/puppetking)](https://pypi.org/project/puppetking/)
[![OpenSSF Scorecard](https://api.scorecard.dev/projects/github.com/aThorigny/puppetking/badge)](https://scorecard.dev/viewer/?uri=github.com/aThorigny/puppetking)
[![OpenSSF Best Practices](https://www.bestpractices.dev/projects/18079/badge)](https://www.bestpractices.dev/projects/18079)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)
![Windows](https://img.shields.io/badge/platform-Windows-0078D6)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](https://github.com/aThorigny/puppetking/blob/main/LICENSE)
[![CK3 1.21.1.1 and 1.21.2 tested](https://img.shields.io/badge/CK3-1.21.1.1%20%7C%201.21.2%20tested-7A1424)](https://github.com/aThorigny/puppetking/blob/main/docs/measured-facts.md)
![Status: alpha](https://img.shields.io/badge/status-alpha-orange)

[Why](#why-puppet-king) · [Installation](#installation) · [Quick start](#quick-start) · [Docs](https://github.com/aThorigny/puppetking/blob/main/docs/README.md) · [Roadmap](https://github.com/aThorigny/puppetking/blob/main/ROADMAP.md) · [Contributing](#contributing)

*[Version française](https://github.com/aThorigny/puppetking/blob/main/README.fr.md)*

</div>

> Puppet King is an unofficial, fan-made tool. It is not affiliated with, endorsed by, or sponsored by Paradox Interactive. Crusader Kings III is a trademark of Paradox Interactive AB.

Puppet King drives **Crusader Kings III** from Python scripts: launch a save in `-debug_mode`, run console commands in the background, advance in-game days, collect clean saves, and restore your player files when the run finishes.

https://github.com/user-attachments/assets/b481e351-c1f0-46f6-983b-2d168845b46e

*Python commands on the left, their effect in the game on the right. Game loading is sped up 10×. Crusader Kings III © Paradox Interactive. Unofficial tool.*

## Why Puppet King?

Puppet King was born while building tools and content for Crusader Kings III. The more the project grew, the more every change needed to be checked in the real game: does the effect fire, does the value move the way the wiki says, does the save still load after the last patch? Some mechanics are barely documented at all, so the only way to know is to observe them in game, again and again.

On the web, this problem was solved long ago. Tools like **Playwright** and **Selenium** open a real browser, click through a real page, and check the result, so developers never have to repeat the same manual check. Puppet King brings that idea to CK3: it opens the real game, loads a real save, drives the console, advances time, and collects the resulting saves, then restores the loaded save, autosaves, and settings files when the run ends.

Like Playwright, it is meant to be two things at once:

- 🧪 **A simple end-to-end testing tool** for mod and content creators, so they can work faster, with more control and more peace of mind.
- 🤖 **A safe entry point for AI agents** that want to drive and observe the game, from Python scripts or through the optional, experimental [MCP server](https://github.com/aThorigny/puppetking/blob/main/docs/mcp.md), with limits you set.

## Who Is It For?

| You are... | Puppet King helps you... |
|---|---|
| 🛠️ **A mod author** | check that your events and effects actually work in a live game, after every change and every patch |
| 💻 **A tool developer** | produce real saves from controlled scenarios to test your parser, planner, or analyzer |
| 🔬 **A mechanics researcher** | measure how a value changes over days or years, from the exact same save, as many times as you need |
| 🤖 **An AI or automation tinkerer** | give an agent a safe, scripted way to drive and observe the game without touching your real campaign |

## What It Is Not

- 🚫 **Not a bot.** Puppet King does not play your campaign for you, and it is not meant to.
- 🚫 **Not for multiplayer or Ironman.** Console commands are disabled in Ironman, and Ironman saves are refused before launch. Never use it in a multiplayer game: Puppet King cannot detect a multiplayer session, so this rule is up to you.
- 🚫 **Not a mod.** It does not modify the game's installation and ships no game files.

## What It Does Today

- 🔁 **Reproducible experiments**: start again from the exact same save as often as you need, compare two cases, and be told when the runs are only [copies of each other](https://github.com/aThorigny/puppetking/blob/main/docs/experiments.md#does-the-game-replay-the-same-chance).
- ⚙️ **No manual clicking**: console commands, time advance, and saves run in the background while you keep using your computer.
- 🛡️ **Your real campaign is protected**: `Guardian` snapshots `save games` and backs up the loaded save, autosaves, and launcher files before launch, then restores them on exit. If your script is killed, a second process restores them once the game is closed; if that fails, the backup stays in `output` for [recovery](https://github.com/aThorigny/puppetking/blob/main/docs/safety.md#recovery-after-a-crash-or-interrupted-script).
- 📁 **Clean output separation**: saves created during a run are moved to your `output` folder, away from `save games` and Steam Cloud.
- 📝 **Tests without code, or with pytest**: describe a test in a small TOML file, or write it in Python.
- 🎞️ **A report you can replay**: `report.html` lists the tests of a run and replays a failed one step by step.
- 🔎 **Answers from your saves and your mods**: check the content of a save, compare two saves, and see only the errors your mod added.
- 📋 **Proof that your files are back**: `game.report` lists every restored file, every moved save, and any unexpected anomaly.
- 👁️ **Experimental screen reading**: capture the game window in the background, read text with Windows OCR, and wait for a given text to appear on screen.

## Installation

Requires **Windows** and **Python 3.11+**.

Install Puppet King from PyPI:

```bash
pip install puppetking
```

To include the experimental screen capture and Windows OCR layer:

```bash
pip install "puppetking[screen]"
```

To write tests with pytest, use `pip install "puppetking[pytest,screen]"`.

To contribute or run the test suite, clone the repository instead and follow [`CONTRIBUTING.md`](https://github.com/aThorigny/puppetking/blob/main/CONTRIBUTING.md).

## Quick Start

Test your own mod without writing code. No Python on your computer yet, or something does not work? The [step-by-step guide](https://github.com/aThorigny/puppetking/blob/main/docs/getting-started.md) starts from zero.

1. **Install** Puppet King (see [Installation](#installation)), then open a terminal in the folder where you want your tests.

2. **Check your computer**, without launching the game. `ck3.exe` and `user directory` must be `[OK]`:

   ```bash
   python -m puppetking doctor
   ```

3. **Choose a save**: this lists yours, and says which ones can start a test. Ironman saves cannot.

   ```bash
   python -m puppetking saves
   ```

4. **Write the test**. `python -m puppetking init` alone lists your mods:

   ```bash
   python -m puppetking init --mod mod/my_mod.mod --save "MySave_1180_03_02"
   ```

5. **Run it**, with the game closed. Puppet King starts the game; plan several minutes in all. You can use your mouse and keyboard in other windows meanwhile:

   ```bash
   python -m puppetking run my_mod.ck3test.toml
   ```

The test checks that your mod loads, then that 30 days pass, without an error in its files. `PASSED` or `FAILED` is printed at the end, with the file and the line of each error, and your own files are put back.

To drive the game from Python instead, a script looks like this:

```python
from puppetking import Game

with Game.launch("MySave_1180_03_02", output="results") as game:
    game.advance(30)                      # relative: works whatever the save date
    t0 = game.save("checkpoint_t0")       # saved and moved to results/
    game.run("run puppetking_sample.txt")  # copy from examples/run/ to your CK3 run/ folder first
    game.advance(60)                      # 60 days while paused
    t1 = game.save("checkpoint_t1")

print(game.report)                        # player files restored
```

See [`docs/scripts.md`](https://github.com/aThorigny/puppetking/blob/main/docs/scripts.md) to run your first script, and [`examples/README.md`](https://github.com/aThorigny/puppetking/blob/main/examples/README.md) for more runnable scripts.

## Features

| Core (zero dependencies) | Experimental UI layer |
|---|---|
| Background launch in `-debug_mode` & console commands ([API](https://github.com/aThorigny/puppetking/blob/main/docs/api.md#game)) | Background window capture via Windows Graphics Capture ([API](https://github.com/aThorigny/puppetking/blob/main/docs/api.md#screen)) |
| Paused time advance (`advance`, `advance_to`) & `debug.log` replies ([API](https://github.com/aThorigny/puppetking/blob/main/docs/api.md#game)) | Out-of-process Windows OCR with auto game-language detection ([API](https://github.com/aThorigny/puppetking/blob/main/docs/api.md#screen)) |
| Save collection, `meta_date` verification & output isolation ([API](https://github.com/aThorigny/puppetking/blob/main/docs/api.md#game)) | Fuzzy text matching & `wait_for_text` with failure screenshots ([API](https://github.com/aThorigny/puppetking/blob/main/docs/api.md#screen)) |
| `Guardian` pre-launch backup, restore & crash recovery ([Safety](https://github.com/aThorigny/puppetking/blob/main/docs/safety.md)) | Bounded mouse loans with `Pause` abort & cursor restore ([API](https://github.com/aThorigny/puppetking/blob/main/docs/api.md#mouse), [Security](https://github.com/aThorigny/puppetking/blob/main/SECURITY.md)) |
| Layout-independent console text & named shortcuts ([Keyboard](https://github.com/aThorigny/puppetking/blob/main/docs/keyboard.md)) | Runnable UI & tooltip OCR example ([Examples](https://github.com/aThorigny/puppetking/blob/main/examples/README.md)) |
| Environment diagnostics via `python -m puppetking doctor` ([Setup checks](https://github.com/aThorigny/puppetking/blob/main/docs/setup-checks.md)) | — |

### What do you want to do?

| Goal | Start with | Guide |
|---|---|---|
| Write a test **without code**, in a small TOML file | `python -m puppetking run my_test.ck3test.toml` | [Scenarios](https://github.com/aThorigny/puppetking/blob/main/docs/scenarios.md) |
| Write tests in Python, with **pytest** | `pip install "puppetking[pytest]"`, then `python -m pytest --run-game --ck3-save NAME` | [pytest](https://github.com/aThorigny/puppetking/blob/main/docs/pytest.md) |
| Understand a failed test, step by step | `report.html`, written at the end of a pytest run; `--ck3-trace=on-failure` adds a capture per step | [Report](https://github.com/aThorigny/puppetking/blob/main/docs/report.md) |
| Know what broke **after a game update**: Puppet King, your mod, or a test | `python -m puppetking selfcheck --save NAME`, then `python -m puppetking compare-runs OLD NEW` | [Game updates](https://github.com/aThorigny/puppetking/blob/main/docs/game-updates.md) |
| See only the **new errors** of your mods, or find which mods crash the game while it loads (not tried on a real crash yet) | `python -m puppetking errors` (with a baseline), `python -m puppetking find-mod` | [Mods](https://github.com/aThorigny/puppetking/blob/main/docs/mods.md) |
| Read a save, check its content, compare two saves | `Save.open`, `save.character`, `save.check`, `Save.diff` | [Saves](https://github.com/aThorigny/puppetking/blob/main/docs/saves.md) |
| Compare values with a reference file, or follow them over time as CSV or a chart | `ck3_snapshot`, `track_values` | [Values](https://github.com/aThorigny/puppetking/blob/main/docs/values.md) |
| **Compare two cases** over several runs, such as with and without an event, and measure the speed of the game | `compare`, `compare_launches`, `measure_speed` | [Experiments](https://github.com/aThorigny/puppetking/blob/main/docs/experiments.md) |
| Ask the running game a question, or **why an event does not fire** | `game.is_true`, `game.value`, `game.explain` | [Live questions](https://github.com/aThorigny/puppetking/blob/main/docs/live-questions.md) |
| Know how long a series takes, follow it, be told on Discord | `python -m puppetking estimate --series NAME`, `python -m puppetking status FOLDER` | [Timing](https://github.com/aThorigny/puppetking/blob/main/docs/timing.md) |
| **Share the game** between several scripts or AI agents on one computer, and reserve it for yourself | `python -m puppetking queue`, `python -m puppetking queue reserve` | [Queue](https://github.com/aThorigny/puppetking/blob/main/docs/queue.md) |
| Free the disk space of old runs | `python -m puppetking clean FOLDER --max-runs 5` (shows the plan, deletes nothing) | [Disk space](https://github.com/aThorigny/puppetking/blob/main/docs/disk-space.md) |
| Write a test from the commands you type in the game *(experimental)* | `python -m puppetking record my_test.ck3test.toml --save NAME` | [Recording](https://github.com/aThorigny/puppetking/blob/main/docs/recording.md) |
| Let an AI agent drive a test session *(experimental)* | `pip install "puppetking[mcp]"`, then add the server to your AI client | [MCP server](https://github.com/aThorigny/puppetking/blob/main/docs/mcp.md) |

Screen capture and OCR need `pip install "puppetking[screen]"`, the pytest plugin `puppetking[pytest]`, and the MCP server `puppetking[mcp]`. Everything else uses only the Python standard library.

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

Before launching CK3, `Guardian` snapshots your `save games` folder and backs up the loaded save, `autosave*.ck3`, `last_save.ck3`, `continue_game.json`, `pdx_settings.txt`, `dlc_load.json`, and `console_history.txt`. A launch waits while CK3 is already running. It is refused if the save is Ironman, if `output` points inside `save games`, if an un-restored backup already exists, or if free disk space is below twice the backup size.

When the `with` block exits, newly created saves are moved to `output` and every modified player file is restored. See [`docs/safety.md`](https://github.com/aThorigny/puppetking/blob/main/docs/safety.md) for full details and crash recovery instructions.

## Keyboard and Experimental UI

- **Keyboard**: console text is sent as Unicode (`WM_CHAR`) and named letter shortcuts use virtual key codes, so only the console toggle key depends on physical position (`console_scancode=0x29` by default). See [`docs/keyboard.md`](https://github.com/aThorigny/puppetking/blob/main/docs/keyboard.md).
- **Screen capture, OCR, and mouse loans**: install `pip install "puppetking[screen]"` to capture the client area and run isolated Windows OCR (auto-detecting the game language from `pdx_settings.txt`); bounded mouse loans (`"shared"`, `"autonomous"`, or `"keyboard_only"`) use only the Python standard library. See [`docs/api.md`](https://github.com/aThorigny/puppetking/blob/main/docs/api.md#screen) and [`SECURITY.md`](https://github.com/aThorigny/puppetking/blob/main/SECURITY.md).

## Limitations

- **Windows only**: relies on Win32 window messages, `SHGetKnownFolderPath`, Windows Graphics Capture, Windows OCR, and low-level hooks.
- **`-debug_mode` required**: Steam achievements are disabled during automated runs.
- **Never use on Ironman or multiplayer**: Ironman saves are rejected before launch because console commands are disabled in Ironman (binary autosaves can be launched, though `Save.open()` cannot read them — see [Which Saves Work](https://github.com/aThorigny/puppetking/blob/main/docs/saves.md#which-saves-work)); multiplayer is not detected, so staying out of it is up to you.
- **Experimental UI layer**: screen capture and OCR require a non-minimized game window and the `[screen]` extra.
- **Disk usage**: collected saves pile up in `output`; clean it regularly, or turn on the [cleanup of old runs](https://github.com/aThorigny/puppetking/blob/main/docs/disk-space.md), which is off by default.

See [`docs/faq.md`](https://github.com/aThorigny/puppetking/blob/main/docs/faq.md) for answers to common questions.

## Measured Game Facts

All assumptions about CK3 behavior (launch flags, `debug.log` lines, background window messages, capture borders, and OCR worker isolation) are documented with the game version they were measured on (**CK3 1.21.1.1** or **1.21.2**) in [`docs/measured-facts.md`](https://github.com/aThorigny/puppetking/blob/main/docs/measured-facts.md).

## Roadmap

Where Puppet King is heading, in short:

- 🚀 **Now (v0.4)**: player files that come back even when a script is killed, answers when the game's log goes silent, a check to run after each game update, faster commands, and repeated and compared experiments, on top of the tests without code and the HTML report of v0.3. The script recorder and the MCP server for AI agents are still experimental.
- 🧭 **Next (v0.5)**: a first test of your own mod in minutes, without writing code, and work on reloading a save in other game languages, if their menus can be read reliably. Two studies come first, and a feature follows only if the measurements allow it: trying every event of a mod, and checking a change without starting the game again.
- 🔭 **Later**: unattended overnight batches, a ready-to-use GitHub Action, a community examples gallery, a documentation site, and maybe other Paradox games.

Read the full [ROADMAP.md](https://github.com/aThorigny/puppetking/blob/main/ROADMAP.md), and tell us what matters most to you.

## Contributing

Puppet King is young, and every bit of help counts: a bug report, a test on your keyboard layout, an example script, or a pull request.

- Start with the [contributing guide](https://github.com/aThorigny/puppetking/blob/main/CONTRIBUTING.md), then look for items marked **good first issue** in the [roadmap](https://github.com/aThorigny/puppetking/blob/main/ROADMAP.md).
- Ask questions or share ideas in **[GitHub Discussions](https://github.com/aThorigny/puppetking/discussions)**.
- Report bugs or patch breakages in **[GitHub Issues](https://github.com/aThorigny/puppetking/issues)** and include the output of `python -m puppetking doctor`, and of `python -m puppetking selfcheck --save NAME` after a game update.

We are especially interested in hearing about:

- **Your use cases**: mod-testing setups, balance experiments, or workflows that feel awkward today.
- **Game updates**: anything that breaks after a Crusader Kings III patch.
- **QWERTY and other keyboard layouts**: real-world reports on named shortcuts (`game.shortcut`) and `console_scancode`.
- **Loaded mods**: testing `Game.launch(..., mods=(...))` with real mods.

If Puppet King saves you time, a star on GitHub helps other modders find it.

## Related Tools

Puppet King works alongside other great tools from the Paradox modding community:

- **[ck3-tiger](https://github.com/amtep/tiger)**: a static validator that checks mod files for errors without launching the game. Run it first, then use Puppet King to see how the mod behaves in a live game.
- **[pdx-test-runner](https://github.com/kaiser-chris/pdx-test-runner)**: launches the game in the background, runs the engine's own scripted tests, and produces a report (its example targets Victoria 3).

Puppet King takes a different angle: like Playwright for a browser, it drives a real game session from the outside. It loads a real save, types console commands, advances time, collects saves, and can read the screen, then restores your files when the run ends.

## Acknowledgements

The code and documentation of Puppet King were written with the help of AI coding assistants: Claude (Anthropic) and Gemini (Google). Every change is reviewed and tested before it is merged. No generative AI was used to create images, sounds or any other media. The logo is adapted from the *Puppet* icon by Lorc ([game-icons.net](https://game-icons.net/1x1/lorc/puppet.html), CC BY 3.0); see [`docs/assets/CREDITS.md`](https://github.com/aThorigny/puppetking/blob/main/docs/assets/CREDITS.md).

## License

[MIT](https://github.com/aThorigny/puppetking/blob/main/LICENSE)
