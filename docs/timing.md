# Timing a Series, Progress and Notifications

Long benchmark or test series can run for hours. Puppet King records how long each step takes, estimates how long the next run will take, shows the progress while it runs, warns when a step looks stuck, and can tell you when something fails, even on your phone.

Nothing here needs the game for reading: `estimate`, `timings` and `status` only read files.

Using the pytest plugin? You get all of this without writing any `Series` code: see [Timing and Progress](pytest.md#timing-and-progress).

See also the [API Reference](api.md#series) and the [Documentation Index](README.md).

## A Series in Five Lines

```python
from puppetking import Game, Series

with Series("bench-c1", scenarios=["c1-1066", "c1-1178"], output="runs/bench") as series:
    for name in series.scenarios:
        with series.scenario(name), Game.launch(name, output=f"runs/bench/{name}", series=series) as game:
            game.advance(365)
```

- A **series** is one named run of several **scenarios**, one after another.
- `Game.launch(..., series=series)` attaches the game: every completed step (`launch`, `load`, `run`, `response`, `advance`, `save`, `reload`, `close`, `step`) is written to the journal as soon as it ends, tagged with the series, run and current scenario.
- Leaving a scenario or the series writes a summary record with its outcome: `passed`, `failed` or `interrupted` (Ctrl+C).
- The steps of the current session are also available in Python as `game.timings`.

## The Timing Journal

Records are appended to one file per Windows user, shared by all your projects:

```text
%LOCALAPPDATA%\puppetking\timings.jsonl
```

Pass `journal=` to `Series` to use another file. The file is [JSON Lines](https://jsonlines.org/): one JSON object per line, UTF-8, schema `v: 1`. Fields:

| Field | Description |
|---|---|
| `v` | Schema version (`1`). |
| `id`, `parent` | Step number in the session (`0` for scenario and series summaries) and the enclosing `step` block, if any. |
| `at` | End time, local time with offset. |
| `series`, `run`, `scenario` | Series name, run id (start time, `YYYYMMDD-HHMMSS`) and scenario name. |
| `kind`, `label` | Step kind and a short label such as `advance 30` or `save my_test`. |
| `seconds`, `ok` | Duration and whether the step succeeded. |
| `game`, `pk`, `mods` | Game version (when known), Puppet King version, and a short hash of the mod list. |
| `days`, `seconds_per_day` | For `advance` steps. |
| `save`, `size_bytes` | Save name only (never a folder) and size, for save steps. |
| `outcome` | `passed`, `failed` or `interrupted`, for scenario and series summaries. |
| `slow` | `true` when the stall warning fired during the step. |

No private data is written: labels are cleaned of folder paths (your user name included), the save field keeps only the file name, and mods are reduced to a hash.

A line cut short by a crash is skipped when the journal is read, and the next record starts on a new line.

### CSV export

```bash
python -m puppetking timings --csv --output timings.csv
```

Columns follow the table above, in that order; missing fields are empty cells and `ok` is `true` or `false`. With `--output`, the file is UTF-8 with a BOM so that Excel and LibreOffice show accents correctly; without it, the CSV goes to the terminal without a BOM. Add `--journal PATH` to read another journal.

## Estimating a Series

```bash
python -m puppetking estimate --series bench-c1
```

```text
c1-1066: about 18 min (median of the last 5 runs)
c1-1178: about 23 min, rough estimate (2 runs)
outside scenarios: about 1 min
total: about 42 min
```

- Each scenario uses the **median** of its last 5 passed runs in the same series, so one slow run (a Windows update, another program) does not skew the estimate. Failed and interrupted runs are ignored. Two series that use the same scenario name never share measurements.
- 3 runs or more: "median of the last N runs"; 1 or 2 runs: "rough estimate"; none: "no estimate for NAME (never measured)". Nothing is made up: when any scenario was never measured, the total reads "at least ...", and "not known yet" when none of them was.
- The time spent outside scenarios in past runs (for example one shared launch) is added when it is known.
- Without `--scenario`, the scenarios of the last recorded run of the series are used. Repeat `--scenario NAME` to choose them. `--journal PATH` reads another journal.

In Python, `series.estimate()` returns the same result (see the [API Reference](api.md#seriesestimate)). The estimate is also printed when a series starts.

## Following a Running Series

At the start of each step, one short line is printed, for example:

```text
[2/5 c1-1178] advance 365 days - about 11 min left
```

Pass `printer=` to `Series` to send these lines somewhere else (any function that takes one string).

When the series has an `output=` folder, `status.json` is rewritten there at the start and end of every step, scenario and series. It is written to a temporary file then renamed, so a reader never sees half a file. Any program can read it; no server or network port is involved.

| Field | Description |
|---|---|
| `v` | Schema version (`1`). |
| `series`, `run` | Series name and run id. |
| `state` | `running`, `stalled` (see below), `finished` (the series ended normally, whatever the test outcomes), `failed` (the series itself raised an exception) or `interrupted` (Ctrl+C). |
| `pid`, `pid_started` | Python process id and its start time, to detect a run that died. |
| `updated` | Time of this update. |
| `scenario` | Current scenario: `name`, `index`, `total` (or `null` between scenarios). |
| `step` | Current step: `kind`, `label`, `started`, `expected_s` (usual duration, or `null`). |
| `done`, `failed`, `remaining` | Scenario counts. |
| `eta_s`, `eta_basis` | Seconds left (medians of the remaining scenarios plus what is left of the current one) and how it was computed, for example `median of 5 runs`; `null` when nothing is known. |

From another terminal:

```bash
python -m puppetking status runs/bench
```

```text
series: bench-c1 (run 20261217-221503): running
scenario: 2/5 c1-1178
step: advance 365 (started 2026-12-17T22:31:10+01:00, usually 11 min)
done: 1, failed: 0, remaining: 3
time left: about 34 min (median of 5 runs)
```

If the Python process that wrote the file is no longer alive (or its process id now belongs to another program), the command adds `stale: the run is no longer alive`. It exits with code 1 when the folder holds no readable `status.json`. In Python, `puppetking.read_status(folder)` returns the content as a dict with an extra `stale` flag, or `None`.

## Stall Warning

A step is abnormally long when it lasts more than **3 times** its usual duration **and** more than its usual duration **plus 2 minutes**. The usual duration is the median of the last 5 successful runs of the same step (same series, scenario, kind and label); for `advance`, the median time per game day times the number of days. Steps that were never measured get no warning.

When it happens, Puppet King warns once: one `WARNING:` line in the terminal, one line in `pilot_log.txt`, `state: stalled` in `status.json`, and a `stalled` event (below). Nothing is stopped: the usual timeouts, such as `load_timeout`, still decide. When the step ends, the state goes back to `running` and its journal record gets `slow: true`.

## Events and Milestones

Pass a function as `on_event` to be called at each event of the series:

```python
from puppetking import Series


def tell_me(event):
    print(event.kind, event.series, event.scenario, dict(event.data))


with Series("bench-c1", scenarios=["c1-1066"], on_event=tell_me, milestones=(25, 50, 75)) as series:
    ...
```

| Event | When | `data` |
|---|---|---|
| `series_start` | The series starts. | `estimate_s`, `lower_bound`, `estimate` (text), `scenarios` |
| `scenario_end` | A scenario ends. | `outcome`, `seconds` |
| `failure` | A scenario fails, or the series itself raises. | `outcome`, `seconds` |
| `stalled` | A step runs far longer than usual. | `kind`, `label`, `expected_s`, `threshold_s` |
| `milestone` | A chosen percentage of the series is done. | `percent`, `done`, `failed`, `eta_s` |
| `series_end` | The series ends. | `outcome`, `seconds`, `done`, `failed` |

Each event also has `series`, `run` and `scenario`. Events never hold a folder path. If your function raises, the error type is written to `pilot_log.txt` and the series goes on. The `stalled` event comes from a background thread while the step is still running: keep your function short, and protect any data it shares with your script.

Milestones are **off by default**. `milestones=(25, 50, 75)` turns them on with the percentages you choose (whole numbers from 1 to 99). Progress is measured on estimated time when every scenario has been measured, otherwise on the number of finished scenarios; it is checked each time a scenario ends, and each milestone fires once. Milestones need the list of scenarios: pass `scenarios=`, or run the series once so that its last run provides them; without it, no milestone fires. When they are off, the estimate line at the start of the series says how to turn them on.

## Discord Webhook

Puppet King can post a short message to a Discord channel when a series ends, fails or looks stuck, and at milestones when they are on. It reaches your phone with nothing else to install.

1. In Discord, open the channel settings, then **Integrations** > **Webhooks** > **New Webhook**, and copy the webhook URL. Use a private channel or server.
2. Set it in the `PUPPETKING_DISCORD_WEBHOOK` environment variable.

   For the current PowerShell session only:

   ```powershell
   $env:PUPPETKING_DISCORD_WEBHOOK = "https://discord.com/api/webhooks/..."
   ```

   Permanently for your Windows user (open a new terminal afterwards):

   ```powershell
   [Environment]::SetEnvironmentVariable("PUPPETKING_DISCORD_WEBHOOK", "https://discord.com/api/webhooks/...", "User")
   ```

3. Run your series as usual. Your own code may also pass `discord_webhook=` to `Series`, for example from a password manager; never write the address in your scripts.

**Treat this address like a password.** Anyone who has it can post in your channel. Never put it in a file under version control (scripts, `.env` files, `pyproject.toml`, `pytest.ini`). If it leaks, delete the webhook in Discord and create a new one. Note: gitleaks 8.30.0 with its default rules does **not** detect Discord webhook addresses, so do not count on a secret scanner to catch it.

What is sent: the series and scenario names, the step label, durations, the outcome and "see report.md" on failure. What is never sent: folder paths, error messages, file contents. Messages cannot ping anyone (`@everyone` in a name stays plain text).

What Puppet King does with the address: only addresses that start with `https://discord.com/api/webhooks/` or `https://discordapp.com/api/webhooks/` are accepted; the address is never written to `status.json`, the journal, `report.md`, `pilot_log.txt`, error messages or `repr()`. Messages are sent in the background with a 5-second timeout; a failure (no network, Discord down, rate limit) is written to `pilot_log.txt` without the address and ignored, so a notification never fails a series. At the end, the series waits at most 5 seconds for messages still being sent.
