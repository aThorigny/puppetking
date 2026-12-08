# Frequently Asked Questions

See also the [Documentation Index](README.md).

## Does Puppet King work with Ironman saves?

**No.** Puppet King refuses to launch Ironman or binary saves before starting CK3. Crusader Kings III disables debug console commands in Ironman, so `Game.launch()` inspects the save header with `save_date()` for a plaintext `meta_date=` line and raises `PilotError` if it is missing.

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

Note that mod loading via `dlc_load.json` is currently marked `[?]` in [Measured Game Facts](measured-facts.md): it is covered by offline unit tests, and live in-game feedback with real mods is welcome in [GitHub Discussions](https://github.com/aThorigny/puppetking/discussions) or [Issues](https://github.com/aThorigny/puppetking/issues).

## What happens when Crusader Kings III updates?

Puppet King relies on concrete CK3 behaviors (launch flags, `logs/debug.log` markers, console key handling, `game/gui/shortcuts.shortcuts`, capture margins), all documented with the tested version (**CK3 1.21.1.1**) in [Measured Game Facts](measured-facts.md).

If a CK3 patch changes any of those behaviors and breaks Puppet King, please open a [Game update compatibility](https://github.com/aThorigny/puppetking/issues/new?template=game_update.yml) issue with the new CK3 version, what broke, and the output of `python -m puppetking doctor`.

## What should I do if CK3 or my Python script crashes?

Your original files remain backed up in `<output>/_guardian_backup/`, and Puppet King will refuse to start a new run targeting the same `output` directory until the backup is restored.

1. Close Crusader Kings III completely.
2. Restore your files with `Guardian.resume(...)` as shown in [Save Safety and Crash Recovery](safety.md#recovery-after-a-crash-or-interrupted-script).
3. Check that `report.anomalies` is empty, then delete `<output>/_guardian_backup/`.
