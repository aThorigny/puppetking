# Measured Game Facts

Every behavior Puppet King relies on is grounded either in a verified game file `[V]` or in an in-game measurement `[T]`. Unverified assumptions are marked `[?]` and listed explicitly below.

**Measured environment:** Crusader Kings III **1.21.1.1**, Windows 11 build 26300 (December 2026).

The `[T]` measurements below were first made with the tool Puppet King was extracted from. On 12 December 2026 this package itself was run in the real game: the in-game test suite (`tests/test_game_live.py`, through the pytest plugin) passed 10 out of 10 on CK3 1.21.1.1 and Windows 11 build 26300, covering launch, `run`, `response`, `advance`, `advance_to`, the same command twice, `save` with its date check, `shortcut("zoom_out")`, one capture and one OCR read, the sample `run/` file, and `close` ([#29](https://github.com/aThorigny/puppetking/issues/29)). On 13 December 2026, further measurements were made on a separate copy of the game with its own user directory (CK3 1.21.1.1, Windows 11, new non-Ironman game started on `1066.9.15`).

## Launch, Console, Time, and Saves `[T]`

- **`-loadsave=<name>`** (without `.ck3`) loads the specified save directly without navigating the main menu.
- **Reloading a save in a running game**: the console commands `ReloadSave`, `load_game <save>`, `loadsave <save>`, and `reload save` start no loading (no loading line in `debug.log` within 30 s, the game kept running; 13 December 2026). The pause menu does (14 December 2026, new non-Ironman game, CK3 1.21.1.1, one run with `-disable_ai`): `Escape`, then the mouse on **Load Game**, the save entry, and **Load**. `debug.log` then writes `Setting idler 'Load Save'` about 4 s after the click on **Load**, then `Setting idler 'In Game'` about 3.5 s later, the same end marker as a launch. The game came back paused on the saved date (`1066.9.15` after two days had been advanced) and `tick_day 1` worked right after. The menu has no keyboard path known so far, so this needs a mouse loan. Once, right after `advance()` (15 December 2026, CK3 1.21.1.1, Windows 11), the first `Escape` did not open the pause menu (the paused map stayed on screen, no console visible) and a second `Escape` did; in the next run the first `Escape` worked both times, so the cause is not known `[?]`. Scrolling the save list with `WM_MOUSEWHEEL` posted to the game window works `[T]` (15 December 2026, CK3 1.21.1.1, Windows 11, 1920×1080 fullscreen — the copy's `display_mode` was `fullscreen`, not windowed — English UI, separate copy of the game with its own user directory): with six entries visible, 3 notches moved the list down by 2 entries, the list stopped at its end, and −9 notches brought it back to the top. With the starting save off screen below 8 other saves, `reload()` scrolled twice, found the save, checked `Filename:` and loaded it in 43.4 s. Further measurements on 16 December 2026 (CK3 1.21.1.1, Windows 11, English UI, same separate copy with its own user directory): in both `fullscreen` and `borderless` display modes (1920×1080), the game window was a borderless popup covering the screen with a 1920×1080 borderless capture, `reload()` succeeded in about 36 s, and the pointer parked at `(w // 2, -16)` ended at the top edge of the screen `(960, 0)`, inside the client area over the top bar, with no tooltip seen. In a 1280×720 window, the capture after cropping was 1280×720 (the crop matched the client area); with the save below 8 others, `reload()` scrolled 3 times and loaded it in 44–46 s; the pointer parked on the title bar, but a map tooltip stayed open for at least 10 s, and posting `WM_MOUSELEAVE` closed it within 1 s (twice). On a failed `reload()` before **Load** (save name not in the list), in both fullscreen and windowed mode, cleanup took 2 `Escape` presses (load screen, then pause menu); with rapid captures over 3 runs, each menu was gone within 0.25 s of the press, so the 0.7 s wait has margin. On 18 December 2026 (CK3 1.21.1.1, Windows 11, English UI, throwaway save `pk_lab`, isolated user directory, pytest plugin with one `fresh_save` test), a full `reload()` took 72.25 s `[T]` when the save sat further down the list and needed 4 scroll loans (about 26 s for the scrolling phase and about 24 s of loading after clicking **Load**). Across the 7 mouse loans in total, each announced 3 s ahead, about 21 s went to loan notices. `reload()` returned about 24 s after the click on **Load**, while on 14 December `debug.log` reached `In Game` about 7.5 s after it, and 3 scroll loans on 16 December gave 44–46 s, so what makes this reload slower is not yet known `[?]`.
- **`-disable_ai`** disables AI at startup: running the toggle command `AI.Enabled` replies `Enabled` on the first call when `-disable_ai` was passed, and `Disabled` without it (measured on a save made with an older game version, [#29](https://github.com/aThorigny/puppetking/issues/29); re-measured on 14 December 2026 on a new game: `Enabled` after `-disable_ai`, `Disabled` without it; the line only becomes visible later, see below).
- **`--run_console_action="<cmd>"`** runs on the main menu before any save is loaded and then exits the game, so it cannot be used for in-game test runs.
- **`-userdir=<folder>/`** (with a trailing slash) changes the game's user directory so saves, settings, logs, and mods are stored in `<folder>` (CK3 1.21.1.1, Windows 11).
- **`userdir.txt`**: a `userdir.txt` file placed next to `ck3.exe` or at the game root directory is ignored by the game (CK3 1.21.1.1, Windows 11).
- **`-skip -bookmark=<bookmark> -play=<title>`**: starts a new game directly without going through the main menu (CK3 1.21.1.1, Windows 11).
- **`logs/debug.log`** is recreated at launch. The line `Setting idler 'In Game'` signals that the save is loaded and the game UI is active.
- **Background keystrokes**: `WM_KEYDOWN` / `WM_KEYUP` and `WM_CHAR` messages posted to the CK3 window are processed even when another window is in the foreground.
- **Console key side effect**: toggling the console open also types the key's character into the console input field. Puppet King clears the input line with Backspace before typing each command.
- **Console replies**: `debug.log` logs the reply on the line after `Running console command: <cmd>`, as `console_success: <reply>` (for example `console_success: Game ticked 1 days.` after `tick_day 1`, and `console_success: Enabled` after `AI.Enabled` on another save). `Game.response` returns the text after `]: ` without the `console_success: ` prefix; any other reply line is returned as it is. For `tick_day <n>`, `console_success: Game ticked <n> days.` is written in the same second as `Running console command: tick_day <n>`, before the days pass, so it is not a completion signal (14 December 2026).
- **Console lines held back in `debug.log`**: every console command measured writes its `Running console command: <cmd>` line and its reply to `debug.log`, but with the game paused the lines of `AI.Enabled`, `effect <effect>`, `run <file>`, and the reply of `save <name>` stay unwritten until something else writes to the file: they appeared as soon as the next console command was sent, and not after 45 s of waiting. A `tick_day <n>` line appeared on its own within 12 s, and an `effect debug_log_date = yes` probe made its own `Running console command:` line and every earlier held-back line appear within 2 s (its own `console_success` reply was itself held back until the next command). Measured on 14 December 2026 with and without `-disable_ai` (new non-Ironman game, `1066.9.15`): two `AI.Enabled` in a row replied `Enabled` then `Disabled` (`Disabled` then `Enabled` with AI on), and `tick_day 3` after them ran without a crash. This explains the 13 December 2026 observation that these commands wrote no line within 60 s: `Game.response` for such a command only finds its reply once a later command has been sent, so it sends one `effect debug_log_date = yes` probe when a line is still missing after 2 s.
- **Repeated `AI.Enabled` and `tick_day` with the AI enabled** (18 December 2026, CK3 1.21.1.1, Windows 11, throwaway save made with the current game version, launched with the AI enabled, no `-disable_ai`) `[T]`: three `tick_day 3` with no toggle sent were each confirmed (`Game ticked 3 days.`). `AI.Enabled` then replied `Disabled`, its reply found after 15.3 s once the probe released the held-back line; three more `tick_day 3` ran. A second, repeated `AI.Enabled` was confirmed by `Game.run` in 6.1 s and replied `Enabled`, and `tick_day 3` ran again. The same check with `observe`: the first replied `Going to observe mode`, the repeated one was confirmed by `Game.run` and replied `console_failure: Cannot leave observe mode without a character selected`, so `observe` is not a plain toggle. Across 10 `tick_day 3` (AI enabled, disabled, enabled again, observe mode) the game did not crash, and `debug.log` and `console_history.txt` showed every command. The `ACCESS_VIOLATION` crash after `tick_day 3` seen on 13 December 2026, on a save made with an older game version, did not come back.
- **`console_history.txt`** is flushed immediately after each new command, whereas `debug.log` is buffered (see above).
- **Repeated commands**: if a command is identical to the last entry in `console_history.txt`, the game does not rewrite `console_history.txt`, but it still executes the command and writes one `Running console command: <cmd>` line to `debug.log` for each repetition (3 identical `tick_day 1` commands gave 3 lines in `debug.log` and a single line in `console_history.txt`, each confirmed in about 6 s; re-measured with this package: a repeated `tick_day 1` was confirmed in about 6 s). `Game.run` no longer relies on this: it sends a different command first (a separator), so the repeated command is rewritten to `console_history.txt`; the per-repetition `debug.log` line is still what `Game.response` counts.
- **`tick_day <n>`** advances `n` days while keeping the game paused (~30 days/second in earlier runs; ~50 days/second for `tick_day 300` in early game with `-disable_ai`, 14 December 2026). Measured intervals: `tick_day 30` moved `1066.9.15` to `1066.10.15`, and `tick_day 78` moved `1066.10.15` to `1067.1.1` (`meta_date=1067.1.1`). The next console command does **not** reliably wait for a long advance to complete: after `tick_day 528` was confirmed in `console_history.txt`, a `save` sent right away was written with `meta_date=1067.7.9` while the advance was still running (the next save, two days later, was on the expected date). Nor is the console reply a completion signal: `console_success: Game ticked <n> days.` is logged immediately before the days elapse. The base game does not log the in-game date on its own, but running `effect debug_log_date = yes` in the console writes `[hh:mm:ss][D][effectimpl.cpp:973]: DATE: yes - <date>` to `debug.log` (its `Running console command:` line is written too). During `tick_day 300` from `1066.9.15` (14 December 2026, `-disable_ai`), `DATE` lines with in-progress dates (`1067.1.21` at +2 s, `1067.2.27` at +3 s) appeared before any probe was confirmed (their origin is not known `[?]`); the first probe, confirmed about 6 s after `tick_day`, reported the final date `1067.7.12`, and later probes repeated it; a save written afterwards had `meta_date=1067.7.12`. Both `effect debug_log_date = yes` and `effect debug_log_date=yes` wrote a `DATE` line. Short advances (`tick_day 10`) finished before the next command was confirmed (6–7 s per command); eleven `tick_day 10` commands gave a save on the exact expected date. `Game.advance` uses `effect debug_log_date = yes` to wait for advances longer than 10 days to finish, and skips probing for 10 days or fewer.
- **Pending player event stack silencing `debug.log`** (19 December 2026, CK3 1.21.1.1, Windows 11 build 26300, English UI, throwaway save, AI on, one case) `[T]`: after `tick_day 365` ended on a stack of pending player event windows, no console line reached `debug.log` for 15 minutes (neither commands nor `effect debug_log_date = yes` probes, even though each probe was confirmed in `console_history.txt`). Seen again on 20 December 2026 (same setup, fresh launch, AI on): `advance(1826)` from `1067.10.15` stopped writing console lines to `debug.log` after `1072.10.11` was read, on an "Echoes of History" event window with two options, and `Game.advance` raised its "debug.log stopped receiving console lines" error after 97 s of silence (179 s in all); `advance(365)` just before reached its target in 20 s with no false alarm. That time, `observe` did not close the window (it did on 19 December).
- **`tick_day 1826` with the console left open** (19 December 2026, CK3 1.21.1.1, Windows 11 build 26300, English UI, throwaway save, AI on, one case) `[T]`: with the console left open by an external script, `tick_day 1826` replied `Game ticked 1826 days` without moving the in-game date (why is not yet known `[?]`).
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
- **Letter keys**: posting the letter's virtual key code works on AZERTY (`X`, `Z`, `q`). On US QWERTY (18 December 2026, CK3 1.21.1.1, Windows 11, English UI; layout `00000409` set on the game's thread and on the pilot's thread only, checked with `GetKeyboardLayout`, and reported by the doctor's layout check): `character_finder` (`C`) opened **Character Finder** and `find_title_shortcut` (`V`) opened **Find Title**, alternating French and US layouts twice. `C` toggles its window: a second press closes it, and it did nothing while the pause menu was open. Limits: this emulates the layout per thread rather than running a whole Windows session in QWERTY, and `C` and `V` sit at the same place on AZERTY and QWERTY; a letter that moves between them (`A`/`Q`, `Z`/`W`, `M`) has not been measured on QWERTY `[?]`.
- **Console key on QWERTY**: the default `console_scancode=0x29` opened the console and the command was confirmed in 6.6 s on both the French and the US layout (same conditions as above).
- **Extended keys**: `PAGE_UP` and `PAGE_DOWN` require bit 24 set in `lParam`.

## Screen Capture, OCR, and Mouse Loans `[T]`

- **Window capture borders**: Windows Graphics Capture of a 1920x1080 windowed CK3 frame returns a 1922x1112 image (1 px left/right/bottom border, 31 px title bar); the client area begins at `(1, 31)`. In fullscreen (`fullscreen` and `borderless` display modes, 1920×1080, 16 December 2026), the capture is the client area directly with no border. All zones in the public API use client coordinates.
- **Out-of-process OCR worker**: reusing a single `asyncio` event loop avoids the abrupt exit observed when creating a new `asyncio.run()` loop per call. Even with one loop, `winocr` experienced native access violations in-game (2 out of 3 runs). OCR therefore runs in an isolated subprocess (`ocr_service.py`), restarted once on crash and logged to `pilot_log.txt`.
- **Cursor position**: CK3 reads clicks and hovers from the real OS cursor position even when running in the background; posted mouse messages only wake the UI.
- **Physical mouse freeze**: a `WH_MOUSE_LL` hook returning `1` for events without `LLMHF_INJECTED` freezes physical mouse input (3,285 physical events blocked in 10 s), while `SetCursorPos` and posted clicks still reach the game.
- **OCR worker after a mouse loan**: the out-of-process OCR worker stays healthy after low-level mouse loans (40 out of 40 OCR reads succeeded after two mouse loans, with no worker restart).
- **Event windows and `Game.expect_text`** (18 December 2026, CK3 1.21.1.1, AI enabled, fullscreen 1920×1080, English UI): `effect trigger_event = { id = debug.1 days = 3 }` works from the console (reply `Executing effect script "trigger_event = { id = debug.1 days = 3 } "`). The base-game debug event `debug.1` was not on screen right after the command; `expect_text` on the start of its title (`Lorem ipsum dolor sit amet`) with `within_days=10` returned after **3 days**, the delay given, in 42.9 s (about 14 s per one-day step: `tick_day 1`, the date probe, one capture and OCR). The window was read at the check that followed the step in which it opened. With the window still open, `tick_day 1` and `tick_day 3` advanced the date normally and the window stayed readable. `ESCAPE` did not close the event window: it opened the pause menu over it, and `tick_day` also kept working with the pause menu open. A deliberate timeout (`within_days=2`, text absent) raised `WaitTimeout` after 29 s with the lines read and saved `failure_<timestamp>.png`.
- **Idle tracking**: `GetLastInputInfo` counts simulated gestures from the pilot, so `"shared"` mode tracks real user inactivity using the timestamp of the last physical event seen by the low-level hook.

## Mods and Error Log `[T]`

- **Local mod activation (`dlc_load.json`)**: a local mod is enabled by `dlc_load.json` = `{"enabled_mods": ["mod/<name>.mod"], "disabled_dlcs": []}`, with `<name>.mod` (containing `path="<absolute folder of the mod>"`) in the `mod` folder of the user directory.
- **Mod loading in `debug.log`**: `debug.log` then contains the line `<Mod name>|mod/<name>.mod|Enabled` near its start and `Mounted Data: <mod folder>`.
- **Script errors in `logs/error.log`**: `logs/error.log` is recreated at each launch. A script error of the mod is written there while the game loads (about 20 s after the mod is mounted), for example `Error: "Unknown effect: ..., near line: 2" in file: "common/scripted_effects/<file>.txt" near line: 2`; running the broken effect later from the console adds nothing.
- **Headless mod check (`-nographics -shutdown_after_history`)**: launching with `-nographics -shutdown_after_history` and the same mod loads, writes the same `error.log` line, and exits by itself with code `0` in 36 s.

## Save Files `[T]`

Measured on a separate copy of the game with its own user directory, on throwaway saves of a new non-Ironman game started on `1066.9.15` (CK3 1.21.1.1, Windows 11 build 26300, English UI, 18 and 19 December 2026, plus one launch on 20 December 2026). No save or excerpt of a save is kept in this repository.

**Layout**

- **Header line**: a save starts with a 23-character line, then a line feed: `SAV01`, 2 hex characters (the save kind), 8 hex characters, and 8 hex characters giving the length in bytes of the `meta_data` part that follows (28,406 and 28,399 bytes on two `1066.9.15` saves, closing `}` and its line feed included). The middle 8 hex characters changed on every save, even on the same date. The open-source reader [ck3save](https://docs.rs/crate/ck3save/0.4.3/source/src/header.rs) reads the same layout (`SAV`, 2 unknown characters, the kind, 8 characters it calls `random`, then the metadata length), and names the kinds `00` text, `01` binary, `02` text inside a zip with the metadata, `03` the same in binary, `04` text inside a zip without the metadata, `05` the same in binary.
- **Saves written by the console `save <name>`** with `-debug_mode` (which Puppet King always passes) were kind `00`: plain Paradox text, not a zip (167 MB on `1066.9.15`). After the console command `force_save_compression` replied `Save compression forced`, the next `save <name>` was still kind `00`, plain text, and the same size. No save compression setting exists in `pdx_settings.txt`, which holds `autosave`, `debug_saves`, and `save_on_exit` (what `debug_saves` does is not known `[?]`).
- **Saves written without `-debug_mode`**: the game launched without `-debug_mode` has no console, so the yearly autosave (`autosave=YEARLY` in this copy's settings) was waited for instead. `save games/autosave.ck3` on `1067.1.1` was kind `01`: Paradox **binary** format, not compressed and not a zip (98 MB, about 29% ASCII bytes, strings such as the game version still readable). A text reader cannot read it. A save made from the pause menu without `-debug_mode` remains to be measured `[?]`.
- **`meta_data`** holds `save_game_version=21`, `version="1.21.1.1"`, `meta_date`, `meta_player_name`, `meta_title_name`, and more. A save written in observe mode had a much shorter `meta_data` (3,696 bytes) and an empty `meta_player_name`.
- **Syntax seen in text saves**: some top-level keys repeat (`triggered_event` appears many times); tokens are not always on separate lines (two `key=value` pairs separated only by tabs); quoted strings can contain `\"`; no `#` comments and no `<` or `>` operators; `rgb { … }` values appear.

**Characters**

- Living characters are under `living={ <id>={ … } }`, each `<id>` at the start of its line; dead characters kept by the game are under `dead_unprunable` (with `dead_data={ date=… }`); `characters={ … }` holds no character.
- The played character is given by `played_character={ … character=<id> … }` (`character` is not the first key of the block) and `currently_played_characters={ <id> }`.
- A character holds `first_name` (a localization key or a name), `birth`, `dynasty_house`, `culture`, `rite` (faith id), `skill`, `traits`, and `alive_data`.
- **`skill={ 6 numbers }`** are, in order, diplomacy, martial, stewardship, intrigue, learning, and prowess, as **base values**: the played character had `skill={ 8 0 6 9 0 9 }` while the character window showed 13, 0, 9, 7, 0, 9. Diplomacy 13 = 8 + 2 (`compassionate`) + 2 (`trusting`) + 1 (`charming`), from `common/traits` `[V]`; the other differences come from modifiers not yet traced `[?]`. Skills at 0 are still written.
- **`traits={ … }`** are indexes into the top-level `traits_lookup` list, **starting at 0**: `traits={ 50 75 74 84 }` gave `temperate`, `compassionate`, `trusting`, `charming`, the four traits of the character window in the same order (`traits_lookup` had 311 entries).
- **Gold, prestige, piety**: `alive_data={ gold={ value=82 } piety={ currency=500 } prestige={ currency=750 } … }`, the values shown by the character window (82, 750, 500). Dynasty renown (249) is not in the character.
- **Default values**: `stress=` (inside `alive_data`) was written for only some characters. The played character had no `stress` line and the window showed no stress, so a value at its default seems to be left out (one case) `[?]`.

**Size and scan speed**

A naive Python scan of the top-level blocks with a regular expression that skips quoted strings, with the game closed and the file in the disk cache:

| Save | `1066.9.15` (game start) | `1118.10.16` (52 years advanced, AI on) |
|---|---|---|
| File size | 167.0 MB | 336.4 MB |
| File read | 0.18 s | 0.28 s |
| Top-level scan | 4.7 s | 9.7 s |
| `living` | 39.2 MB | 74.8 MB |
| `dead_unprunable` | 11.1 MB | 23.2 MB |
| Living characters | 41,626 | 44,218 |
| 5 largest blocks | `buildings` 56.2, `living` 39.2, `coat_of_arms` 12.1, `dead_unprunable` 11.1, `landed_titles` 9.6 MB | `living` 74.8, `buildings` 67.4, `character_memory_manager` 43.4, `dead_unprunable` 23.2, `opinions` 17.6 MB |

The 52 years were advanced with `tick_day 365` in about 20 s per year as the player (1066–1068, about 18 days per second, slower than the 30–50 days per second measured above on shorter advances) and 27–32 s per year in observe mode (1068–1118). A scan of the top-level keys that does not skip quoted strings took 2.3 s on the `1066.9.15` save (18 December 2026).

Puppet King's own reader on the same two saves, and on a pause-menu save of `1066.9.15` (kind `02`, 12.3 MB zip), measured on 20 December 2026 (game closed, two runs each, Python 3.11, peak memory from `tracemalloc`). The late save was written in observe mode, so the character read there is the former player, dead by then (`dead_unprunable`):

| Save | `Save.open` | First `character()` | Second `character()` | Peak memory |
|---|---|---|---|---|
| `1066.9.15`, kind `00`, 167.0 MB | 0.02 s | 3.3 s | 0.01 s | 175 MB |
| `1118.10.16`, kind `00`, 336.4 MB | 0.01 s | 11.2–11.4 s | 2.1 s | 364 MB |
| `1066.9.15`, kind `02`, 12.3 MB | 0.05 s | 3.3 s | 0.01 s | 361 MB |

The first `character()` call pays for indexing the top level and the character's section; later calls reuse that index.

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

- `[?]` **QWERTY letters that move**: letter shortcuts were measured on US QWERTY only with `C` and `V`, which sit at the same place on AZERTY; letters that move between layouts (`A`/`Q`, `Z`/`W`, `M`), and a whole Windows session in QWERTY, remain to be measured.
- `[?]` **`run` with a missing file**: the console reply when the file named by `run <file>` does not exist in `<CK3 user directory>\run\` remains to be measured.
- `[?]` **Keyboard path in the load menu**: reloading a save from the pause menu was only measured with mouse clicks; whether the load menu can be driven from the keyboard has not yet been tried.
- `[?]` **Save list in the load menu**: the list grouped saves by playthrough and showed a single entry for the test game (the save it was launched from); saves written with `save <name>` in the same game were not listed separately. Which save an entry loads when a playthrough has several saves remains to be measured.
- `[?]` **`-userdir=<folder>` without a trailing slash**: whether `-userdir=<folder>` works without a trailing `/` has not yet been measured in-game.
- `[?]` **Why `tick_day` did not move the date with the console open**: on 19 December 2026 (one case), `tick_day 1826` replied `Game ticked 1826 days` while the console was left open, without advancing the in-game date; the cause remains to be measured.

## See Also

- [Documentation Index](README.md)
- [API Reference](api.md)
- [Keyboard Handling](keyboard.md)
- [Contributing (Game Facts Rule)](../CONTRIBUTING.md#game-facts-rule)
