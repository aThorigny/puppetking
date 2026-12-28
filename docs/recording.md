# Recording a Test

Type commands in the game console, and Puppet King writes the test that types them again: a [scenario](scenarios.md) without code, or a Python script.

A recording is a **first draft**. It holds only the commands typed in the console, and it marks the places where something may be missing.

See also [Testing a Mod Without Writing Code](scenarios.md) (the file format), [Save Safety](safety.md) (what is backed up), and the [Documentation Index](README.md).

> Recording has not been tried in the real game yet `[?]`. It relies on console measurements made with commands typed by Puppet King (see [Measured Game Facts](measured-facts.md)).

## Record

1. Prepare a **throwaway save** that is not Ironman (see [Which Saves Work](saves.md#which-saves-work)), and close the game.
2. Start the recording:

   ```bash
   python -m puppetking record gold_event.ck3test.toml --save MyMod_Test_1066_09_15 --mod mod/my_mod.mod
   ```

3. When the terminal says `Recording`, open the console in the game and type your commands. Each one is shown in the terminal. A command typed twice in a row is shown once, but both are in the final file.
4. To stop, **close the console**, go back to the terminal and press Ctrl+C. Puppet King checks the end of the recording, writes the file, closes the game and puts your files back.

Stop with Ctrl+C rather than by leaving the game: once the game is closed, the end of the recording cannot be checked, and the file says so.

Close the console before Ctrl+C. If it is still open, Puppet King presses the console key once more and tries again `[?]`, and the keys of its first try may reach the map as shortcuts.

| Option | Meaning |
|---|---|
| `--save NAME` | Starting save, without `.ck3`. Required. |
| `--mod mod/NAME.mod` | Mod to enable. Repeat it for several mods. |
| `--ai` | Let the AI characters act, and write `ai = true` in the file. |
| `--output FOLDER` | Folder for the saves you make while recording. Default: `puppetking-results`. |
| `--option=OPTION` | Extra option for the game. |
| `--user-dir FOLDER` | Existing CK3 user folder to use instead of the one in Documents, for example with [a separate copy of the game](safety.md#running-tests-on-a-separate-copy-of-the-game). A Python script keeps it, a scenario file does not. |
| `--console-scancode CODE` | Code of the console key, when it is not the one left of `1`. Default: `0x29`. A Python script keeps it, a scenario file does not. See [Keyboard Handling](keyboard.md#3-console-toggle-key-console_scancode-t). |
| `--wait MINUTES` | How long to wait while another program or you use the game. Default: `60`; `0` gives up at once. See [Sharing the Game](queue.md). |
| `--overwrite` | Replace the file if it already exists. |

End the file name with `.py` to get a Python script instead of a scenario.

The command returns `0` when the file was written, `1` when nothing usable was recorded or the game did not start or close cleanly, `2` when it was refused (nothing was launched), and `130` after Ctrl+C while the game was loading.

## What You Get

| You type | The file has |
|---|---|
| `tick_day 30` | `advance = 30` |
| `save after` | `save = "after"` |
| any other command, for example `run my_event.txt` | `run = "run my_event.txt"`, with the console reply as a comment |

For example:

```toml
name = "gold_event (recorded, 1 to check)"
save = "MyMod_Test_1066_09_15"
mods = ["mod/my_mod.mod"]

[[step]]
save = "before"

[[step]]
run = "run my_event.txt"
# reply: Executing effect

# CHECK: 12 days passed before the next save without a command (game not paused?): to replay them, advance 12 days where it happened
[[step]]
save = "after"
```

Then:

1. Search for `CHECK` and fix each place. The number of places is also in the `name`, which reports show: rename the test once you have checked them.
2. Add what must be true, with [`expect`](scenarios.md#checks). A recording checks nothing by itself.
3. Run it: `python -m puppetking run gold_event.ck3test.toml`.

## What Is Not Recorded

- **Mouse clicks**, choices in event windows, and keyboard shortcuts.
- **Time passed while the game is not paused.** Puppet King compares the date of the game with the days you typed, at each `save` command and at the end. If days are missing, a `CHECK` line gives their number, but not the moment when they passed.
- **Saves made from the game menu.** Use the `save` command.
- **Loading another save.** A `CHECK` line shows where it happened. The commands after it are still written, but they no longer start from the right place.

A `CHECK` line also appears when the game refused a command, when a scenario may not type it (it stays in the file as a comment), when `debug.log` has no trace of a command or of its reply, or when the end could not be checked.

When the line says that `debug.log` was silent, the game had [stopped writing its console lines](measured-facts.md#launch-console-time-and-saves-t), as it can after a long advance or with event windows open. The commands are still recorded, without their replies. To get the replies, launch the game again and make a new recording.

## What Is Measured and What Is Assumed

Measured, with commands typed by Puppet King (see [Measured Game Facts](measured-facts.md)): `console_history.txt` is written at once but keeps a command typed twice in a row only once; `debug.log` has every repetition and every reply, but holds some lines back while the game is paused, and an open event window can silence it; a date probe makes the held-back lines appear. With the console left open, `tick_day` once replied without moving the date (one case), so the date check may report days that did not pass.

Assumed, not measured yet `[?]`: that commands typed on the keyboard leave the same traces; how the game shortens a long `console_history.txt`; whether the last `debug.log` lines are written when you leave the game from its menu; that one more press of the console key is enough when the console was left open at the end.

## Your Files

The recording uses the same [protection](safety.md) as any other session. While you play, that means:

- **Do not continue a campaign in a recording.** At the end, the starting save and the autosaves go back to what they were, and the saves you made are moved to `puppetking-results/<name>_recording/`.
- **Do not save over one of your other saves.** Only the starting save and the autosaves are backed up. Puppet King would tell you that the file changed, but could not bring it back.

- **Do not close the terminal window** while the game is open: Puppet King stops at once, the game keeps running, and the recording is not finished. Quit the game: a second process then puts your files back (see [When Python Is Killed](safety.md#when-python-is-killed)). If `python -m puppetking doctor` still lists files to put back, follow [Recovery After a Crash](safety.md#recovery-after-a-crash-or-interrupted-script) with the folder `puppetking-results/<name>_recording/`. Until they are back, no new run is launched. Ctrl+C, even while the game loads, does put your files back.

While you play, Puppet King only reads files and sends no key to the game. It types only after Ctrl+C, to ask the game for its date. The file is also written during the recording, so that a crash does not lose everything; until the end, its name says `recording not finished`.
