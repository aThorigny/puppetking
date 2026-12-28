# Testing a Mod

Check your mod files statically with ck3-tiger first, then launch the real game with Puppet King to verify that the mod loads cleanly and behaves as expected.

## Recommended Flow: ck3-tiger, then Puppet King

1. **Run [ck3-tiger](https://github.com/amtep/tiger) first.** It checks your mod files without launching Crusader Kings III, so you can run it quickly after every edit to catch issues before waiting on a game launch. `python -m puppetking tiger` can start it for you and show only what is new: see [Checking the Mod Files with ck3-tiger](#checking-the-mod-files-with-ck3-tiger).
2. **Run Puppet King second.** Once static checks are clean, launch the real game with your mod enabled to see what the game reports and how your mod behaves in play.

## Checking the Mod Files with ck3-tiger

[ck3-tiger](https://github.com/amtep/tiger) is a separate program, made by other people under its own license (GPL). Puppet King does not contain it, download it, or update it: it only starts the copy that you installed.

ck3-tiger has no installer. Download the package for your system from its [releases page](https://github.com/amtep/tiger/releases), unpack it in a folder of your choice, and give Puppet King the full path of the program `ck3-tiger` (not `ck3-tiger-auto`):

```bat
setx PUPPETKING_TIGER "C:\Tools\ck3-tiger\ck3-tiger.exe"
```

Open a new terminal afterwards. Without this variable, Puppet King looks in the folders of `PATH`, never in the current folder. Then check your mod, without starting the game:

```bash
python -m puppetking tiger --mod mod/my_mod.mod
```

The 20 most severe remarks are shown (`--all` shows them all). They come from ck3-tiger and can be wrong, above all when its version is not the one of your game: the first lines tell you.

### Seeing Only the New Remarks

Save the remarks of today once, then compare after each change:

```bash
python -m puppetking tiger --mod mod/my_mod.mod --save-baseline tiger-record.json
python -m puppetking tiger --mod mod/my_mod.mod --baseline tiger-record.json
```

The command exits with code `0` when the check ran, `1` when `--baseline` is given and a new remark is an `error` or a `fatal`, and `2` when the check could not run.

- Line numbers do not matter: a remark stays known when you add lines above it. It becomes new again when its own line changes.
- **What the record does not see:** the same mistake made again, on an identical line of the same file.
- Repeat `--mod` to check several mods. The record keeps them apart. A mod that is not in the record is named, and its remarks are not called new.
- Save a new record after an update of ck3-tiger or of the game (`--overwrite` replaces the file).
- The record holds lines of your mod files. The full paths that ck3-tiger gives are left out. Read it before you share it.
- **A mod that needs another one** must name it in a `load_mod` block of the `ck3-tiger.conf` file, in its own folder. Without it, ck3-tiger can report things that the other mod defines. See the ck3-tiger README for this file; its other settings keep working too.
- A descriptor with several `path=` values, or named `mod/descriptor.mod`, is refused: ck3-tiger would check another folder than the one of the mod, sometimes your whole CK3 user folder.
- ck3-tiger is stopped when one mod takes more than 300 seconds; `--timeout` changes this limit. `--user-dir FOLDER` reads the mods of another CK3 user folder.

Tried with ck3-tiger 1.19.0 on Linux, on a tiny made-up mod `[T]`. Not tried yet on Windows, nor on a large mod `[?]`.

### Checking Before Each Launch

Once ck3-tiger is installed, `python -m puppetking run` and pytest check the mods of the test by themselves before they start the game. A typo is then known before you wait for the launch. The remarks are shown in the terminal and in `report.md`, in their own section, apart from what the game itself says. In `report.html`, they are not shown yet.

| `run` | pytest | Meaning |
|---|---|---|
| `--no-tiger` | `--ck3-no-tiger` | Do not check. |
| `--tiger-baseline FILE` | `--ck3-tiger-baseline FILE` | Show only the remarks that are not in this record, saved by `puppetking tiger`. |
| `--tiger-stop` | `--ck3-tiger-stop` | Do not start the game when a new remark is an `error` or a `fatal`. Needs a record. |

- **By default, nothing is stopped**: neither a remark nor a failure of ck3-tiger prevents the launch, and no test ever fails because of a remark.
- With the stop option, the game is not started either when the check could not be complete: ck3-tiger missing, failed or too slow, or a mod that is not in the record. The exit code is then `2`.
- ck3-tiger has at most 300 seconds for each mod, then the game starts without its answer. Ctrl+C stops everything, and the game is not started.
- Without ck3-tiger, one line says where to get it. Without any mod in the test, nothing is said.
- `run` checks all the mods of the given files once, before the first launch. `run --check`, `errors`, `find-mod`, `record`, `selfcheck`, and `Game.launch` in a script never start ck3-tiger.

## Launching the Game with Your Mod

Identify each mod by its descriptor path inside the `mod` folder of the CK3 user directory: `mod/<name>.mod` (`[T]` CK3 1.21.1.1).

With the Python API:

```python
from puppetking import Game

with Game.launch("MyMod_Test_1066_09_15", output="run", mods=("mod/my_mod.mod",)) as game:
    ...
```

With pytest, pass `--ck3-mods` (repeat the option to enable several mods):

```bash
python -m pytest --run-game --ck3-save MyMod_Test_1066_09_15 --ck3-mods mod/my_mod.mod
```

Before launching `ck3.exe`, Puppet King writes `enabled_mods` in `dlc_load.json` while keeping your existing `disabled_dlcs`. After the save finishes loading, it confirms every requested mod from its `<display name>|mod/<name>.mod|Enabled` line in `logs/debug.log`. If any mod is not confirmed, `Game.launch` raises `PilotError` naming the mod, closes the game, and restores your player files.

When the run ends, Puppet King restores `dlc_load.json` as it was before launch. If you did not have a `dlc_load.json` file, the one created for the run is moved to `<output>/dlc_load.created.json`, so it no longer affects your own games.

While you write the mod, [`python -m puppetking watch`](scenarios.md#running-again-after-each-change) keeps the game open and runs a scenario again after each change. In Python, [`game.refresh_mods()`](api.md#gamerefresh_mods) says which changed files the game now uses.

## Reading the Game's Errors

`game.errors()` returns the lines of `logs/error.log` written since the game was launched. CK3 recreates `error.log` on every launch and writes to it while the game runs (`[T]` CK3 1.21.1.1).

Because the base game writes errors of its own, snapshot the count before an action and check the new lines added afterward:

```python
before = len(game.errors())
game.run("...")  # any console command that exercises your mod
new_errors = game.errors()[before:]
assert not new_errors
```

When running with pytest, `report.md` lists the new `error.log` lines added during each test under `#### Game errors`, and lists lines written while loading separately under `## Game errors during loading`. Lines written while the game closes are listed under `## Game errors during shutdown` and never fail a test. Pass `--ck3-fail-on-errors` to fail any test that adds lines to `error.log` (see [Testing a Mod with pytest](pytest.md) for how lines are attributed to tests):

```bash
python -m pytest --run-game --ck3-save MyMod_Test_1066_09_15 --ck3-mods mod/my_mod.mod --ck3-fail-on-errors
```

Script errors in your mod's own files are written while the game loads, so they appear under `## Game errors during loading`, not under a test. `--ck3-fail-on-errors` does not fail any test for these lines; pass `--ck3-fail-on-mod-loading-errors` to fail the run (exit code 1, without marking any test as failed) when loading lines name a file inside a mod given with `--ck3-mods`, and list them under `## Mod errors during loading` in `report.md`. An error that a script makes later, during a test, is listed under that test and not seen by this second option; in a scenario, [`no_mod_errors`](scenarios.md) sees both:

```bash
python -m pytest --run-game --ck3-save MyMod_Test_1066_09_15 --ck3-mods mod/my_mod.mod --ck3-fail-on-mod-loading-errors
```

## Quick Load Check Without a Window

To verify that a mod loads through history without opening a window or loading a save, call `check_load()` (see [`check_load` and `LoadCheckResult`](api.md#check_load-and-loadcheckresult)):

```python
from puppetking import check_load

result = check_load(output="run", mods=("mod/my_mod.mod",))
assert result.ok
```

This runs CK3 with `-nographics -shutdown_after_history`, waits for it to exit on its own, confirms each requested mod in `debug.log`, returns the `error.log` lines from that launch, and restores player files. Measured `[T]` on CK3 1.21.1.1 (exits with code 0 in ~36 s); note that players report `-nographics` crashing on startup on CK3 1.16 through 1.20 (`[?]`, not measured).

## Showing Only the New Errors

The base game writes errors of its own, so a raw `error.log` says little about your mod. `python -m puppetking errors` loads mods without a window, groups the errors by mod and file, and can compare them with a baseline.

Save the errors of the game without any mod once:

```bash
python -m puppetking errors --no-mods --save-baseline base.json
```

Then, after each change to your mod:

```bash
python -m puppetking errors --mod mod/my_mod.mod --baseline base.json
```

Only the errors that are not in the baseline are shown, then the known ones that became more frequent. The command exits with code `1` if there are new errors, `0` if there are none, and `2` if the load failed.

- Without `--mod` or `--no-mods`, your current mod list is loaded (`dlc_load.json`).
- Two errors are the same if only the time or the line numbers differ. An error therefore stays known when you add lines above it.
- An error is listed under **every** tested mod that holds the file it names. Being listed does not mean that the mod causes the error. Errors in base-game files, and errors that name no file, are listed apart: a mod can cause those too.
- Make a new baseline after each game update (`--overwrite` replaces the file). A warning is shown when the game version differs, if it can be read.
- Each load has its own numbered folder in `puppetking-results/errors/`, with `error.log`, `debug.log`, and `errors.txt`, the whole list.
- A baseline can contain folder paths if the game writes some in its errors. Read it before you share it.

## Finding Which Mods Cause a Crash

If the game crashes while loading with your mods, let Puppet King look for the smallest group of mods that reproduces it:

```bash
python -m puppetking find-mod
```

It launches the game without a window again and again, with half of the mods, then a quarter, and so on. It also finds mods that only fail together. The first two launches check that the full list crashes and that the game without mods does not; if not, the search stops there and says so.

To look for an error instead of a crash, copy it from the `errors` command (line numbers do not matter):

```bash
python -m puppetking find-mod --error "Unknown effect: my_effect"
```

Number of launches in simulations (500 random draws each, median, all checks included). One launch took 36 s with one small mod `[T]`; a large mod list takes longer.

| Mods in the list | One mod | Two mods that fail together | Three mods |
|---|---|---|---|
| 20 | 11 | 26 | 45 |
| 40 | 12 | 34 | 60 |
| 80 | 14 | 40 | 76 |

| Option | Use |
|---|---|
| `--mod mod/x.mod` | Test these mods instead of your current list (repeat, in load order) |
| `--always-load mod/x.mod` | Keep a mod loaded in every launch |
| `--without mod/x.mod` | Leave a mod out, for example one already found |
| `--timeout SECONDS` | Close the game if it is still loading after that long (default: 600) |
| `--wait MINUTES` | How long to wait while another program or you use the game (default: 60), see [Sharing the Game](queue.md) |
| `--output FOLDER` | Where the journal, the result, and the logs go (default: `puppetking-results/find-mod`) |

- **Stopping and going on**: press `Ctrl+C`, then run the same command later. Launches already done are not done again, unless a mod, the mod list, or the game changed: then a new search starts.
- **Mods that need other mods**: a mod is never loaded without the mods of the list named in its `dependencies={ }`.
- **Load order** is kept.
- **A launch that takes too long proves nothing** and is not held against a mod. With a mod made to break the loading, the game closed by itself in 7 s with exit code 1 `[T]` (CK3 1.21.1.1, one case); a real crash was not tried `[?]`. If the game stays open, the search stops at the first launch and says that there was no clear answer.

### Reading the Result

The result says that the problem **happens with** a group of mods, after seeing it twice. It does not say whose fault it is. The mod may be outdated, a mod it needs may be missing, or two mods may each be fine alone. Before you write to an author, update the mod and the game, and try again with that group only.

If the rest of the list has the problem too, there is at least one other cause: run the command again with `--without` for each mod found.

A crash that only happens now and then can still point to the wrong group, even after two launches. If the result surprises you, run the same group a few more times with `errors --mod`.

When the launches could not be made exactly as yours, the result lists the differences: a `pdx_settings.txt` that was not found (the game then uses its default settings, such as the language), or mods of your list that could not be read and were never loaded.

### Your Mod List Is Never Changed

`errors` and `find-mod` do not use your CK3 user folder: they only read it. Each launch gets a new folder with its own mod list and a copy of `pdx_settings.txt`, passed to the game with `-userdir=`. If the computer stops in the middle of a search, there is nothing to restore. If the game ever wrote its logs to your own user folder instead, it would mean that it ignored `-userdir=`: the command then stops at once and says so. Close CK3 first and do not start it during a search; Puppet King refuses to launch a second game.

Limits: only problems that show up **while the game loads** are found, not those that need a campaign. A mod whose descriptor or folder cannot be read is left out, with a warning. Tried in the game once `[T]` (22 December 2026, CK3 1.21.1.1): `errors` named the right mod, file and line among 5 mods, and `find-mod --error` found the right mod in 7 launches (261 s). A search stopped by `Ctrl+C`, then by killing Python, went on from where it had stopped `[T]` (23 December 2026, CK3 1.21.2, one case). A search on a real crash and Workshop mods were not tried `[?]`.

## Listing the Events of a Mod

```bash
python -m puppetking events --mod mod/my_mod.mod
```

This lists every event found in the `events` folder of the mod, with its file and line, its type, whether it is hidden, and its scope when it is not a character. The game is not launched, and the mod folder is only read.

- **An identifier defined twice** is shown with every place.
- **An unusable identifier** is not a namespace, a dot, and a number, such as `my event.1`. It is listed apart: never type it in the console.
- **A file that cannot be read to its end**, for example because a `}` is missing, is named in a warning with the line. The events before the mistake and those of the other files are still listed.
- `--json` writes the same list for other tools.
- `--user-dir FOLDER` reads the mod from another CK3 user folder.

The command exits with code `0`, `1` if a file could not be read to its end, or `2` if the mod was not found. It does not check that the events work: use ck3-tiger for that.

## Looking at the Window of Every Event

```bash
python -m puppetking try-events --mod mod/my_mod.mod --save "MyThrowaway_1066_09_15"
```

This launches the game, fires each event of the mod once from the console, keeps an image of each window that opens, and closes it with a click on an option. At the end, open `puppetking-results/events/events-001.html`: one page shows every window, so an empty text or a wrong portrait can be seen at a glance.

**The page does not say whether an event is good or broken.** An event fired on its own misses what its caller would give it, such as a second character. On a published mod, 228 of the 234 errors written by its events came from that, and nothing in `error.log` tells them from real mistakes ([measured](measured-facts.md#mods-and-error-log-t)). In the same way, an event without an error can still be wrong.

### Before You Start

- Install the screen extra: `pip install "puppetking[screen]"`. The game must be in English.
- Use a throwaway, non-Ironman save with a played character. The options that are clicked change the game, so the save is loaded again every 8 events; nothing is written over it.
- Leave the computer alone: the mouse is borrowed for a moment for each window, then left on the date of the game, at the bottom right, even if it was on another screen. When the game closes, it goes back where it was, also on another screen, unless you moved it. If you use it, the run waits until it has not moved for 10 seconds, for 30 minutes at most. `Pause` or `Ctrl+C` ends the run and keeps the results.
- Count about 30 seconds per event once the game is loaded (`[T]` 30.2 s, one mod on one laptop). The number of events and the estimate are shown before the launch. Start with a few events: `--only town` for a namespace, `--only town.4` for one event.

### The Page

The page has three views of the same events:

- **Gallery** shows only the windows, those to check first.
- **List** shows one event at a time, with all its windows, its notes, and the lines of the log.
- **By file** shows the events of each file of the mod, in the order of the file.

Click an image to see the whole screen, then use the left and right arrows; `N` goes to the next event to check.

| On the page | Meaning |
|---|---|
| To check | The game wrote at least one error while this event was fired or its window closed. It may be a bug, or only come from the missing caller. |
| No error written | Nothing more than that. |
| Not fired | The game does not know this event, did not answer, or closed. The reason is given. |
| Not reached | The run stopped before this event. |
| Not closed | The window came back after a click, or was still there after the clicks. The save is loaded again before the next event. |
| Text was already in the middle of the screen | Something was shown before the event, such as a name on the map. **See the screen** opens its image. If something as large as a window was open, the save is loaded again and the event is tried a second time. |
| It does not look like an event window | Text appeared after the event, but not where the game puts the title and the options, such as a tooltip of the map. Nothing was clicked. If it was as large as a window, the save is loaded again before the next event. |
| `ERROR:[...]` in a text | The text names a character or a place that does not exist here. It often comes from the missing caller: 5 windows out of 21 in the same measurement. |

A hidden event opens no window of its own. When a window is seen all the same, the page says that another event opened it. An event whose options are all refused opens no window either, and the page says so. Errors written while the game was loading are listed apart, once.

### Files and Options

Each run writes `events-NNN.html`, `.json` (for other tools), and `.md` (plain text) after each event, with the next free number: no run replaces another one. The images are in `captures`; keep that folder next to the page. **The images show the game and the mod: look at them before you share them.** [`clean`](disk-space.md) can remove old captures.

| Option | Effect |
|---|---|
| `--only NAME` | Only this event or this namespace (repeat for several) |
| `--always-load mod/BASE.mod` | Also load a mod that this one needs (repeat for several) |
| `--no-captures` | Keep no image; the windows are still read and closed |
| `--output FOLDER` | Another folder than `puppetking-results/events` |
| `--option`, `--user-dir`, `--console-scancode`, `--wait` | As for [`selfcheck`](api.md) |

The command exits with code `0` when the run went to its end, whatever the errors, `1` when it stopped before, `2` when it was refused and nothing was launched, `3` when the game was still in use after `--wait`, or `130` after Ctrl+C.

### What It Does Not Do

- It clicks the lowest option first, and never tries the others once the window is closed.
- It does not check the conditions of the events: the console fires an event even when they are false.
- Every event is fired for the played character. An event that expects a title or a province gets the wrong scope, and the page says so.
- It does not isolate the events from each other. Between two loads of the save, an event finds what the ones before it left, such as a variable. An error that depends on this can appear in one run and not in the next, because the save is not always loaded again at the same place ([measured](measured-facts.md#mods-and-error-log-t)). To look into such an error, fire the events that it needs in the same run, with `--only` for each of them.
- At most 8 windows opened one after the other are followed for one event.
- The map behind the windows can show another place for the first events than for the next ones: it can scroll while the game is launched, before the pointer is moved. This changes nothing in the windows.
- The options are found by their place on the screen, measured in a 1366×768 window and in 1920×1080 full screen with the English interface `[T]`. Other window sizes and interface scales are not measured `[?]`.

To try the command without your own mod, copy the content of [`examples/mod`](../examples/README.md) to the `mod` folder of your CK3 user directory: this small mod has events that work and events with a mistake planted in them.

## Limits

- **Base-game errors are not filtered.** The base game already writes errors to `error.log`. Compare `game.errors()` before and after an action rather than expecting an empty list; Puppet King does not filter known errors. `--ck3-fail-on-mod-loading-errors` only keeps the loading errors that name a file inside a requested mod's folder, with `in file: "..."` or with `file: ... line: ...` for a script that was running. An error made inside a base-game file is kept when a script of the mod led there, unless the mod replaces that script of the base game. A line that a file of the mod writes with the `error_log` effect counts as an error. Other line formats such as localization or GUI errors are not measured `[?]`.
- **One game for the whole run.** All tests in a pytest run share the same running game, so changes made by one test stay in place for the next.
- **Installed mods only.** Puppet King enables descriptors already present in the `mod` folder of the CK3 user directory (local mods, and Workshop mods once installed). It does not download or subscribe to mods (Paradox Launcher, Steam Workshop).
- **Windows only.** Puppet King runs on Windows only.
- **Never use an Ironman save.** Console commands are disabled in Ironman; always test with a plaintext throwaway save.

## See Also

- [Testing a Mod with pytest](pytest.md)
- [API Reference](api.md)
- [Save Safety and Crash Recovery](safety.md)
- [Measured Game Facts](measured-facts.md)
