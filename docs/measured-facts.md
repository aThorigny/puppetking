# Measured Game Facts

Every behavior Puppet King relies on is grounded either in a verified game file `[V]` or in an in-game measurement `[T]`. Unverified assumptions are marked `[?]` and listed explicitly below.

**Measured environment:** Crusader Kings III **1.21.1.1**, Windows 11 build 26300 (December 2026).

The `[T]` measurements below were first made with the tool Puppet King was extracted from. On 12 December 2026 this package itself was run in the real game: the in-game test suite (`tests/test_game_live.py`, through the pytest plugin) passed 10 out of 10 on CK3 1.21.1.1 and Windows 11 build 26300, covering launch, `run`, `response`, `advance`, `advance_to`, the same command twice, `save` with its date check, `shortcut("zoom_out")`, one capture and one OCR read, the sample `run/` file, and `close` ([#29](https://github.com/aThorigny/puppetking/issues/29)). On 13 December 2026, further measurements were made on a separate copy of the game with its own user directory (CK3 1.21.1.1, Windows 11, new non-Ironman game started on `1066.9.15`).

## Launch, Console, Time, and Saves `[T]`

- **`-loadsave=<name>`** (without `.ck3`) loads the specified save directly without navigating the main menu.
- **`-disable_ai`** disables AI at startup: running the toggle command `AI.Enabled` replies `Enabled` on the first call when `-disable_ai` was passed, and `Disabled` without it (measured on a save made with an older game version, [#29](https://github.com/aThorigny/puppetking/issues/29); in the 13 December 2026 session the first `AI.Enabled` after `-disable_ai` wrote no line in `debug.log` within 60 s, see below).
- **`--run_console_action="<cmd>"`** runs on the main menu before any save is loaded and then exits the game, so it cannot be used for in-game test runs.
- **`-userdir=<folder>/`** (with a trailing slash) changes the game's user directory so saves, settings, logs, and mods are stored in `<folder>` (CK3 1.21.1.1, Windows 11).
- **`userdir.txt`**: a `userdir.txt` file placed next to `ck3.exe` or at the game root directory is ignored by the game (CK3 1.21.1.1, Windows 11).
- **`-skip -bookmark=<bookmark> -play=<title>`**: starts a new game directly without going through the main menu (CK3 1.21.1.1, Windows 11).
- **`logs/debug.log`** is recreated at launch. The line `Setting idler 'In Game'` signals that the save is loaded and the game UI is active.
- **Background keystrokes**: `WM_KEYDOWN` / `WM_KEYUP` and `WM_CHAR` messages posted to the CK3 window are processed even when another window is in the foreground.
- **Console key side effect**: toggling the console open also types the key's character into the console input field. Puppet King clears the input line with Backspace before typing each command.
- **Console replies**: `debug.log` logs the reply on the line after `Running console command: <cmd>`, as `console_success: <reply>` (for example `console_success: Game ticked 1 days.` after `tick_day 1`, and `console_success: Enabled` after `AI.Enabled` on another save). `Game.response` returns the text after `]: ` without the `console_success: ` prefix; any other reply line is returned as it is. For `tick_day <n>`, `console_success: Game ticked <n> days.` is written in the same second as `Running console command: tick_day <n>`, before the days pass, so it is not a completion signal (14 December 2026).
- **Commands without a `debug.log` line**: in the 13 December 2026 session, neither a first nor a second `AI.Enabled`, nor `effect <scripted effect> = yes`, wrote a `Running console command:` line in `debug.log` within 60 s, so `Game.response` cannot read their reply there; `tick_day` did write it in the same session. `Game.run` could not confirm the second `AI.Enabled` (`PilotError` after 60 s), and a `tick_day 3` sent right after the two toggles ran without a crash (AI state not checked).
- **`console_history.txt`** is flushed immediately after each new command, whereas `debug.log` is buffered in batches (output from a command typed while paused may flush later).
- **Repeated commands**: if a command is identical to the last entry in `console_history.txt`, the game does not rewrite `console_history.txt`, but it still executes the command and writes one `Running console command: <cmd>` line to `debug.log` for each repetition (3 identical `tick_day 1` commands gave 3 lines in `debug.log` and a single line in `console_history.txt`, each confirmed in about 6 s; re-measured with this package: a repeated `tick_day 1` was confirmed in about 6 s). `Game.run` no longer relies on this: it sends a different command first (a separator), so the repeated command is rewritten to `console_history.txt`; the per-repetition `debug.log` line is still what `Game.response` counts.
- **`tick_day <n>`** advances `n` days while keeping the game paused (~30 days/second in earlier runs; ~50 days/second for `tick_day 300` in early game with `-disable_ai`, 14 December 2026). Measured intervals: `tick_day 30` moved `1066.9.15` to `1066.10.15`, and `tick_day 78` moved `1066.10.15` to `1067.1.1` (`meta_date=1067.1.1`). The next console command does **not** reliably wait for a long advance to complete: after `tick_day 528` was confirmed in `console_history.txt`, a `save` sent right away was written with `meta_date=1067.7.9` while the advance was still running (the next save, two days later, was on the expected date). Nor is the console reply a completion signal: `console_success: Game ticked <n> days.` is logged immediately before the days elapse. The base game does not log the in-game date on its own, but running `effect debug_log_date = yes` in the console writes `[hh:mm:ss][D][effectimpl.cpp:973]: DATE: yes - <date>` to `debug.log` (with no `Running console command:` line, like other `effect` commands). During `tick_day 300` from `1066.9.15` (14 December 2026, `-disable_ai`), `DATE` lines with in-progress dates (`1067.1.21` at +2 s, `1067.2.27` at +3 s) appeared before any probe was confirmed (their origin is not known `[?]`); the first probe, confirmed about 6 s after `tick_day`, reported the final date `1067.7.12`, and later probes repeated it; a save written afterwards had `meta_date=1067.7.12`. Both `effect debug_log_date = yes` and `effect debug_log_date=yes` wrote a `DATE` line. Short advances (`tick_day 10`) finished before the next command was confirmed (6–7 s per command); eleven `tick_day 10` commands gave a save on the exact expected date. `Game.advance` uses `effect debug_log_date = yes` to wait for advances longer than 10 days to finish, and skips probing for 10 days or fewer.
- **No leap years**: CK3 has no 29 February. From `1066.9.17`, `tick_day 528` then `tick_day 2` (530 days, counted with 28-day Februaries) ended on `1068.3.1` (1068 is divisible by 4), read from the save `meta_date`. So `dates.py` (365-day years) matches the game.
- **`run <file>`** reads effect files from `<CK3 user directory>\run\` and applies them to the played character: the sample `examples/run/puppetking_sample.txt` raised the played character's gold from 59 to 159. A file saved without a UTF-8 BOM still runs, and the console replies `File 'run/<file>' should be in utf8-bom encoding (will try to use it anyways)`.
- **`save <name>`** writes `save games/<name>.ck3` without touching `autosave*.ck3`.
- **Clean window close**: sending `WM_CLOSE` opens an in-game "Quit Game" confirmation dialog that posted messages do not click. Puppet King therefore terminates the process after the last save is written and moved, then restores player files with the guardian.
- **Foreground restoration (`background=True`)**: restoring the user's previous foreground window once loading finishes keeps focus on the user's window (measured across 5 consecutive launches, and again with this package after launch and after `close`).

## Keyboard Shortcuts `[T]`

- **Function keys & Escape**: `F1`, `F2`, `F9`, and `ESCAPE` work in the background via `WM_KEYDOWN` / `WM_KEYUP`.
- **Alt combinations**: `alt+t` and `alt+r` work via `WM_SYSKEYDOWN` (bit 29 set) on Alt then the key, `WM_SYSKEYUP` on the key, and `WM_KEYUP` on Alt.
- **Ctrl combinations**: `ctrl+G` works via `WM_KEYDOWN` / `WM_KEYUP`.
- **Shift combinations**: `Shift` is ignored by the game when posted to a background window, so combinations containing `shift` are rejected.
- **Letter keys**: posting the letter's virtual key code works on AZERTY (`X`, `Z`, `q`).
- **Extended keys**: `PAGE_UP` and `PAGE_DOWN` require bit 24 set in `lParam`.

## Screen Capture, OCR, and Mouse Loans `[T]`

- **Window capture borders**: Windows Graphics Capture of a 1920x1080 windowed CK3 frame returns a 1922x1112 image (1 px left/right/bottom border, 31 px title bar); the client area begins at `(1, 31)`. All zones in the public API use client coordinates.
- **Out-of-process OCR worker**: reusing a single `asyncio` event loop avoids the abrupt exit observed when creating a new `asyncio.run()` loop per call. Even with one loop, `winocr` experienced native access violations in-game (2 out of 3 runs). OCR therefore runs in an isolated subprocess (`ocr_service.py`), restarted once on crash and logged to `pilot_log.txt`.
- **Cursor position**: CK3 reads clicks and hovers from the real OS cursor position even when running in the background; posted mouse messages only wake the UI.
- **Physical mouse freeze**: a `WH_MOUSE_LL` hook returning `1` for events without `LLMHF_INJECTED` freezes physical mouse input (3,285 physical events blocked in 10 s), while `SetCursorPos` and posted clicks still reach the game.
- **OCR worker after a mouse loan**: the out-of-process OCR worker stays healthy after low-level mouse loans (40 out of 40 OCR reads succeeded after two mouse loans, with no worker restart).
- **Idle tracking**: `GetLastInputInfo` counts simulated gestures from the pilot, so `"shared"` mode tracks real user inactivity using the timestamp of the last physical event seen by the low-level hook.

## Mods and Error Log `[T]`

- **Local mod activation (`dlc_load.json`)**: a local mod is enabled by `dlc_load.json` = `{"enabled_mods": ["mod/<name>.mod"], "disabled_dlcs": []}`, with `<name>.mod` (containing `path="<absolute folder of the mod>"`) in the `mod` folder of the user directory.
- **Mod loading in `debug.log`**: `debug.log` then contains the line `<Mod name>|mod/<name>.mod|Enabled` near its start and `Mounted Data: <mod folder>`.
- **Script errors in `logs/error.log`**: `logs/error.log` is recreated at each launch. A script error of the mod is written there while the game loads (about 20 s after the mod is mounted), for example `Error: "Unknown effect: ..., near line: 2" in file: "common/scripted_effects/<file>.txt" near line: 2`; running the broken effect later from the console adds nothing.
- **Headless mod check (`-nographics -shutdown_after_history`)**: launching with `-nographics -shutdown_after_history` and the same mod loads, writes the same `error.log` line, and exits by itself with code `0` in 36 s.

## Game Configuration Files `[V]`

- **`game/gui/shortcuts.shortcuts`**: defines named shortcuts as `name = "combo"` lines with `#` comments.
- **`pdx_settings.txt`**: stores the game language inside the `"System"` block as:

```text
"System"={
	"language"={
		version=0
		value="l_french"
	}
}
```

## Not Yet Measured `[?]`

The following behaviors are plausible or partially inferred, and remain to be measured in-game on a live session:

- `[?]` **QWERTY letter shortcuts**: virtual key codes for letter shortcuts were measured on AZERTY; QWERTY follows the same Win32 rule but has not yet been measured in-game.
- `[?]` **`run` with a missing file**: the console reply when the file named by `run <file>` does not exist in `<CK3 user directory>\run\` remains to be measured.
- `[?]` **Reloading a save in a running game**: the console commands `ReloadSave`, `load_game <save>`, `loadsave <save>`, and `reload save` were tried in-game and none started loading (no loading line in `debug.log` within 30 s, the game kept running) `[T]`; reloading through the load menu remains to be measured.
- `[?]` **`-userdir=<folder>` without a trailing slash**: whether `-userdir=<folder>` works without a trailing `/` has not yet been measured in-game.

## See Also

- [Documentation Index](README.md)
- [API Reference](api.md)
- [Keyboard Handling](keyboard.md)
- [Contributing (Game Facts Rule)](../CONTRIBUTING.md#game-facts-rule)
