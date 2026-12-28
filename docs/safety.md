# Save Safety and Crash Recovery

Automated runs modify game state, rotate autosaves, and update launcher metadata. Puppet King's `Guardian` isolates your personal saves from every automated session.

## Pre-Launch Safety Checks

Before copying any files or starting `ck3.exe`, `Game.launch()` refuses to proceed if:

1. **CK3 is already running** (`is_game_running()`): prevents interfering with an active manual session. The launch first [waits for its turn](queue.md), up to one hour, and never closes that game. If Windows cannot say whether it is running, Puppet King does not guess: it launches nothing and restores nothing, and `PilotError` gives the reason.
2. **The target save is Ironman or an unsupported format**: Puppet King inspects the `SAV` header kind and rejects kind `03` (Ironman, compressed binary, where console commands are disabled) as well as unmeasured kinds (`04`, `05`, etc.) or non-CK3 files upfront (`[T]` CK3 1.21.1.1, 20 December 2026). Plaintext saves (kinds `00` and `02`) and non-Ironman uncompressed binary autosaves (kind `01`, whose starting date is read with a date probe after loading) are accepted (`[T]` CK3 1.21.1.1, 20 December 2026).
3. **`output` is inside `save games`**: placing session outputs inside `save games` would pollute your save list and trigger Steam Cloud uploads.
4. **Low free disk space**: free space on the `output` drive must be at least twice the total size of the files to back up (CK3 saves can exceed 100 MB each).
5. **An un-restored backup exists**: if `<output>/_guardian_backup/snapshot.json` already exists from an interrupted run, `Guardian.protect()` raises `FileExistsError` rather than overwriting your previous backup. The message gives the command that restores it. When its files were already put back, and it was only kept because something else had changed, the message says to move or delete that folder.
6. **`save games` cannot be opened**, for example a link to a drive that is not connected: `Guardian.protect()` raises `NotADirectoryError`, because it could not tell your saves from those of the run afterwards.
7. **The game would use another user folder**: a `-userdir=` option, or `CK3_USER_DIR`, names a folder that the game and Puppet King would not share, or the folder does not exist. The game would then write in a folder that is not backed up: with `CK3_USER_DIR` alone, that is your own one in Documents, because the game does not read this variable. See [Running Tests on a Separate Copy of the Game](#running-tests-on-a-separate-copy-of-the-game).
8. **An earlier run with another output folder still has files to put back**: see [Files Left by an Earlier Run](#files-left-by-an-earlier-run).
9. **The save is not inside `save games`**, such as `../other/name` or the full path of another folder: after a sudden stop, the `restore` command could not put it back. Copy it to `save games` first. A save in a subfolder, even one that is a link, and a full path inside `save games` are accepted.

`check_load()` makes the same checks, except the ones about the save.

## Files Left by an Earlier Run

A run that was stopped can leave its own mod list, autosaves, or settings in your user folder. A new run would back them up as if they were yours. So `Game.launch()` and `check_load()` refuse to start, with `PilotError`, as long as an earlier run of the same CK3 user folder has files to put back, whatever its output folder. The message gives its backup folder and what to do:

- the run is over: the exact [`restore`](#recovery-after-a-crash-or-interrupted-script) command;
- its process is still running: let it finish. If its game is already closed, `pilot_log.txt` can say why the files were not put back; end that process (the message gives its number). An MCP server that left the files to you stays in this case until you stop the program that uses it;
- another Puppet King process puts the files back once the game of that run is closed: close any open CK3, then try again in a moment.

To know this, each session writes a small file in `%LOCALAPPDATA%\puppetking\sessions`: its user folder, its backup folder, and its process number and start time. The file is deleted once every backed-up file was put back. `python -m puppetking doctor` lists what is still to be put back.

- **You have played since, and want to keep your files as they are now**: delete the backup folder instead of running the command. The record is dropped at the next launch, with a line in `pilot_log.txt`. Your mod list can still be the one of the stopped run: check it in the launcher.
- **The backup is on a drive that is not connected**: the launch is refused. Connect the drive, or, if it will not come back, delete the record named in the message.
- **A record cannot be read**: the launch is refused, because it may be about your files. The message gives its path: delete it once you have checked that no output folder holds a `_guardian_backup` to restore.
- **Every file was put back, but the backup was kept** because something else had changed, such as a save deleted during the run: it prevents no launch, except into the same output folder. Move or delete that folder.

Runs made by version 0.3.1 or earlier have no such record. `errors` and `find-mod` write none either, because they [never write to your user folder](#commands-that-never-write-to-your-user-folder).

## Console Commands That Write a Save

`Guardian` backs up only the loaded save and the autosaves, because copying every save could take many gigabytes. So `game.run("save ...")` is refused when it could overwrite another of your saves: without a name, with a path, or with the name of a save that is already in `save games`. `autosave` and `pause_and_save_on` are refused too, because the game chooses the file, and so is a `save` on the same line as a `;`. Use `game.save("<name>")`, which checks the name and moves the save to `output`.

This check covers the commands typed by Puppet King. It cannot see a save made with the mouse or the keyboard in the pause menu, or a `save` line inside a file run by the game with the console command `run <file>.txt`.

## Files Already in the Output Folder

The output folder can hold one of your own saves: `Guardian` moves every save that appeared in `save games` during a run there, whoever wrote it. So Puppet King never replaces a file it does not recognise:

- A save written by an earlier run with `game.save("<name>")` or the console command `save <name>` is replaced by the new `<name>.ck3`, so you can run the same script again in the same folder. Puppet King recognises it from the size and modification time noted in `<output>/puppetking-saves.json`.
- Any other `<name>.ck3` is renamed to `<name>_kept1.ck3` (then `_kept2`, and so on) before the new save takes its name. `pilot_log.txt` says so, and `game.report.kept` lists the files renamed when the game closed.

Saves written before this list existed are not recognised: each one is kept once under a new name. Delete `_kept` files yourself when you no longer need them.

## What Is Backed Up and Restored

Before launch, `Guardian.protect()` records the size and timestamp of every file in `save games` and copies:

- the loaded save file,
- all `autosave*.ck3` files,
- `last_save.ck3`, `continue_game.json`, `pdx_settings.txt`, `dlc_load.json`, and `console_history.txt`.

Each file has its own copy. The loaded save can be in a subfolder of `save games` (`Game.launch("old/autosave", ...)`), even with the same name as an autosave: its copy is in `_guardian_backup/loaded save/`, the others are in `_guardian_backup/save games/` and `_guardian_backup/root/`.

If `dlc_load.json` did not exist before launch (for example, if you have never enabled a mod), `Guardian.protect()` records its absence; `Game.launch(mods=...)` then creates one for the run.

When `game.close()` runs (automatically on exiting the `with` block):

1. It waits for CK3 to exit and verifies that no other `ck3.exe` is running.
2. Any new saves created during the run are moved out of `save games` into `output` (see [Files Already in the Output Folder](#files-already-in-the-output-folder)).
3. Every backed-up file that changed or disappeared is copied back in place.
4. If `dlc_load.json` was absent before launch and created during the run, it is moved out of the user directory to `<output>/dlc_load.created.json` (moved rather than deleted, so nothing is lost) and listed under `Removed` in the report.
5. Any pre-existing uncopied save that unexpectedly changed or disappeared is recorded in `game.report.anomalies`.
6. If `game.report.anomalies` is empty, `_guardian_backup/` is deleted automatically. Otherwise it is kept, and `pilot_log.txt` gives its path. `game.report.unrestored` lists the anomalies about a file that could not be put back or moved: only those prevent [the next launches](#files-left-by-an-earlier-run).

Only one process restores a backup at a time. It holds a lock, the file `<output>/_guardian_backup.lock`, which Windows releases by itself if the process is killed. `game.close()` waits up to a minute for it, then raises `PilotError` and keeps the backup. If another process restored the files in the meantime, `game.close()` changes nothing: `game.report.already_restored` is true and `pilot_log.txt` says so.

[Live questions](live-questions.md), reloads, and advances while `debug.log` is silent also write a temporary `run/puppetking_q_<random>.txt` or `run/puppetking_date_<token>.txt` file in the user directory, and delete it once answered. They never replace an existing file. The files left there by a run that was stopped are deleted when your files are restored; every other file of `run` is left alone.

## When Python Is Killed

Closing a terminal window kills Python at once, so `game.close()` never runs. For that reason, `Game.launch()` starts a second, invisible Python process right after the backup, before it changes any of your files. It does nothing as long as your script is alive:

- If the session ends normally, or with Ctrl+C, `game.close()` restores your files and this process ends too.
- If the script is killed (terminal closed, stop button of an editor, Task Manager), the game stays open: this process never closes it. Once you quit the game, it waits 2 seconds and does the same restore as `game.close()`. Saves you made in the meantime are moved to the output folder too. The result is written to `pilot_log.txt` there.
- If your script stayed open after its game had ended, and a save or a settings file was changed more than 2 minutes after that end, you may have played since. This process then restores nothing: the backup is kept, and `pilot_log.txt` gives the command that shows what a restoration would change.
- If the script was killed at the very moment the game was starting, this process may not know which game is yours. It then restores only after 30 seconds without any CK3.
- It restores nothing while another CK3 is running, as `game.close()` does, or when Windows does not say whether one is. Windows can still list a game for a while after its end: this process waits up to about 30 seconds for it, and gives up at once if you start the game again in the meantime. The backup is then kept, `pilot_log.txt` gives the command to run once CK3 is closed, and this process ends.

[`--ck3-keep-open`](pytest.md#look-around-after-a-failure---ck3-keep-open), which leaves the game open after a failed test, relies on the same process: if it is not running, the game is not left open.

What is not automatic. In these cases, follow the recovery steps below:

- Windows shuts down, you sign out, or the computer stops.
- Both Python processes are killed.
- The second process could not start. The session goes on, and `pilot_log.txt` says so.
- The program that hosts your terminal ends everything it started. Puppet King asks Windows to keep the second process out of that group; when Windows refuses, `pilot_log.txt` says that it may be stopped together with the terminal. On some computers Windows puts every program in such a group: the line is then written although the files do come back `[T]`. The console window and Windows Terminal were tried (see below); the terminal of an editor was not `[?]`.

Tried in the real game, once each on two computers (23 December 2026 on CK3 1.21.1.1, 24 December on 1.21.2) `[T]`: Python killed during an advance, the console window closed, Windows Terminal closed, and Python killed while `--ck3-keep-open` kept the game open. The game stayed open each time, and the files were back about 3 s after it was ended by a program. In one more trial (24 December, 1.21.2), the game was left from its own menu, with the clicks of the player imitated by a program: the files were back 2.6 s after its end. Not tried `[?]`: a computer that shuts down.

`check_load`, which opens no window and ends by itself, has no such process. The [MCP server](mcp.md) has its own.

## Recovery After a Crash or Interrupted Script

If your files were restored neither by `game.close()` nor by the [second process](#when-python-is-killed), your backups remain intact in `<output>/_guardian_backup`.

1. Make sure Crusader Kings III is completely closed, and that no other Puppet King script is running, even with another output folder.
2. See what would be put back. Nothing is changed:

```powershell
python -m puppetking restore "<output>"
```

3. Do it:

```powershell
python -m puppetking restore "<output>" --apply
```

When everything went well, the backup is deleted. Otherwise the command lists the anomalies, keeps the backup, and returns `1`: fix the cause (for example, a file open in another program) and run it again. If it says that several files share a copy (possible in a backup made by version 0.3.0 or earlier), none of these files is changed: compare them with that copy yourself. For an anomaly that nothing can repair, such as another save deleted since, the command says that every backed-up file was put back: delete `<output>/_guardian_backup` yourself once you no longer need it.

The command refuses to run, and changes nothing, when:

- Crusader Kings III is running;
- the Python process that made the backup, or the one that watches over it, is still alive (the message gives its process number);
- another Puppet King session that uses the same CK3 user folder is alive, even with another output folder (the message gives its process number), or is just starting;
- another process is restoring the same backup;
- every file of this backup was already put back: doing it again would undo what you did since;
- the backup was not made for the CK3 user folder found on this computer, or was made by version 0.3.0 or earlier, which did not record that folder. Check the folder shown, then add `--user-dir "<folder>"`;
- `snapshot.json` is damaged, or names a file that is not one of those listed in [What Is Backed Up and Restored](#what-is-backed-up-and-restored).

You can also do it from Python:

```python
from puppetking import Guardian, find_user_dir

# With user_dir=, give that folder instead of find_user_dir().
guardian = Guardian.resume(find_user_dir(), r"<output>\_guardian_backup")
with guardian.locked():
    report = guardian.restore(r"<output>")
    print(report)
    if not report.anomalies:
        guardian.discard()  # deletes the backup
```

**If you played since the crash**, the restoration puts back the files as they were before the run, but nothing you did is lost:

- The current version of each file it replaces (the loaded save, autosaves, `last_save.ck3`, settings) is moved to `<output>/_replaced_by_restore/`. To go on with a newer save, copy it from there back to `save games`. If the loaded save was in a subfolder, had the same name as an autosave, and both are replaced, the loaded save keeps its name there and the autosave is renamed with `_kept1` (or the next free number).
- New saves you made since the crash are moved to `output` with the saves of the run: copy yours back to `save games`.

The command and `report.kept` and `report.moved` list these files. The same applies in two cases to `game.close()`:

- it raised an error without restoring (another CK3 window was open, the game did not exit, or another process held the backup) and you call it again;
- the game of the run had ended by itself, and a save or a settings file changed more than 2 minutes after that end: you may have played before the script was closed.

A save made since could then be yours, even under a name that the run typed with `save <name>`: it is not noted as written by a run, so a later run that writes the same name keeps it as `<name>_kept<N>.ck3`.

If `dlc_load.json` was absent before launch and created during the interrupted run, the restoration also moves it out to `<output>/dlc_load.created.json`.

## Commands That Never Write to Your User Folder

`python -m puppetking errors` and `python -m puppetking find-mod` launch the game with a temporary user folder of their own, inside their output folder. They read your mod list, your mod descriptors, and `pdx_settings.txt`, and never write to them, so an interrupted run leaves nothing to restore. If the computer or Python stops abruptly, a small `user` folder and a `_guardian_backup` folder can stay in the numbered folder of that launch: they only hold copies made for it, and you can delete them once the game is closed.

## Running Tests on a Separate Copy of the Game

To keep automated runs completely separate from your Steam installation and personal user folder, you can run them against a separate copy of the game:

1. Copy the game installation folder to another location (this is a manual copy; Puppet King does not copy the game for you).
2. Set `CK3_EXE` to the copy's `ck3.exe`, and create a folder for the test user files.
3. Give that folder to each launch: `user_dir=` in `Game.launch()` and `check_load()`, `--user-dir` for the `run`, `record`, `selfcheck`, `try-events`, and `mcp` commands, or `--ck3-user-dir` with pytest. The game then stores saves, settings, logs, and mods there (`-userdir=<folder>/`, `[T]` CK3 1.21.1.1, Windows 11), and Puppet King reads, backs up, and restores the same folder.
4. Do not rely on `userdir.txt`: a `userdir.txt` file placed next to `ck3.exe` or at the game root directory is ignored (`[T]` CK3 1.21.1.1, Windows 11).
5. To create a clean test save, launch the copy once with `-userdir=<that same folder>/ -skip -bookmark=<bookmark> -play=<title>` (without `-userdir=`, the game uses your normal user directory) (starts a new game without the main menu, `[T]` CK3 1.21.1.1, Windows 11), then save the game.

Example in PowerShell:

```powershell
$env:CK3_EXE = "C:/ck3-test/game/binaries/ck3.exe"
```

```powershell
python -m pytest --run-game --ck3-save MyMod_Test_1066_09_15 --ck3-user-dir C:/ck3-test/user
```

You can also pass `-userdir=<folder>/` as a game option and set `CK3_USER_DIR` to the same folder. One without the other is refused before the launch, unless it names the folder in Documents.

To [recover after a crash](#recovery-after-a-crash-or-interrupted-script), name the folder too: `python -m puppetking restore "<output>" --user-dir C:/ck3-test/user`.

## Cleaning Old Runs

Deleting the files of old runs is off by default and never touches guardian backups or a file Puppet King did not record. See [Disk Space and Old Runs](disk-space.md).

## Sessions Driven by an AI Agent

The optional MCP server uses the same guardian, with one output folder per session, and adds a separate process, the keeper, that closes the game and restores your files if the client or the server is killed. Some clients stop everything they started when they end; to outlive them, the keeper can be started by Windows itself, through Windows Management Instrumentation (WMI) and a short PowerShell command, which some security programs watch or block. If this fails, the answer to `launch_game` and `pilot_log.txt` say that the files would come back only at the next start of the server. In the real game, the files came back within 5 s after the client was closed, the client was killed, and the server was killed, once each `[T]` (24 December 2026, CK3 1.21.2). See [How the Keeper Outlives the Client](mcp.md#how-the-keeper-outlives-the-client). If you are playing your own game when a session ends, nothing is restored, then or when you quit: that would undo what you did. `pilot_log.txt` in the session folder gives the command to run. An agent can only start from the saves you allow and cannot send the console commands that save, load, or quit. See [What the Agent Cannot Do](mcp.md#what-the-agent-cannot-do) and [If Something Stops Suddenly](mcp.md#if-something-stops-suddenly).

## Network Traffic

Puppet King opens no network port: progress is shared through the `status.json` file, and the optional [MCP server](mcp.md) only talks to the client that starts it, through standard input and output. The only network traffic is the optional outgoing message to a Discord webhook, sent only when you set `PUPPETKING_DISCORD_WEBHOOK` or pass `discord_webhook=` to `Series` (see [Discord Webhook](timing.md#discord-webhook)).

## See Also

- [Documentation Index](README.md)
- [Getting Started](getting-started.md)
- [API Reference (`Guardian` and `Report`)](api.md#guardian-and-report)
- [Frequently Asked Questions](faq.md)
