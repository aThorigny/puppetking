# Getting Started

This guide walks through installing Puppet King, verifying your environment with `doctor`, running your first automated session, and finding the files it produces.

## Prerequisites

- **Windows** (Win32 window messages, Windows Known Folders, optional Windows Graphics Capture and Windows OCR).
- **Python 3.11 or newer**.
- **Crusader Kings III** installed locally.
- At least one **non-Ironman save** (`.ck3` file) in your CK3 `save games` folder (see [Which Saves Work](#which-saves-work)).

## 1. Install Puppet King

Install Puppet King from PyPI:

```bash
pip install puppetking
```

The core package (`Game`, `Guardian`, `Mouse`, named shortcuts, and `doctor`) has zero third-party dependencies.

If you also want the experimental screen capture and Windows OCR layer (`Screen`), install the `[screen]` extra (`pillow`, `numpy`, `windows-capture`, `winocr`):

```bash
pip install "puppetking[screen]"
```

Two more extras exist: `[pytest]` for tests in Python (see [Testing a Mod with pytest](pytest.md)) and `[mcp]` for the experimental [MCP server](mcp.md). They can be combined: `pip install "puppetking[pytest,screen]"`.

## 2. Check Your Environment with `doctor`

Run the built-in diagnostic command without launching CK3:

```bash
python -m puppetking doctor
```

`doctor` checks and reports:

- **`ck3.exe`**: discovered via `CK3_EXE`, Steam's registry entry (`HKCU\Software\Valve\Steam`) and `libraryfolders.vdf`, or the default Steam install path.
- **CK3 version**: version of the installed game, with a notice when Puppet King was never measured on it (see [Frequently Asked Questions](faq.md#what-happens-when-crusader-kings-iii-updates)), or `unknown` when it cannot be read.
- **CK3 user directory**: discovered via Windows `SHGetKnownFolderPath` (`Documents\Paradox Interactive\Crusader Kings III`), or `CK3_USER_DIR` when it is set. A notice says when `CK3_USER_DIR` names another folder than the one the game uses by default.
- **`saves`**: how many of your saves can start a test (see [List your saves](#list-your-saves)).
- **`shortcuts.shortcuts`**: checked at `<ck3_dir>\game\gui\shortcuts.shortcuts` for `game.shortcut(...)`.
- **`ck3.exe running`**: whether an instance of CK3 is currently open.
- **Files to put back**: runs that were stopped before they restored your files, with the command that does it (see [Files Left by an Earlier Run](safety.md#files-left-by-an-earlier-run)). A new run is refused until then.
- **Keyboard layout**: active Windows keyboard layout KLID (`GetKeyboardLayoutNameW`).
- **Optional `[screen]` packages**: installation status and version of `pillow`, `numpy`, `windows-capture`, and `winocr`.
- **Environment versions**: Puppet King, Python, and Windows versions.

`doctor` exits with code `0` when both `ck3.exe` and the user directory exist (even if optional `[screen]` dependencies are absent), and `1` otherwise.

If `ck3.exe` shows `[MISSING]`, set `CK3_EXE` before running your script:

```powershell
$env:CK3_EXE = "D:\SteamLibrary\steamapps\common\Crusader Kings III\binaries\ck3.exe"
python -m puppetking doctor
```

If the user directory shows `[MISSING]`, start the game once: it creates the folder. To use another folder, for example for tests, give it to the launch itself: `Game.launch(..., user_dir="C:/ck3-test/user")`, `--user-dir` for the `run`, `record`, `selfcheck`, and `mcp` commands, or `--ck3-user-dir` with pytest. See [Running Tests on a Separate Copy of the Game](safety.md#running-tests-on-a-separate-copy-of-the-game).

### Check that everything works in the game

`doctor` never starts the game. To check that Puppet King really works with your version of the game, for example after an update of Crusader Kings III, close the game and run:

```bash
python -m puppetking selfcheck --save "MySave_1180_03_02"
```

Use a throwaway, non-Ironman save with a played character (see [Which Saves Work](#which-saves-work)). `selfcheck` launches the game once, tries each step below, closes the game, and puts your files back. Allow several minutes, and leave the computer alone until the end. Add `--user-dir FOLDER` for [a separate copy of the game](safety.md#running-tests-on-a-separate-copy-of-the-game), and `--console-scancode CODE` if [your console key](keyboard.md#3-console-toggle-key-console_scancode-t) is not the usual one.

| Step | What it checks |
|---|---|
| launch the game and load the save | The game starts and reaches the map. |
| send a command | The console confirms `tick_day 1`. |
| read its reply | The reply is the expected one. |
| read the date | The game is one day after the date of the save. |
| advance time | 30 days, with the date read at the end. |
| save and read the save back | The new save can be opened and has the right date. |
| ask the running game | One true and one false condition get the right answers. |
| send a shortcut | The shortcut `zoom_out` exists and is sent. What it does on the map is not checked. |
| capture the window | The image is not empty or a single colour. Needs the `[screen]` extra. |
| read text on the screen | At least one line of text is read. Needs the `[screen]` extra. |
| reload the save | The game is back on the date of the save. Needs the `[screen]` extra and the game in English. **The only step that borrows the mouse**: `--no-mouse` skips it. |
| close the game | The game closes and the backup is no longer needed. |
| player files | Your saves and settings are identical to before the launch. |

Each step is `passed`, `failed`, or `not tried`, with the reason. A failed step does not stop the next ones, unless they need it. The exit code is `1` when a step failed, `0` otherwise (steps that were not tried because an extra is missing or because of an option do not count as failures), and `130` after Ctrl+C. It is `2` when an option or the user folder is refused: nothing was launched.

The result starts with your versions of Puppet King, the game, Windows and Python, and replaces your folders with names such as `<output>`, so you can paste it into a bug report. It can still show the names of your saves. The save, the capture and `pilot_log.txt` go to `puppetking-results/selfcheck`, or to the folder given with `--output`: look at them before you share them.

## Which Saves Work

Crusader Kings III writes saves in several formats, marked by a two-character **kind** in the file header (`[T]` CK3 1.21.1.1; see [Measured Game Facts](measured-facts.md#save-files-t)). `Game.launch()` accepts normal non-Ironman saves, including binary autosaves, while `Save.open()` only reads plain-text saves. Any kind not listed here is refused at launch:

| Save | Kind | `Game.launch` | `Save.open` |
|---|---|---|---|
| Written by `game.save()` or the console `save <name>` with `-debug_mode` (`[T]` CK3 1.21.1.1) | `00` (plain text) | Yes | Yes |
| Pause menu **Save Game**, with or without `-debug_mode` (`[T]` CK3 1.21.1.1) | `02` (text in a zip) | Yes | Yes |
| Yearly autosave from a game run without `-debug_mode` (`[T]` CK3 1.21.1.1, one case measured) | `01` (binary) | Yes | No |
| Ironman (`[T]` CK3 1.21.1.1, one case measured) | `03` (binary in a zip) | No | No |

Saves written by `game.save()` are always readable (`[T]` CK3 1.21.1.1).

### List your saves

You do not have to know the kind of your saves. This command lists them, newest first, and says which ones can start a test:

```bash
python -m puppetking saves
```

```text
Saves in C:\Users\you\Documents\Paradox Interactive\Crusader Kings III\save games, newest first:

  2026-12-23 18:40  usable                             MySave_1180_03_02
  2026-12-23 18:12  usable, not readable by Save.open  autosave
  2026-12-20 21:05  refused                            my_ironman_game
      Ironman save (kind 03, compressed binary): the game does not allow console commands in Ironman; make a save from a non-Ironman game

2 usable out of 3.
```

It uses the same check as `Game.launch()`, reads only the start of each file, changes nothing, and also works while the game is open. It shows the 20 newest saves: `--all` shows the rest. `--user-dir FOLDER` looks in another CK3 user folder. Saves in subfolders of `save games`, and saves kept only in Steam Cloud, are not listed. A save kept only in OneDrive is listed as `not downloaded`: looking at it would download it. The exit code is `1` when there is no save at all.

### How to get a readable save

If you only have a binary autosave (kind `01`), you can turn it into a readable save in two ways (`[T]` CK3 1.21.1.1, one case measured, with the autosave loaded in `-debug_mode`):

1. **In the game:** load the save, open the pause menu, and click **Save Game**. This writes a readable kind `02` save.
2. **With Puppet King:** launch the save with `Game.launch()` and call `game.save("name")`. This writes a readable kind `00` save in your `output` folder:

   ```python
   from puppetking import Game

   with Game.launch("autosave", output="results") as game:
       game.save("readable_save")
   ```

An Ironman save does not work with either `Game.launch()` or `Save.open()`, and Puppet King cannot convert it because the debug console is disabled in Ironman: start from a non-Ironman game instead.

## 3. Run Your First Script

`pip` does not install the example files. [Download the repository as a ZIP](https://github.com/aThorigny/puppetking/archive/refs/heads/main.zip), extract it, and open a terminal in the extracted folder (the one that holds `examples`): the commands below start from there.

1. **Close Crusader Kings III** if it is open. `Game.launch()` refuses to start a second instance so it never interferes with an active manual session.
2. **Pick a non-Ironman save** inside `<CK3 user directory>\save games\` (see [Which Saves Work](#which-saves-work)). `python -m puppetking saves` lists the names to use, **without** the `.ck3` extension (for example `MySave_1180_03_02`). Any in-game date works: the starter script advances time relative to the save date.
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

> **Keyboard note:** If your keyboard layout binds the CK3 debug console to a physical key other than the key to the left of `1` (`0x29`), pass `console_scancode=...` to `Game.launch()`, `--console-scancode` to the `run`, `record`, `selfcheck`, and `mcp` commands, or `--ck3-console-scancode` to pytest. See [Keyboard Handling](keyboard.md).

## 4. Where to Find the Produced Files

Everything written by the session is collected inside your `output` directory (for example `results/`):

- **`results/<name>.ck3`**: saves created with `game.save("<name>")` (and any other new saves written to `save games` during the run, moved out by `Guardian`). A file of the same name that no earlier run wrote is renamed to `<name>_kept1.ck3`, never overwritten.
- **`results/puppetking-saves.json`**: list of the saves written by your runs, so that running a script again can replace them.
- **`results/pilot_log.txt`**: timestamped log of operational events (version of the game, foreground restoration, OCR service restarts, and mouse loans).
- **`results/puppetking-files.jsonl`**: list of the files written by each run, used to recognise them when you [clean old runs](disk-space.md).
- **`results/captures/`**: failure screenshots saved automatically if `game.screen.wait_for_text(...)` times out (when using `[screen]`).
- **`results/_guardian_backup/`**: temporary backup directory removed automatically when `game.close()` finishes cleanly with `game.report.anomalies == []`. If a script is killed mid-run, a second process restores your files once you quit the game; if it could not, this folder stays intact for manual recovery (see [Save Safety and Crash Recovery](safety.md)).

## 5. Test an Effect File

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

## Next Steps

Pick what you want to do next:

- Browse all runnable examples in [`examples/README.md`](../examples/README.md).
- Get a first test for your mod, without code: `python -m puppetking init`, see [Testing a Mod Without Writing Code](scenarios.md).
- Write tests in Python, with a report: [Testing a Mod with pytest](pytest.md).
- See the errors your mod adds, or find which mod crashes the game: [Testing a Mod](mods.md).
- Check what is in a save: [Reading and Checking Saves](saves.md).
- Find out why an event does not fire: [Asking the Running Game](live-questions.md).
- Get a first test from the commands you type in the game (experimental): [Recording a Test](recording.md).
- Read the full [API Reference](api.md).
- Review [Save Safety and Crash Recovery](safety.md) and [Keyboard Handling](keyboard.md).
- Check [Frequently Asked Questions](faq.md) for Ironman, mods, Steam Cloud, and game updates.
