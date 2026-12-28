# Checking and Following Values

Two tools built on [save reading](saves.md):

- **Snapshots** compare the values a test produced with a reference text file, so a test can check twenty values without twenty hand-written asserts.
- **Tracking** follows values over in-game time, for example the stress of a character over a year, and exports them as a CSV file or a chart.

Both work with saves only: they read what the game writes, not what the screen shows. See [Which Saves Can Be Read](saves.md#which-saves-can-be-read) first.

## Naming the Values to Read (`read_values`)

Both tools start from the same thing: a name for each value, and where it comes from.

```python
from puppetking import read_values

values = read_values("results/after_effect.ck3", {
    "gold": ("character", "player", "gold"),
    "diplomacy": ("character", 50001, "skills", "diplomacy"),
    "holder of the duchy": ("landed_titles", "landed_titles", 4001, "holder"),
    "number of traits": lambda save: len(save.character(50001).traits),
})
```

| Form | Reads |
|---|---|
| `("character", id, field)` | A field of the [`Character`](api.md#character) view. `id` is a character id or `"player"`. |
| `("character", id, "skills", name)` | One base skill. |
| `("character", id)` | Every field of the character, as a `dict` (for snapshots). |
| any other path | The raw value at that path, as with [`save.raw`](saves.md#reading-any-path-raw-raw_all-has-get). |
| a function | Whatever it returns; it receives the open [`Save`](api.md#save). |

A value that is not in the save raises `SavePathError`, with the closest keys. The game leaves some keys out at their default value, such as dread at 0 `[T]` (see [Values the Game Leaves Out](saves.md#values-the-game-leaves-out)). `Character` already covers this for gold, prestige, piety, and stress; for another key, use a function with a default:

```python
"dread": lambda save: save.get("living", 50001, "landed_data", "dread", default=0),
```

`"player"` needs a played character. In observe mode there is none, so give the id instead.

### Where Dread, County Control, and Prosperity Are

Puppet King has no shortcut for these three. The paths below were compared with the running game on CK3 1.21.2, from one save ([Measured Game Facts](measured-facts.md)). For another version, check them in one of your saves with [How to Find a Path in a Save](saves.md#how-to-find-a-path-in-a-save).

| Value | Path `[T]` | At 0 |
|---|---|---|
| Dread | `("living", <id>, "landed_data", "dread")` | Left out of the save: use a function with a default, as above |
| County control | `("county_manager", "counties", "c_<name>", "county_control")` | Written |
| Prosperity | `("county_manager", "counties", "c_<name>", "prosperity")` | Written |

Counties have no `development` key in a CK3 1.21.2 save `[T]`: a path that ends with it raises `SavePathError`.

## Snapshots

With the [pytest plugin](pytest.md), ask for the `ck3_snapshot` fixture:

```python
from puppetking import read_values


def test_my_event(game, ck3_snapshot):
    game.run("run start_my_event.txt")
    saved = game.save("after_event")
    ck3_snapshot(read_values(saved, {
        "gold": ("character", 50001, "gold"),
        "stress": ("character", 50001, "stress"),
        "traits": ("character", 50001, "traits"),
    }))
```

The first run fails, because there is no reference yet, and shows the values read. If they are right, write the reference:

```bash
python -m pytest --run-game --ck3-save MyMod_Test_1066_09_15 --ck3-update-snapshots
```

This creates `snapshots/<test file>/<test>.txt` next to the test file:

```text
# Puppet King snapshot, format 1
gold = 215.5
stress = 35
traits = ["brave", "compassionate", "charming"]
```

Commit it with your tests. From then on, the test fails when a value changes:

```text
2 difference(s) with the reference test_my_event.txt:
  gold: expected 215.5, got 315.5
  traits: missing ["charming"], new ["deceitful"]
```

**A reference is written only when you pass `--ck3-update-snapshots`.** Select the test with `-k` to update only that one, and read the change in `git diff` before you commit it.

### Accepting a Change Without Playing Again

When a check fails, the values read are also written to `puppetking-results/snapshots/`, in the same layout (the folder follows `--ck3-output`). After a long run, copy that file over the reference instead of running the game again. It is removed the next time the check passes.

### Several Checks in One Test

Give each one a name: `ck3_snapshot(values, "before")`, then `ck3_snapshot(values, "after")`.

### Choosing Values That Do Not Move on Their Own

Start from the same save, advance the same number of days, and keep to the values your mod changes. Gold, for example, moves with the monthly income. `tolerance` accepts a small difference, for every number or for one name:

```python
ck3_snapshot(values, tolerance={"gold": 5})
```

An update keeps the old number when the new one is within the tolerance, so the file changes only where something really changed.

### What Is Compared

- Every value must be in the reference, and every line of the reference must have a value.
- Lists are compared in order (unlike [`Save.diff`](saves.md#comparing-two-saves-savediff)); a `set` is sorted first.
- `1` and `1.0` are equal; `true` and `1` are not.
- A mapping, such as a whole character, gets one line per value: `me > skills > diplomacy = 8`.
- Lines starting with `#` are comments. An update does not keep them.

Outside pytest, call [`check_snapshot`](api.md#check_snapshot).

## Following Values Over Time

```python
from puppetking import Game, track_values

with Game.launch("MyMod_Test_1066_09_15", output="results") as game:
    track = track_values(
        game,
        {
            "stress": ("character", "player", "stress"),
            "gold": ("character", "player", "gold"),
        },
        days=360,
        every=30,
        csv="results/first_year.csv",
    )
track.to_svg("results/first_year.svg", title="First year")
```

The game advances 30 days at a time, and each point reads the values from a save: 13 points here, the start included. The last point is always exactly `days` days after the start.

In a script or a test, `track["stress"]` is the list of values and `track.dates` the dates:

```python
assert max(track["stress"]) < 100
```

### What It Costs

**Every point writes a full save of the game**, because that is the only exact source. On CK3 1.21.1.1 `[T]`, a save weighed 167 MB in 1066 and 336 MB in 1118, and reading a first character from it took 3.3 s and about 11 s. Writing the save comes on top: following values took 84 s for 4 points over 90 days, and 100 s for 6 points over 5 days, advances included (1066 save, 22 December 2026).

| Following one year | Points | Written to disk in total (1066 save) |
|---|---|---|
| `every=90` | 6 | about 1.0 GB |
| `every=30` (default) | 14 | about 2.3 GB |
| `every=7` | 54 | about 9 GB |
| `every=1` | 366 | about 61 GB, refused by default |

- Each save is **deleted as soon as it is read**, so only one is on disk at a time. Pass `keep_saves=True` to keep them; Puppet King then checks the free space before advancing, from the size of the first save.
- The number of saves is printed before the first one. Once the first point is read, its time and size are printed with an estimate for the rest. Later saves are larger (336 MB in 1118), so over a long period the real time is longer than the estimate. For example:

  ```text
  track: 13 points over 360 days, one full save each (deleted once read)
  track: the first point took 20 s (167 MB save); 12 more: about 4 min, plus the time to advance the game
  ```

- More than 100 points is refused before anything is sent to the game. Use a larger `every`, or raise `max_points` if you mean it.

### When Something Goes Wrong

- A wrong path stops the run at the first point, before any advance.
- If the run stops while the game is writing a save (a timeout, an unexpected date, Ctrl+C), that save is not deleted: the error gives its name, and Puppet King moves it to the output folder when the game closes. Delete it by hand.
- `csv=` is written point by point, so a run that stops half-way keeps what it read. The file is replaced if it exists.
- `"player"` is the character played at the first point, and stays that one. If the character dies, stress and gold have no value from then on: the cell is empty, the line of the chart stops, and one message says so. The heir is not followed instead.
- Long advances can stop on pending event windows: see [`Game.advance`](api.md#gameadvance).

### From Saves You Already Have

`track_saves` builds the same table without the game, from saves of the same campaign sorted by date:

```python
from pathlib import Path
from puppetking import track_saves

track = track_saves(
    Path("results").glob("checkpoint_*.ck3"),
    {"gold": ("character", 50001, "gold")},
)
track.to_csv("results/gold.csv")
```

### The CSV File and the Chart

The CSV file has the columns `date`, `day` (days since the first point), then one column per value. It opens in any spreadsheet that reads comma-separated UTF-8.

The chart is an SVG file, drawn without any extra package. It opens in a browser, in light or dark mode. Each value has its own panel and scale, so a stress of 80 and a gold of 9,000 stay readable together; rest the mouse on a point to read its date and value. Text and true/false values are in the CSV file only.

## See Also

- [Reading and Checking Saves](saves.md)
- [Testing a Mod with pytest](pytest.md)
- [Measured Game Facts](measured-facts.md#save-files-t)
- [API Reference](api.md#read_values)
