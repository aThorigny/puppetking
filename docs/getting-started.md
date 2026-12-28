# Getting Started: a First Test of Your Own Mod

This guide goes from a computer without Python to a first result on your mod. You type a few commands, and Puppet King writes the test: no Python code, no Git, nothing to download from GitHub.

1. [Install Python](#1-install-python)
2. [Install Puppet King](#2-install-puppet-king)
3. [Check your computer](#3-check-your-computer)
4. [Choose a save](#4-choose-a-save)
5. [Write the test](#5-write-the-test)
6. [Run it](#6-run-it)
7. [Read the result](#7-read-the-result)

Something went wrong? See [When It Does Not Work](#when-it-does-not-work).

## Before You Start

You need:

- **Windows**. Puppet King was measured on Windows 11.
- **Crusader Kings III**, installed and started at least once.
- **Your mod**, visible in the CK3 launcher. A mod installed from the Steam Workshop can be used too.

What Puppet King does not do:

- **No Ironman**: the game does not allow console commands there, and Ironman saves are refused.
- **No multiplayer**: Puppet King cannot tell a multiplayer game from another, so keep it out of them yourself.
- **No Steam achievements during a test**: the game runs in debug mode. Your own games are not affected.
- **Windows only**: no macOS, no Linux.

Your files are safe: the save that a test starts from, your autosaves, your settings, and your mod list are copied before the test and put back after it (see [Save Safety and Crash Recovery](safety.md)).

## 1. Install Python

Open a terminal: press the Windows key, type `cmd`, and press Enter. A window named **Command Prompt** opens: type the commands of this guide there, and press Enter after each one.

First, see if Python is already there:

```bat
python --version
```

If it answers `Python 3.11` or a higher number, go to [step 2](#2-install-puppet-king). If it answers a lower number, says that `python` is not recognized, or opens the Microsoft Store:

1. Go to [python.org/downloads](https://www.python.org/downloads/), download the **Python install manager** for Windows, and install it.
2. Close the Command Prompt, open a new one, and type:

   ```bat
   py install 3.14
   ```

   If it asks a question, type `y` and press Enter. Wait until the line where you type comes back.

3. Close the Command Prompt, open a new one, and check it with `python --version`. A good answer:

   ```text
   Python 3.14.11
   ```

Puppet King is tested with Python 3.11 to 3.14.

## 2. Install Puppet King

Make a folder for your tests, and go into it:

```bat
mkdir ck3-tests
cd ck3-tests
```

Then make a **virtual environment**, a private copy of Python for this folder, and turn it on:

```bat
python -m venv .venv && .venv\Scripts\activate
```

This can take a minute. The line where you type now starts with `(.venv)`. Install Puppet King in it:

```bat
python -m pip install puppetking
```

A good result ends with `Successfully installed puppetking-` and a version number, `0.5.0` or higher.

**When you come back another day**, open a Command Prompt and turn the environment on again first:

```bat
cd ck3-tests
.venv\Scripts\activate
```

## 3. Check Your Computer

```bat
python -m puppetking doctor
```

It does not start the game. A good result starts with three `[OK     ]` lines:

```text
[OK     ] ck3.exe: C:\Program Files (x86)\Steam\steamapps\common\Crusader Kings III\binaries\ck3.exe
[OK     ] user directory: C:\Users\you\Documents\Paradox Interactive\Crusader Kings III
[OK     ] saves: 2 usable out of 3 (python -m puppetking saves lists them)
```

- `[MISSING]` for `pillow`, `numpy`, `windows-capture` and `winocr` is **normal**: they are only needed to read the screen, and this guide does not use them.
- `[MISSING]` for `ck3.exe` or `user directory`: see [The game is not found](#the-game-is-not-found).

[Checking Your Setup](setup-checks.md) explains every line.

## 4. Choose a Save

A test starts from one of your saves. The best one is made for that: in the game, start a new game **without Ironman**, save it under a clear name, such as `MySave_1180_03_02`, and quit. In the CK3 launcher, turn on only the mods of your test before you start that game, or none: a save made with other mods may not load the same way without them. Then list your saves:

```bat
python -m puppetking saves
```

```text
Saves in C:\Users\you\Documents\Paradox Interactive\Crusader Kings III\save games, newest first:

  2026-12-23 18:40  usable   MySave_1180_03_02
  2026-12-20 21:05  refused  my_ironman_game
      Ironman save (kind 03, compressed binary): the game does not allow console commands in Ironman; make a save from a non-Ironman game

1 usable out of 2.
Give one of these names to --save, between quotes if it has spaces.
```

Keep the name of a `usable` save for the next step. `usable, not readable by Save.open` is fine too.

### Which Saves Work

| Save | Can a test start from it? |
|---|---|
| Saved from the pause menu, without Ironman | Yes |
| Autosave, without Ironman | Yes |
| Ironman | No |

[The full table](saves.md#which-saves-work) gives the formats, and says which saves Puppet King can also read by itself.

## 5. Write the Test

See how your mod is named:

```bat
python -m puppetking init
```

```text
say which mod to test with --mod. Your mods:
  mod/my_mod.mod  My Mod

For example:

  python -m puppetking init --mod mod/my_mod.mod --save NAME

Nothing was written.
```

Type the example of the last lines, with your mod and the name of your save:

```bat
python -m puppetking init --mod mod/my_mod.mod --save "MySave_1180_03_02"
```

```text
Written: C:\Users\you\ck3-tests\my_mod.ck3test.toml
It checks that the mod loads and that 30 days pass without an error in its files.

To run it, close Crusader Kings III, then:

  python -m puppetking run my_mod.ck3test.toml
```

If your mod needs other mods, give them all, in load order, with yours last: `--mod mod/other.mod --mod mod/my_mod.mod`.

## 6. Run It

Before you start:

- **Close the game.** Puppet King starts it itself.
- **Loading takes time.** Loading a save took 55 seconds in one measurement `[T]` (CK3 1.21.1.1); plan several minutes for the whole test, and more with large mods or on an older computer. Nothing new is written in the terminal while the game loads.
- **You can keep using the mouse and the keyboard** in other windows: the game loads and plays in the background `[T]` (CK3 1.21.1.1). Do not type in the game window, and leave the terminal open until the end.

```bat
python -m puppetking run my_mod.ck3test.toml
```

The first line, about an estimated duration and milestones, is not a problem: ignore it. A good result ends like this, and the game closes by itself:

```text
PASSED First test of My Mod
  [passed ] step 1: The mod loads without errors (0.0 s)
  [passed ] step 2: 30 days pass without errors (13 s)
[1/1 First test of My Mod] close
Report: puppetking-results\my_mod\report.md
1 passed, 0 failed
```

To stop before the end, press `Ctrl+C` in the terminal: the game is closed and your files are put back.

## 7. Read the Result

**`PASSED`**: the game loaded your mod and played 30 days without reporting an error in one of its files. This does not prove that the mod works: an event or a decision that did not happen in these 30 days was not tried.

**`FAILED`** with `errors of the mods`: the game found a mistake. The line gives the file of your mod, and the line in it:

```text
FAILED First test of My Mod
  [failed ] step 1: The mod loads without errors (0.0 s)
  ...
    1. errors of the mods: expected none, got 1 error(s) in error.log: ... "Unknown effect: add_goldd, near line: 7" in file: "events/my_events.txt" near line: 7
```

Correct the file, then type the same `run` command again. A mistake made while loading fails step 1 only: step 2 fails for the errors that came after it.

`FAILED` with another message is not always about your mod: see [When It Does Not Work](#when-it-does-not-work).

Everything the test wrote is in `puppetking-results\my_mod`. Open `report.md` there with Notepad: it has the result, the commands sent to the game, and all the errors that the game wrote, also those of the base game.

### What Next?

- **Test something of your own**: open `my_mod.ck3test.toml` with Notepad. The end of the file has an example, in comments, that runs an effect and checks the gold of your character. [Testing a Mod Without Writing Code](scenarios.md) lists everything you can write there.
- **See only the errors that your mod adds**, without loading a save: [`python -m puppetking errors`](mods.md#showing-only-the-new-errors).
- **Get ready for the next game update**: [When Crusader Kings III Updates](game-updates.md).
- **Write tests in Python**: [Writing a Script in Python](scripts.md) and [Testing a Mod with pytest](pytest.md).
- Browse all the guides in the [Documentation Index](README.md).

## When It Does Not Work

Two commands help with most problems.

**Is it Puppet King or my mod?** This one tries each part of Puppet King in the real game, with a table of what works:

```bat
python -m puppetking selfcheck --save "MySave_1180_03_02"
```

Close the game first, allow several minutes, and leave the computer alone until the end. Your current mod list is loaded too: to leave your mods out, choose a playset without mods in the launcher first. See [Check that everything works in the game](setup-checks.md#check-that-everything-works-in-the-game).

**I want to report a problem.** This one prepares one file to attach to a [bug report](https://github.com/aThorigny/puppetking/issues/new/choose), from the folder of the test:

```bat
python -m puppetking support-file puppetking-results\my_mod
```

Nothing is sent. Run it soon after the problem, before you start the game again, and read the files of the zip before you share it. See [How do I report a problem?](faq.md#how-do-i-report-a-problem)

### `python` or `pip` Is Not Found

- **`python` is not recognized, or opens the Microsoft Store**: close the Command Prompt and open a new one. If nothing changes, press the Windows key, type `Manage app execution aliases`, open it, and check that the lines about Python are on. Then do [step 1](#1-install-python) again.
- **`python --version` still shows an old number**: another Python comes first. In step 2, type `py -3.14 -m venv .venv && .venv\Scripts\activate` instead. Once `(.venv)` is shown, `python` is the right one.
- **`py install` answers `can't open file`**: an older Python launcher is in the way. In **Installed apps**, look for `Python launcher` and uninstall it.
- **`pip` is not recognized**: type `python -m pip` instead of `pip`.
- **`No module named puppetking`**: the environment is off. Go to your `ck3-tests` folder and type `.venv\Scripts\activate`.
- **`activate` is refused because running scripts is disabled**: you are in PowerShell. Open a Command Prompt instead (`cmd`, as in [step 1](#1-install-python)).
- **`invalid choice: 'saves'` or `'init'`**: your version is older than this guide. Type `python -m pip install --upgrade puppetking`.

### The Game Is Not Found

- **`ck3.exe` is `[MISSING]`**: give its place, without quotes, then run `doctor` again. The setting lasts until you close the terminal.

  ```bat
  set CK3_EXE=D:\SteamLibrary\steamapps\common\Crusader Kings III\binaries\ck3.exe
  ```

- **`user directory` is `[MISSING]`**: start the game once, and quit. It creates the folder.
- **`init` does not list your mod**: it reads the `mod` folder of the user directory, where the CK3 launcher writes a `.mod` file for each mod. Open the launcher and check that the mod is there.

### The Save Is Refused

`python -m puppetking saves` gives the reason under each refused save. An Ironman save can never be used, and cannot be converted: start a new game without Ironman. If the message says that the save is not found, copy its name from that list, without `.ck3`.

### The Game Is Already Running

`Waiting for the game`, then `already running`, means that Puppet King starts nothing for now, to leave your own game alone. Quit the game: the test starts two minutes later (see [Sharing the Game Between Programs](queue.md)). If no game is open on the screen, look for `ck3.exe` in the Task Manager: a game that is still closing counts.

### The Console Does Not Open

`command not received by the game` right after the game has loaded often means that another key opens the console on your keyboard. By default, Puppet King uses the key left of `1`. [Find the code of your key](keyboard.md#find-the-code-of-your-console-key), then add it to the command:

```bat
python -m puppetking run my_mod.ck3test.toml --console-scancode 0x2B
```

### `debug.log` Is Silent

The game sometimes stops writing the log in which Puppet King reads its answers. This says nothing about your mod. Puppet King goes on without that log when it can; otherwise the message says so. Run the test again: each run starts the game anew, with a new log.

### The Antivirus Shows a Warning

Puppet King types commands into the window of the game, as a program that drives another one does, and some security programs may distrust that. It is plain Python code, without any `.exe` file, and [Security Policy](../SECURITY.md#transparency-about-windows-hooks-and-input-injection) says what it does and when. Do not turn your antivirus off. Check that the warning names the Python of your `ck3-tests` folder, and [open an issue](https://github.com/aThorigny/puppetking/issues/new/choose) with the exact text of the warning.

### My Files Were Not Put Back

This can happen when the computer stops during a test. The next test is then refused, and the message gives the command to type. Close the game, then see what would change:

```bat
python -m puppetking restore puppetking-results\my_mod
```

If the list is right, do it:

```bat
python -m puppetking restore puppetking-results\my_mod --apply
```

If you played since, read [Recovery After a Crash](safety.md#recovery-after-a-crash-or-interrupted-script) first: it says where your newer files go.

## Looking for Something Else?

Parts of this page moved to their own guides:

- <a id="2-check-your-environment-with-doctor"></a><a id="check-that-everything-works-in-the-game"></a>[Checking Your Setup](setup-checks.md): every line of `doctor`, and the steps of `selfcheck`.
- <a id="list-your-saves"></a><a id="how-to-get-a-readable-save"></a>[Which Saves Work](saves.md#which-saves-work): formats, the `saves` command, and how to get a readable save.
- <a id="3-run-your-first-script"></a><a id="4-where-to-find-the-produced-files"></a><a id="5-test-an-effect-file"></a>[Writing a Script in Python](scripts.md): a first script, the files it writes, and testing an effect file.
- <a id="prerequisites"></a><a id="1-install-puppet-king"></a>[Extras](scripts.md#optional-extras): screen reading, pytest, and the MCP server.
