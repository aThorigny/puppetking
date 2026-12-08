# Puppet King

> Puppet King is an unofficial, fan-made tool. It is not affiliated with, endorsed by, or sponsored by Paradox Interactive. Crusader Kings III is a trademark of Paradox Interactive AB.

*[Version française](README.fr.md)*

Puppet King lets you drive **Crusader Kings III** from Python scripts: launch a save with `-debug_mode`, run console commands in the background, advance in-game days, collect clean saves, and automatically restore every modified player file when the run finishes. It is built for modders and mechanics testers who want reproducible, scripted runs instead of manual clicking.

## Installation

Requires **Windows** and **Python 3.11+**.

Puppet King is not yet published on PyPI (planned for v0.2). Clone the repository first:

```bash
git clone https://github.com/aThorigny/puppetking.git
cd puppetking
```

Core package (console, time, saves, guardian, shortcuts — zero third-party dependencies):

```bash
pip install -e .
```

With experimental screen capture and Windows OCR support:

```bash
pip install -e ".[screen]"
```

Verify your environment without launching the game:

```bash
python -m puppetking doctor
```

## Quick Start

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

More scripts are available in [`examples/`](examples/).

## Protecting Your Saves

Before launching CK3, the `Guardian` snapshots your `save games` folder and backs up the loaded save, `autosave*.ck3`, `last_save.ck3`, `continue_game.json`, `pdx_settings.txt`, `dlc_load.json`, and `console_history.txt`. Launch is refused if CK3 is already running, if the target save is Ironman/binary, if `output` points inside `save games`, or if free disk space is lower than twice the backup size.

When the `with` block exits, newly created saves are moved into `output` (keeping them out of `save games` and Steam Cloud) and every backed-up player file is restored. See [`docs/safety.md`](docs/safety.md) for full details and crash recovery instructions.

## Keyboard Layout

- Console command text is sent as Unicode (`WM_CHAR`) and does not depend on keyboard layout.
- Named letter shortcuts (`game.shortcut(...)`) use virtual key codes and work without a layout switch.
- Only the console toggle key depends on physical key position (`console_scancode=0x29` by default, the key to the left of `1`). Pass a custom scancode to `Game.launch(..., console_scancode=...)` if your layout binds the console elsewhere.

See [`docs/keyboard.md`](docs/keyboard.md) for measured rules and supported modifiers.

## Screen Capture, OCR, and Mouse Loans (Experimental)

Optional features installed via `pip install -e ".[screen]"`:

```python
from puppetking import Game

with Game.launch("MySave_1066_09_15", output="results", mouse_policy="shared") as game:
    game.shortcut("hud_culture")
    game.screen.wait_for_text("Culture", zone=(0, 0, 960, 120))
    game.shortcut("close_window")
    with game.mouse.borrow("hover gold tooltip", max_duration=3.0) as loan:
        loan.hover(1318, 14)
        frame = game.screen.capture()
    print(game.screen.read(zone=(1100, 0, 1920, 500), image=frame))
```

- **OCR language**: `ocr_language="auto"` (default) reads the game language from `pdx_settings.txt` and falls back to `"en"`. You can also pass an explicit Windows OCR language tag (e.g. `"en"`, `"fr"`, `"de"`).
- **Mouse policies** (`mouse_policy`):
  - `"shared"` (default): waits for physical mouse inactivity, sounds a beep and 3-second warning (cancelable with the `Pause` key), freezes physical mouse input for at most `max_duration` seconds, then restores the cursor. The low-level hooks (`WH_MOUSE_LL` and `WH_KEYBOARD_LL`) are installed on the first `Mouse.borrow()` and stay active until `Game.close()` or `Mouse.close()`; outside a loan they block nothing and only track the last physical mouse timestamp and the `Pause` key.
  - `"autonomous"`: grants the loan immediately (for dedicated test machines) while keeping the safety timer and cursor restoration.
  - `"keyboard_only"`: refuses all mouse loans without installing any hooks.

## Limitations

- **Windows only**: relies on Win32 window messages, `SHGetKnownFolderPath`, Windows Graphics Capture, Windows OCR, and low-level hooks.
- **`-debug_mode` required**: Steam achievements are disabled while running through Puppet King.
- **Never use on Ironman or multiplayer**: Ironman/binary saves are rejected before launch because console commands are disabled in Ironman.
- **Experimental UI layer**: screen capture and OCR require a non-minimized game window and the `[screen]` extra.

## Measured Game Facts

All assumptions about CK3 behavior (command-line flags, `debug.log` lines, background window messages, capture borders, and OCR worker isolation) are documented with the tested game version (**CK3 1.21.1.1**) in [`docs/measured-facts.md`](docs/measured-facts.md).

## Related Projects

Puppet King complements existing CK3 modding tools:

- **[pdx-test-runner](https://github.com/kaiser-chris/pdx-test-runner)** (Go, MIT): runs scripted game tests headlessly without console sessions, save management, or screen capture.
- **[ck3-tiger](https://github.com/amtep/tiger)**: validates mod files statically without launching the game.

Puppet King covers the live-session layer: loading a real save, driving console commands, advancing time, collecting saves, and optionally reading the UI.

## Acknowledgements

The code and documentation of Puppet King were written with the help of AI coding assistants: Claude (Anthropic) and Gemini (Google). Every change is reviewed and tested before it is merged. No generative AI was used to create images, sounds or any other media: the project ships none.

## License

[MIT](LICENSE)
