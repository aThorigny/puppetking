# Checking Your Setup

Two commands say whether Puppet King can work on your computer: `doctor` looks at it without starting the game, and `selfcheck` tries every part of Puppet King in the real game.

See also [Getting Started](getting-started.md) and the [Documentation Index](README.md).

## Check Your Environment with `doctor`

Run the built-in diagnostic command without launching CK3:

```bash
python -m puppetking doctor
```

`doctor` checks and reports:

- **`ck3.exe`**: discovered via `CK3_EXE`, Steam's registry entry (`HKCU\Software\Valve\Steam`) and `libraryfolders.vdf`, or the default Steam install path.
- **CK3 version**: version of the installed game, with a notice when Puppet King was never measured on it (see [Frequently Asked Questions](faq.md#what-happens-when-crusader-kings-iii-updates)), or `unknown` when it cannot be read.
- **CK3 user directory**: discovered via Windows `SHGetKnownFolderPath` (`Documents\Paradox Interactive\Crusader Kings III`), or `CK3_USER_DIR` when it is set. A notice says when `CK3_USER_DIR` names another folder than the one the game uses by default.
- **`saves`**: how many of your saves can start a test (see [List your saves](saves.md#list-your-saves)).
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

If the user directory shows `[MISSING]`, start the game once: it creates the folder. To use another folder, for example for tests, give it to the launch itself: `Game.launch(..., user_dir="C:/ck3-test/user")`, `--user-dir` for the `run`, `record`, `selfcheck`, `try-events`, and `mcp` commands, or `--ck3-user-dir` with pytest. See [Running Tests on a Separate Copy of the Game](safety.md#running-tests-on-a-separate-copy-of-the-game).

## Check that everything works in the game

`doctor` never starts the game. To check that Puppet King really works with your version of the game, for example after an update of Crusader Kings III, close the game and run:

```bash
python -m puppetking selfcheck --save "MySave_1180_03_02"
```

Use a throwaway, non-Ironman save with a played character (see [Which Saves Work](saves.md#which-saves-work)). `selfcheck` launches the game once, tries each step below, closes the game, and puts your files back. Allow several minutes, and leave the computer alone until the end. Add `--user-dir FOLDER` for [a separate copy of the game](safety.md#running-tests-on-a-separate-copy-of-the-game), and `--console-scancode CODE` if [your console key](keyboard.md#3-console-toggle-key-console_scancode-t) is not the usual one.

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

## See Also

- [Getting Started: When It Does Not Work](getting-started.md#when-it-does-not-work)
- [When Crusader Kings III Updates](game-updates.md)
- [Documentation Index](README.md)
