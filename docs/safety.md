# Save Safety and Crash Recovery

Automated runs modify game state, rotate autosaves, and update launcher metadata. Puppet King's `Guardian` isolates your personal saves from every automated session.

## Pre-Launch Safety Checks

Before copying any files or starting `ck3.exe`, `Game.launch()` refuses to proceed if:

1. **CK3 is already running** (`is_game_running()`): prevents interfering with an active manual session.
2. **The target save is Ironman or binary**: `save_date()` checks for a plaintext `meta_date=` header. Console commands are disabled in Ironman saves, so Puppet King rejects them upfront.
3. **`output` is inside `save games`**: placing session outputs inside `save games` would pollute your save list and trigger Steam Cloud uploads.
4. **Low free disk space**: free space on the `output` drive must be at least twice the total size of the files to back up (CK3 saves can exceed 100 MB each).
5. **An un-restored backup exists**: if `<output>/_guardian_backup/snapshot.json` already exists from an interrupted run, `Guardian.protect()` raises `FileExistsError` rather than overwriting your previous backup.

## What Is Backed Up and Restored

Before launch, `Guardian.protect()` records the size and timestamp of every file in `save games` and copies:

- the loaded save file,
- all `autosave*.ck3` files,
- `last_save.ck3`, `continue_game.json`, `pdx_settings.txt`, `dlc_load.json`, and `console_history.txt`.

When `game.close()` runs (automatically on exiting the `with` block):

1. It waits for CK3 to exit and verifies that no other `ck3.exe` is running.
2. Any new saves created during the run are moved out of `save games` into `output`.
3. Every backed-up file that changed or disappeared is copied back in place.
4. Any pre-existing uncopied save that unexpectedly changed or disappeared is recorded in `game.report.anomalies`.
5. If `game.report.anomalies` is empty, `_guardian_backup/` is deleted automatically.

## Recovery After a Crash or Interrupted Script

If your Python script was killed before `game.close()` ran (or if `close()` refused to restore because another CK3 window was open), your backups remain intact in `<output>/_guardian_backup`.

1. Make sure Crusader Kings III is completely closed.
2. Run the following snippet in Python:

```python
from puppetking import Guardian, find_user_dir

report = Guardian.resume(find_user_dir(), r"<output>\_guardian_backup").restore(r"<output>")
print(report)
```

3. Verify that `report.anomalies` is empty, then delete `<output>/_guardian_backup`.

## See Also

- [Documentation Index](README.md)
- [Getting Started](getting-started.md)
- [API Reference (`Guardian` and `Report`)](api.md#guardian-and-report)
- [Frequently Asked Questions](faq.md)
