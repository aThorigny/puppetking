# Disk Space and Old Runs

A plain-text save weighs 167 MB at the start of a 1066 game and grows with the campaign, so an output folder that serves many runs fills up quickly. Puppet King can delete or compress the files of old runs. It never does so unless you ask: without the options below, nothing is deleted.

## See What Can Go

```bash
python -m puppetking clean puppetking-results --max-runs 5
```

This only shows the plan. Add `--apply` to do it:

```bash
python -m puppetking clean puppetking-results --max-runs 5 --apply
```

| Option | Effect |
|---|---|
| `--max-runs N` | Keep the files of the last `N` runs that left files. |
| `--max-age-days DAYS` | Delete the files of runs older than `DAYS` days. |
| `--max-size SIZE` | Delete the oldest files until the recorded ones fit in `SIZE` (for example `500MB` or `5GB`; 1 GB is 1024 MB, as in Windows Explorer). Within a run, saves go before captures. |
| `--compress` | Replace the text saves of earlier runs with `.ck3.gz` archives. |
| `--keep PATTERN` | Leave files with a matching name alone, for example `--keep "baseline_*"`. Repeat for several patterns. |
| `--apply` | Do it. Without this option, only the plan is shown. |

Each limit applies on its own: a file goes as soon as one of them says so. The command compresses first, then deletes for `--max-size`, so it can delete less than the plan showed, never more. Every deletion is written to `pilot_log.txt`. The command returns `1` when nothing could be done, or when a file it should have deleted or compressed was left alone.

All the games launched by one Python process count as one run.

Give the folder that holds the saves themselves. `python -m puppetking run` and `record` make one subfolder per scenario or recording, and the [MCP server](mcp.md) one per session: a cleanup of the parent folder does not look inside them, so clean each one, or delete by hand those you no longer need.

## Clean Before Each Launch

With pytest, add the limits to the command, or to `addopts` in your pytest configuration:

```bash
python -m pytest --run-game --ck3-save MyMod_Test_1066_09_15 --ck3-max-runs 5 --ck3-max-size 5GB
```

The options are `--ck3-max-runs`, `--ck3-max-age-days`, `--ck3-max-size` and `--ck3-compress`. In a script, pass a policy:

```python
from puppetking import CleanupPolicy, Game

policy = CleanupPolicy(max_runs=5, max_size="5GB", keep=("baseline_*",))
with Game.launch("MySave_1066_09_15", output="results", cleanup=policy) as game:
    ...
```

The cleanup runs just before the launch, so the new run comes on top of the limits. A problem during the cleanup is written to `pilot_log.txt` and never stops the run.

## What Is Never Deleted

A cleanup can only delete files that Puppet King recorded when it wrote them: saves made with `Game.save` (failure saves included), captures of a failed wait, and its own archives. They are listed in `puppetking-files.jsonl` in the output folder, with their size, modification time and file id. A file that no longer matches its line is left alone. A copy is never the recorded file, even with the same name, size and date: copying an output folder elsewhere, or putting back a copy of a save, makes its files yours.

These are never touched:

- **Copies of your own saves.** While `_guardian_backup` holds anything, the whole folder is left alone: a session is running, or an earlier one was not restored (see [Recovery After a Crash](safety.md#recovery-after-a-crash-or-interrupted-script)).
- **Files Puppet King did not record**: anything you copied there, saves from versions without this record, and saves the guardian moved out of `save games` at the end of a run, because one of them could be yours. Delete them by hand if you do not need them. The plan lists the saves among them.
- **Files kept aside for you**: the `<name>_kept1.ck3` saves and the `_replaced_by_restore` folder (see [Files Already in the Output Folder](safety.md#files-already-in-the-output-folder)). `puppetking-saves.json`, described there, only decides which save a new one of the same name may replace; a cleanup never reads it.
- **The images of `report.html`**, in `report-files`. The next run replaces those of the same tests; delete the folder by hand to free the rest.
- **The results of earlier runs**, `results-<date>.json`: a few kilobytes each, kept so that you can [compare two runs](report.md#compare-two-runs).
- **The most recent run**, whatever the limits: `report.md` and `report.html` link to its files.
- **Runs that may still be going on**: the Python process that wrote the files is alive, or the files come from another computer.
- **Links and junctions**, what they point to, and files that also exist under another name.
- **Anything outside the output folder.** `save games` and the root of a drive are refused.

A file open in another program is left alone and the others are still cleaned. Two cleanups never run at the same time in one folder. If a game starts in the folder during a cleanup, the cleanup stops.

To protect a file for good, rename it, or move or copy it to another folder: a file under another name, or a copy, is not recorded. Moving the whole output folder to another drive also copies its files, so a cleanup no longer touches the old runs there: delete them by hand.

## Compressed Saves

`--compress` turns `checkpoint.ck3` into `checkpoint_<run>.ck3.gz`, a plain gzip file with the exact bytes of the save. The save is deleted only after its archive was read back in full and found identical. If the computer stops in the middle, the save, a complete archive, or both are still there, and the next `--compress` finishes the work.

Only text saves and uncompressed binary saves are compressed: saves made from the pause menu are zip files already. On real CK3 1.21.1.1 saves `[T]`, a 167 MB save took 11.6 MB (2.1 s to compress, 0.6 s to unpack) and a 336 MB save 36.6 MB (5.3 s and 1.0 s). The game loaded an unpacked save normally.

Neither the game nor `Save.open` reads an archive. Unpack it first; the archive is kept:

```bash
python -m puppetking unpack puppetking-results/checkpoint_20261222-101500-4242.ck3.gz
```

The unpacked save is yours: no cleanup touches it.

## See Also

- [Documentation Index](README.md)
- [Save Safety and Crash Recovery](safety.md)
- [API Reference](api.md#cleanup)
