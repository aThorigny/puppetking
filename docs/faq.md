# Frequently Asked Questions

See also the [Documentation Index](README.md).

## Can I test my mod without writing Python?

Yes. `python -m puppetking init` writes a first test for your mod. You can also describe the test yourself in a small text file. Run it with `python -m puppetking run my_test.ck3test.toml`: see [Testing a Mod Without Writing Code](scenarios.md). To only look for errors while your mod loads, `python -m puppetking errors --mod mod/my_mod.mod` is enough: see [Showing Only the New Errors](mods.md#showing-only-the-new-errors). You still need Python installed: [Getting Started](getting-started.md) shows how, step by step.

## Does Puppet King work with Ironman saves?

**No.** Crusader Kings III disables the debug console in Ironman. Before starting CK3, `Game.launch()` reads the save kind in the file header and refuses kind `03` (Ironman, `[T]` CK3 1.21.1.1, one case measured) with `PilotError`.

## Why is my save refused?

`python -m puppetking saves` lists your saves and says which ones can start a test. Two different errors can refuse a save:

- **Refused by `Game.launch()` (`PilotError`):** the save is an Ironman save (kind `03`), or has an unmeasured header kind. Use a non-Ironman save instead.
- **Refused by `Save.open()` (`SaveFormatError`):** the save is in Paradox binary format, which includes the yearly autosave of a normal game run without `-debug_mode` (kind `01`, `[T]` CK3 1.21.1.1, one case measured). `Game.launch()` accepts kind `01` saves, even though `Save.open()` cannot read them.

See [Which Saves Work](saves.md#which-saves-work) for the full table and how to get a readable save.

## Can I use Puppet King in multiplayer?

**No.** Puppet King is designed strictly for single-player testing, mechanics experiments, and mod development in `-debug_mode`.

## Does Puppet King affect Steam achievements?

Puppet King always launches CK3 with `-debug_mode`, which **disables Steam achievements** during automated sessions. When the session ends, `Guardian` restores your original saves and settings files so your normal manual sessions are unaffected.

## Will automated saves clutter my save list or sync to Steam Cloud?

**No.** `Game.launch()` enforces two protections:

- It refuses any `output` directory located inside your `save games` folder.
- On exit, `Guardian` moves every save created during the run out of `save games` into `output`, and restores backed-up player files (`autosave*.ck3`, `last_save.ck3`, `continue_game.json`, `pdx_settings.txt`, `dlc_load.json`, `console_history.txt`).

See [Save Safety and Crash Recovery](safety.md) for full details.

## Are macOS or Linux supported?

**No, Windows only.** Puppet King relies on Windows-specific APIs:

- Win32 window messages (`PostMessageW`) for background console input and shortcuts,
- Windows Known Folders (`SHGetKnownFolderPath`) and the Steam Windows registry key for path discovery,
- `tasklist` / `taskkill` for process checks and shutdown,
- Windows Graphics Capture, Windows OCR (`winocr`), and low-level input hooks (`WH_MOUSE_LL`, `WH_KEYBOARD_LL`) for the optional UI layer.

## Can I test mods with Puppet King?

Yes: pass mod descriptor paths to `Game.launch(..., mods=("mod/my_mod.mod",))`. Before launch, Puppet King writes `enabled_mods` into `dlc_load.json` while keeping your existing `disabled_dlcs`, and `Guardian` restores your original `dlc_load.json` on exit.

Mod loading via `dlc_load.json` was measured in game (`[T]` CK3 1.21.1.1): pass the descriptor as `mod/<name>.mod`, and Puppet King checks in `debug.log` that each mod is loaded. See [Testing a Mod](mods.md).

## What happens when Crusader Kings III updates?

Puppet King relies on concrete CK3 behaviors (launch flags, `logs/debug.log` markers, console key handling, `game/gui/shortcuts.shortcuts`, capture margins), all documented with the version they were measured on (**CK3 1.21.1.1** or **1.21.2**) in [Measured Game Facts](measured-facts.md). The in-game test suite was last run on CK3 1.21.2.

On any other version, Puppet King still launches the game. `python -m puppetking doctor`, the first lines of a pytest run with `--run-game`, and `pilot_log.txt` then say that this version was never measured, and give the command that checks it, `python -m puppetking selfcheck --save NAME`: see [Check that everything works in the game](setup-checks.md#check-that-everything-works-in-the-game).

To tell a broken Puppet King from a broken mod after an update, follow [When Crusader Kings III Updates](game-updates.md): it also says what to keep **before** the update.

If a CK3 patch changes any of those behaviors and breaks Puppet King, please open a [Game update compatibility](https://github.com/aThorigny/puppetking/issues/new?template=game_update.yml) issue with the new CK3 version, what broke, and the output of `python -m puppetking selfcheck --save NAME` and `python -m puppetking doctor`.

## Why does the game stay on its main menu?

The game started but did not load your save. It can also begin to load it, then go back to its main menu. `Game.launch()` notices it after about one minute on the main menu, or more on a slow computer, closes the game, and raises `PilotError` with what the game wrote about it. If the save needs DLCs that the game did not find, the message names them. The usual fix:

1. Start Steam and sign in with the account that owns the DLCs. Puppet King starts `ck3.exe` directly, so it does not open Steam for you.
2. Check that the DLCs are installed and enabled in the CK3 launcher.
3. Run your script again.

If the message says that the logs do not tell why, load the save by hand in CK3 to see the message of the game.

## What should I do if CK3 or my Python script crashes?

Close Crusader Kings III. If only your script was stopped, a second process puts your files back by itself a few seconds later, and `pilot_log.txt` in the output folder says so: see [When Python Is Killed](safety.md#when-python-is-killed).

If that process was stopped too, or the computer was, your original files remain backed up in `<output>/_guardian_backup/`, and Puppet King will refuse to start a new run on the same CK3 user folder, even with another `output` directory, until the backup is restored (see [Files Left by an Earlier Run](safety.md#files-left-by-an-earlier-run)).

1. Make sure that Crusader Kings III is closed.
2. Run `python -m puppetking restore "<output>"` to see what would be put back, then the same command with `--apply`. See [Save Safety and Crash Recovery](safety.md#recovery-after-a-crash-or-interrupted-script).

## How do I report a problem?

Prepare one file with everything that helps, from the output folder of the run:

```bash
python -m puppetking support-file puppetking-results/my_mod
```

It writes `puppetking-support.zip` in the current folder, and never replaces a file. **Nothing is sent**: the command shows what the zip holds, and you decide whether to attach it to a [bug report](https://github.com/aThorigny/puppetking/issues/new/choose).

| In the zip | What it is |
|---|---|
| `doctor.txt` | The output of `python -m puppetking doctor`. |
| `pilot_log.txt`, `report.md`, `results.json` | What the run wrote in its folder. |
| `error.log`, `debug.log` | The logs of the game; only the last 2000 lines of `debug.log`, and without the middle of `error.log` when it is huge. |
| `mods.txt` | The mods that the game listed as enabled. |
| `contents.txt` | The list of these files, and of those that were not found. |

Your Windows user name, the name of the computer, your folders, webhook addresses, e-mail addresses and Steam ids are replaced with labels such as `<user>` in every file. No save and no image is included. **Open the zip and read the files before you share it**: Puppet King cannot recognise other personal text, such as your real name in the name of a save.

Run it soon after the problem: the game replaces its logs each time it starts. When they come from a later game, the command says so. If the run used another CK3 user folder, add `--user-dir FOLDER`. While the run is still going on, the command refuses.
