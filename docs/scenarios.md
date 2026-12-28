# Testing a Mod Without Writing Code

A **scenario** is a small text file that describes a test: the save to start from, what to do in the game, and what must be true afterwards. Puppet King reads it, launches the game, runs the steps, checks the values, writes a report, and puts your files back. No Python needed.

See also [Getting Started](getting-started.md) (from the installation to a first result), [Testing a Mod with pytest](pytest.md) (tests written in Python), and the [Documentation Index](README.md).

## Let Puppet King Write the First Test

The quickest start: name your mod and a save, and Puppet King writes a test that works as it is.

```bash
python -m puppetking init --mod mod/my_mod.mod --save "MyMod_Test_1066_09_15"
```

- Not sure of the names? `python -m puppetking init` lists your mods, and [`python -m puppetking saves`](saves.md#list-your-saves) lists your saves.
- The file is named after the mod, here `my_mod.ck3test.toml`, and goes to the current folder, or to `--output FOLDER`. An existing file is never replaced.
- If your mod needs other mods, repeat `--mod` in load order, with your mod last.
- `--user-dir FOLDER` uses another CK3 user folder. Give the same option to `run`: the command shown at the end already has it.

Nothing is launched: the last line printed is the command that runs the test. It checks that the mod loads, then that 30 days pass, without an error that names one of its files. **A pass does not prove that the mod works**: errors that the game writes without the name of a file of the mod are not seen, and an event or a decision that did not happen in these 30 days was not tried. The end of the file has an example, in comments, that runs an effect and checks a value: replace it with your own.

## Your First Scenario

To write the file yourself:

1. Prepare a **throwaway save** that is not Ironman (see [Which Saves Work](saves.md#which-saves-work)), and close the game.
2. Create a text file whose name ends with `.ck3test.toml`, for example `gold_event.ck3test.toml`:

   ```toml
   name = "My event gives 100 gold"
   save = "MyMod_Test_1066_09_15"
   mods = ["mod/my_mod.mod"]

   [[step]]
   save = "before"

   [[step]]
   run = "run my_event.txt"

   [[step]]
   save = "after"
   expect = [
     { character = "player", field = "gold", change_from = "before", about = 100, tolerance = 1 },
   ]
   ```

3. Check the file. This does not launch the game:

   ```bash
   python -m puppetking run --check gold_event.ck3test.toml
   ```

4. Run it:

   ```bash
   python -m puppetking run gold_event.ck3test.toml
   ```

The result of each step is printed, and the saves and `report.md` go to `puppetking-results/gold_event/`. A ready-made file is in [`examples/scenarios/`](../examples/scenarios/sample_effect.ck3test.toml).

You can also [record a scenario](recording.md): type the commands in the game console, and Puppet King writes the file.

### How to Write the File

- One setting per line: `key = value`.
- Texts go between straight quotes: `"observe"`. Numbers, `true` and `false` do not.
- Write `[[step]]` on its own line before each step. The settings of the whole test (`name`, `save`, `mods`...) go **above** the first `[[step]]`.
- Each check goes between `{` and `}`, on **one line**, with a comma after it.
- Text after `#` is a comment.

This format is called [TOML](https://toml.io). If something is wrong, Puppet King refuses the file before launching the game, and gives the line and a fix:

```text
gold_event.ck3test.toml:9: unknown key "advanse" in this step
    advanse = 30
  fix: did you mean "advance"?
The game was not launched.
```

It then checks what the scenario needs on your computer: the starting save, the mods, and the files used by `run <file>`.

## The Whole Test

| Key | Meaning |
|---|---|
| `name` | Name of the test in reports. Default: the name of the file. |
| `description` | Free text for the people who read the file. |
| `save` | Starting save: its name in the `save games` folder, without `.ck3`. If you leave it out, pass `--save`. |
| `mods` | Mods to enable, as the descriptor files of the `mod` folder: `["mod/my_mod.mod"]`. |
| `ai` | `true` lets the AI characters act. Default `false`: the test is easier to repeat. |
| `fresh_save` | With pytest only, see [below](#running-scenarios-with-pytest). Default `true`. |

## Steps

Each `[[step]]` does **one** of these things:

| Key | What it does |
|---|---|
| `run = "run my_event.txt"` | Types a command in the game console. `run <file>` runs an effect file of the `run` folder of the CK3 user directory. |
| `advance = 30` | Advances 30 days. |
| `advance_to = "1066.12.1"` | Advances to a date (year.month.day). |
| `wait_for_text = "My Event"` | Advances day by day until the text is read on the screen. Needs `within_days = 30`, the limit. `every_days = 5` looks less often, which is faster. |
| `save = "after"` | Saves the game under this name, to check values in it. |
| `shortcut = "character_finder"` | Sends a [keyboard shortcut](keyboard.md) by its name. |
| `reload = true` | Goes back to the starting save. |

A step can also have a `name` (shown in reports), a `timeout` in real seconds (for `run`, `advance`, `advance_to`, `save` and `reload`), and checks in `expect`. A step with only `expect` is allowed.

`wait_for_text`, `reload` and `screen_contains` read the screen: they need `pip install "puppetking[screen]"`. `reload` also needs the English game interface.

## Checks

`expect` is a list of checks made after the action of the step. **A failed check does not stop the scenario**: every wrong value is listed at the end. A step that fails does stop it, because the next steps rely on it.

### Values in a Save

These checks read the latest save made by a step, so there must be one. First say what to read:

| Write | To read |
|---|---|
| `character = "player", field = "gold"` | A common value of a character: the one you play, or a character id (`character = 36884`). |
| `character = "player", path = ["alive_data", "gold", "value"]` | Any other value of a character. |
| `path = ["landed_titles", "landed_titles", 4001, "holder"]` | Any value of the save, from the outside in. See [How to Find a Path in a Save](saves.md#how-to-find-a-path-in-a-save). |

Fields: `gold`, `prestige`, `piety`, `stress`, `health`, `diplomacy`, `martial`, `stewardship`, `intrigue`, `learning`, `prowess` (base values, without the bonuses of traits), `culture`, `faith`, `dynasty_house` (ids), `alive` (`true` or `false`), `first_name`, `birth`, `death_date`, and `traits` (a list of names such as `"brave"`).

Then say what is expected, with one of:

| Write | The value |
|---|---|
| `equals = 100`, `not_equals = 100` | is, or is not, exactly this |
| `at_least = 100`, `at_most = 100` | is this number or more, or less |
| `between = [100, 200]` | is between the two numbers, both included |
| `about = 100, tolerance = 1` | is this number, give or take the tolerance |
| `contains = "brave"`, `not_contains = "brave"` | is a list (or a text) that contains this, or not |
| `exists = true` | is present in the save (`false`: absent). With `path` only |

And, if needed:

- `change_from = "before"` checks **how much the number changed** since an earlier save, instead of the number itself.
- `in_save = "before"` reads that save instead of the latest one.
- `label = "gold after the event"` names the check in reports.

### Console, Screen and Error Log

| Write | Passes when |
|---|---|
| `{ reply_contains = "ticked" }`, `{ reply_equals = "..." }` | The console replied this to the `run` of the same step. |
| `{ screen_contains = "My Event" }` | This text is on the screen within 10 seconds. |
| `{ no_new_errors = true }` | The game wrote nothing in `error.log` since the scenario started. The base game writes errors of its own, so this can fail without your mod: on CK3 1.21.2 with the AI on, it wrote 8 lines during each of two advances of 360 days `[T]`. After a long advance, use `no_mod_errors` instead. |
| `{ no_mod_errors = true }` | `error.log` has no error about a file of your `mods` since the game was launched: neither while loading, nor while one of their scripts ran. An error already reported by an earlier `no_mod_errors` check of the same scenario is not counted again; the same mistake made again later is. A line that they write with the `error_log` effect counts too. |

A reply check that fails with `could not be checked: debug.log is silent` says nothing about your mod: the game [stopped writing console replies](api.md#gameresponse), usually until it is launched again. Run the scenario again. Each scenario file has its own launch, so checks that read replies are safer in a short file, before any long advance. To check a result after a long advance, prefer a value read from a save.

## Running Scenarios

```bash
python -m puppetking run gold_event.ck3test.toml stress_event.ck3test.toml
```

You can give several files, or a folder. All files are checked before the first launch, then each one gets **its own launch of the game** and its own folder in `puppetking-results/`, with a `report.md`. The [HTML report](report.md) and its step-by-step replay are written only when pytest runs the scenarios. Loading takes one to three minutes per file.

| Option | Meaning |
|---|---|
| `--check` | Only check the files. Does not launch the game. |
| `--save NAME` | Starting save to use instead of the one in the files. |
| `--output FOLDER` | Folder for the reports and saves. Default: `puppetking-results`. |
| `--option=OPTION` | Extra option for the game. |
| `--user-dir FOLDER` | Existing CK3 user folder to use instead of the one in Documents, for example with [a separate copy of the game](safety.md#running-tests-on-a-separate-copy-of-the-game). |
| `--console-scancode CODE` | Code of the console key, when it is not the one left of `1`. Default: `0x29`. See [Keyboard Handling](keyboard.md#3-console-toggle-key-console_scancode-t). |
| `--wait MINUTES` | How long to wait while another program or you use the game. Default: `60`; `0` gives up at once. See [Sharing the Game](queue.md). |
| `--series NAME` | Name under which the durations are kept, for the [time estimates](timing.md). Default: `scenarios`. |
| `--no-failure-save` | Do not save the game when a scenario fails. |
| `--no-tiger` | Do not check the mod files with ck3-tiger, if it is installed, before the launch. See [Checking Before Each Launch](mods.md#checking-before-each-launch). |
| `--tiger-baseline FILE` | Show only the ck3-tiger remarks that are not in this record. |
| `--tiger-stop` | Do not launch the game when ck3-tiger has a new `error` or `fatal` remark, or could not check. Needs `--tiger-baseline`. |

The command returns `0` when every scenario passed, `1` when one failed, `2` when a file was refused or `--tiger-stop` stopped the run (nothing was launched), and `130` after Ctrl+C.

## Running Again After Each Change

While you write your mod, keep the game open and let the scenario run again each time you save a file:

```bash
python -m puppetking watch gold_event.ck3test.toml
```

After a change, Puppet King waits until the files are quiet (1.5 s), makes sure that the game read them again, goes back to the starting save, runs the scenario, and prints the result with the time it took. With a small mod, on one computer, the result of a scenario of 3 s came 48 to 59 s after the change, and about 3 minutes after it when the game had to be launched again (`[T]` CK3 1.21.2). A longer scenario takes that much more.

**It borrows your mouse.** Before each run but the first, the starting save is reloaded through the pause menu: the mouse is borrowed for a moment, a few times. If you are using it, the run waits until it has not moved for 10 s. `Pause` skips the run. This needs `pip install "puppetking[screen]"` and the English game interface.

| You change | What happens |
|---|---|
| An event, an on-action, an existing text file, an interface file | The game writes that it read the file again. Without that line, nothing is run and the game must be launched again. An interface file was read again with its window open, and once with its window closed (`[T]`). |
| A scripted effect, a scripted trigger, a decision | The scenario runs, and a line tells you that the game does not write that it read such a file. It did each time it was measured. |
| The scenario, or a `run/` file that it uses | The scenario runs again. A mistake in the scenario is shown and the game stays open. |
| A new, renamed, or deleted file, the `.mod` file, any other kind of file (traits, buildings, history, images...) | The game must be launched again: the command says for which file and why. The open game goes on using a deleted file (`[T]`). |
| `save`, `mods`, or `ai` in the scenario | The game must be launched again. |
| A file with a missing `{`, `}`, or quote | Nothing is run until you correct it, also after a new launch. It is shown in about 2 s. The game can accept such a file without a word, also at a new launch (`[T]`). Texts (`.yml`) are not checked. |
| A file, while the save is reloaded | The file is looked at before the run starts. |
| A file, during a run | The result is marked as not to be trusted, and the scenario runs once more. |

When the game must be launched again, press `Enter`, or add `--restart` to let it start by itself. Files that the game never reads, such as `.git`, `.vscode`, and temporary files, change nothing.

- **Files that already had a missing bracket or quote when you started**: they are shown as a `WARNING` and in each report, and the runs go on, since they may belong to a mod that is not yours.
- **Errors**: `no_mod_errors` looks at the errors of the present version of your files. The game writes an error only once, when it reads the file, so Puppet King remembers it until that file is read again. If you corrected an error by changing *another* file, save the file that has the error as well. A remark about the whole mod, without a file, such as `Variable 'x' is used but is never set`, comes back each time: it is shown once, and again if it was gone in between.
- **Reports and saves**: each run has its own `run-001`, `run-002`... folder with its `report.md`, in `puppetking-results/gold_event/`. Saves are next to them and start with the number of the run (`gold_event_r002_after.ck3`). Nothing is replaced, so they add up: see [Disk Space](disk-space.md). No save is made after a failure, and the durations are not kept for the [time estimates](timing.md).
- **The end**: press `Ctrl+C`, or close the game. It also ends after 30 minutes without a change. Your files are then put back, also if the window of the command is closed (see [Safety](safety.md)).
- **Options**: `--restart`, and `--save`, `--output`, `--option`, `--user-dir`, `--console-scancode`, and `--wait` as in `run`. The mod is not checked with ck3-tiger.
- The command returns `0` when it ended normally, whatever the results, `1` when the game did not start or did not close, `2` when something was refused, and `3` when the game was still in use after `--wait` (nothing was launched).

**Before you publish your mod, do a full run** with `python -m puppetking run`. A game that stays open does not show everything: errors that only come at startup, files read in another order, and the kinds of files listed above that need a new launch. `watch` tells you when an error of the last run did not come back: the game writes a script error each time the script runs (`[T]`, one error tried).

## Running Scenarios with pytest

If you already have [pytest tests](pytest.md), pytest finds the `*.ck3test.toml` files next to them:

```bash
python -m pytest --run-game --ck3-save MyMod_Test_1066_09_15 --ck3-mods mod/my_mod.mod
```

- **All tests share one game**, so the save and the mods come from the command line. If a scenario asks for another save, for a mod that is not enabled, or for `ai = true`, it fails with the option to pass, without launching the game for it.
- Before a scenario, the starting save is reloaded if an earlier test used the game. This needs the screen extra and takes [about 45 s to over a minute](pytest.md#cost-and-rule-of-thumb). Write `fresh_save = false` at the top of the file to continue from the state left by the previous test.
- Without `--run-game`, scenarios are skipped, but an invalid file is still an error: pytest can check your files on a computer that does not have the game.

## Help from Your Editor

A [JSON schema](../schemas/ck3test.schema.json) describes the format. Put this line at the top of a file, and editors that support it (for example VS Code with the *Even Better TOML* extension) suggest the keys and underline mistakes:

```toml
#:schema https://raw.githubusercontent.com/aThorigny/puppetking/main/schemas/ck3test.schema.json
```

The schema cannot see everything: `python -m puppetking run --check` is the reference.

## Limits

- **No variables, loops or conditions**, on purpose. When you need an `if`, write the test [in Python](pytest.md).
- A scenario can only type console commands and use the actions above. It cannot run Python code or a program. A console command can still change the game in any way: read a scenario you did not write before running it.
- Do not type `tick_day` or `save` with `run`: use `advance` and `save`, which wait for the game and keep track of the date. Puppet King refuses them, `save` even without a name, so that a scenario cannot write over one of your saves. It also refuses the commands that write a save under a name chosen by the game (`autosave`, `pause_and_save_on`), load another save, or close the game, on their own or after a `;`.
- `run <file>` must name a file inside the `run` folder: Puppet King refuses `..`, a drive or a path that starts with `/` or `\`.
