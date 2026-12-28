# Reading and Checking Saves

Puppet King can open Crusader Kings III save files directly in Python, without launching the game: read the header, look up any raw path, inspect a character, run soft checks that report every failure together, and compare a block across two saves.

This page also says [which saves can start a test](#which-saves-work), and how to list yours.

All save-reading classes (`Save`, `Character`, `Save.diff`, and `soft_checks`) use only the Python standard library and import no Windows-only module, so they work offline on any platform.

To compare many values with a reference file or follow them over time, see [Checking and Following Values](values.md).

See also the [API Reference](api.md#save), [Measured Game Facts](measured-facts.md#save-files-t), and the [Documentation Index](README.md).

## Which Saves Work

Crusader Kings III writes saves in several formats, marked by a two-character **kind** in the file header (`[T]` CK3 1.21.1.1; see [Measured Game Facts](measured-facts.md#save-files-t)). `Game.launch()` accepts normal non-Ironman saves, including binary autosaves, while `Save.open()` only reads plain-text saves. Any kind not listed here is refused at launch:

| Save | Kind | `Game.launch` | `Save.open` |
|---|---|---|---|
| Written by `game.save()` or the console `save <name>` with `-debug_mode` (`[T]` CK3 1.21.1.1) | `00` (plain text) | Yes | Yes |
| Pause menu **Save Game**, with or without `-debug_mode` (`[T]` CK3 1.21.1.1) | `02` (text in a zip) | Yes | Yes |
| Yearly autosave from a game run without `-debug_mode` (`[T]` CK3 1.21.1.1, one case measured) | `01` (binary) | Yes | No |
| Ironman (`[T]` CK3 1.21.1.1, one case measured) | `03` (binary in a zip) | No | No |

Saves written by `game.save()` are always readable (`[T]` CK3 1.21.1.1).

### List Your Saves

You do not have to know the kind of your saves. This command lists them, newest first, and says which ones can start a test:

```bash
python -m puppetking saves
```

```text
Saves in C:\Users\you\Documents\Paradox Interactive\Crusader Kings III\save games, newest first:

  2026-12-23 18:40  usable                             MySave_1180_03_02
  2026-12-23 18:12  usable, not readable by Save.open  autosave
  2026-12-20 21:05  refused                            my_ironman_game
      Ironman save (kind 03, compressed binary): the game does not allow console commands in Ironman; make a save from a non-Ironman game

2 usable out of 3.
```

It uses the same check as `Game.launch()`, reads only the start of each file, changes nothing, and also works while the game is open. It shows the 20 newest saves: `--all` shows the rest. `--user-dir FOLDER` looks in another CK3 user folder. Saves in subfolders of `save games`, and saves kept only in Steam Cloud, are not listed. A save kept only in OneDrive is listed as `not downloaded`: looking at it would download it. The exit code is `1` when there is no save at all.

### How to Get a Readable Save

If you only have a binary autosave (kind `01`), you can turn it into a readable save in two ways (`[T]` CK3 1.21.1.1, one case measured, with the autosave loaded in `-debug_mode`):

1. **In the game:** load the save, open the pause menu, and click **Save Game**. This writes a readable kind `02` save.
2. **With Puppet King:** launch the save with `Game.launch()` and call `game.save("name")`. This writes a readable kind `00` save in your `output` folder:

   ```python
   from puppetking import Game

   with Game.launch("autosave", output="results") as game:
       game.save("readable_save")
   ```

An Ironman save does not work with either `Game.launch()` or `Save.open()`, and Puppet King cannot convert it because the debug console is disabled in Ironman: start from a non-Ironman game instead.

## Which Saves Can Be Read

Puppet King only reads **non-Ironman plain-text saves** (plain Paradox text on disk, kind `00` `[T]` CK3 1.21.1.1, or plain Paradox text inside a zip container, kind `02`, which is what the pause menu's **Save Game** writes with or without `-debug_mode`, `[T]` CK3 1.21.1.1, 20 December 2026).

- **Ironman saves are not supported.** Ironman disables the debug console and uses Paradox's binary save format, so Ironman saves can neither be driven by `Game.launch()` nor opened with `Save.open()`.
- **Binary saves (kind `01`) are refused by `Save.open()`.** `Game.launch` accepts them (see [`Game.launch`](api.md#gamelaunch)). When CK3 runs without `-debug_mode`, its yearly autosave was measured as Paradox binary format (kind `01`, 98 MB, `[T]` CK3 1.21.1.1), not plain text. `Save.open()` rejects any binary or Ironman save with `SaveFormatError`, whose message names the kind and links to [Which Saves Work](#which-saves-work). Saves made from the pause menu are kind `02` and readable; an Ironman save was kind `03` (binary in a zip) and is refused (`[T]`, 20 December 2026).
- **How to get a readable save:** saves written through Puppet King (`game.save(...)`) or via the console `save <name>` in `-debug_mode` are plain Paradox text (kind `00`, `[T]` CK3 1.21.1.1). See [Which Saves Work](#which-saves-work) for how to get a readable save and how Puppet King launches CK3 in `-debug_mode`.

## Opening a Save and Reading Metadata (`Save.open` and `meta`)

Open a save inside a `with` block so the game state and block index cache are released as soon as you leave it:

```python
from puppetking import Save

with Save.open("results/checkpoint_t0.ck3") as save:
    print(save.meta.date)               # "1066.9.15"
    print(save.meta.version)            # "1.21.1.1"
    print(save.meta.save_game_version)  # 21
    print(save.meta.player_name)        # "Duke Aldric"
    print(save.meta.title_name)         # "Duchy of Valmont"
    print(save.size, save.compressed)   # uncompressed gamestate size in bytes, bool
```

`Save.open()` validates the 24-byte `SAV` header line (`[T]` CK3 1.21.1.1) and parses **only** the `meta_data` block. It does not read or decompress the rest of the save on open, keeps no file handle open, and never memory-maps the file.

For keys not exposed directly on `save.meta`, read `save.meta.raw`, which is the full parsed `meta_data` `Block` (for example `save.meta.raw.get("ironman")` or `save.meta.raw.get("mods")`). In observe mode, `meta_player_name` is empty (`[T]` CK3 1.21.1.1) and `save.player_id` is `None` because the game writes `played_character.character=4294967295` (`[T]` CK3 1.21.1.1).

`Save.open()` raises `FileNotFoundError` if the file does not exist, or `SaveFormatError` if the header is missing or malformed, the file is truncated, `meta_data` is absent, binary/Ironman content is detected, or a zip save unpacks to more than 100 times its size (real ones unpack to about 10 times).

## Reading Any Path (`raw`, `raw_all`, `has`, `get`)

When you need a value that has no dedicated view — a landed title, a dynasty house, a mod variable, or a sub-key inside a character — pass its path segments to `save.raw(...)`:

```python
with Save.open("results/checkpoint_t0.ck3") as save:
    gold = save.raw("living", 50001, "alive_data", "gold", "value")
    diplomacy = save.raw("living", 50001, "skill", 0)
    title_key = save.raw("landed_titles", "landed_titles", 4001, "key")
    char_block = save.raw("living", 50001)  # a Block
```

Path rules:

- Each segment is a `str` key or an `int` list index. When an `int` is given at a block level (such as `50001` under `living`), it is looked up as `"50001"`.
- Dotted strings are not split, because Paradox keys can contain dots (such as dates).
- Only the blocks along the path are indexed lazily (and cached until the `with` block exits), and only the target value (or the first list encountered on the path) is parsed.

Related helpers:

- **`save.raw_all(*path)`**: returns a `list` of every value matching the final key in order. Some top-level keys repeat in CK3 saves, such as `triggered_event` (`[T]` CK3 1.21.1.1); `save.raw()` raises `SavePathError` suggesting `raw_all()` when a key appears more than once.
- **`save.has(*path)`**: returns `True` if `path` resolves to at least one value, `False` on `SavePathError`.
- **`save.get(*path, default=None)`**: returns the single value at `path`, or `default` on `SavePathError` while locating it (still raises `SavePathError` if the final key repeats).

None of these helpers swallow `SaveFormatError` or `TypeError`. When a key is missing, `SavePathError` reports the full path, where the lookup stopped, and up to 10 closest keys at that level.

### How to Find a Path in a Save

Because plain-text `.ck3` saves are readable Paradox script:

1. Open the `.ck3` save in a text editor that handles large files (167–336 MB).
2. To find the played character's id, search for `played_character=` and read its `character=<id>` entry (`[T]` CK3 1.21.1.1) — or read `save.player_id` in Python.
3. Search for `<id>={` inside `living={` (or inside `dead_unprunable={` for dead characters kept by the game; `characters={` holds no character, `[T]` CK3 1.21.1.1).
4. Note the enclosing block names from top level down to the key you want. Those names become the arguments to `save.raw(...)`.

You can also inspect keys interactively from Python (`list(save.raw("living", 50001).keys())`), or run [`Save.diff`](#comparing-two-saves-savediff) on a before/after pair to see which exact paths changed.

## Reading a Character (`character` and `player_id`)

`save.player_id` reads `played_character.character` (`[T]` CK3 1.21.1.1) and returns the played character's `int` id, or `None` when it is absent or holds `4294967295`, which the game writes in observe mode (`[T]` CK3 1.21.1.1).

`save.character(char_id)` looks up `char_id` (`int` or numeric `str`) in `living` first, then `dead_unprunable` (`[T]` CK3 1.21.1.1), and returns a frozen `Character` view:

```python
with Save.open("results/checkpoint_t0.ck3") as save:
    me = save.character(save.player_id)
    print(me.first_name, me.alive)
    print(me.gold, me.prestige, me.piety, me.stress, me.health)
    print(me.traits)               # ("brave", "compassionate", "charming")
    print(me.skills["diplomacy"])  # base diplomacy value
    print(me.raw.get("female"))    # full parsed character Block for extra keys
```

Key behaviors:

- **Fields**: `Character` exposes `id`, `first_name`, `birth`, `alive`, `death_date`, `dynasty_house`, `culture`, `faith` (stored under `rite` `[T]`), `gold`, `prestige`, `piety`, `stress`, `health`, `traits`, `skills`, and `raw`. See the complete field mapping table — including exact source paths, defaults, and `[T]`/`[?]` notes — in [API Reference: `Character`](api.md#character).
- **Traits**: `traits` resolves 0-based numeric indexes against the save's top-level `traits_lookup` table (`[T]` CK3 1.21.1.1) into a `tuple[str, ...]` of trait names. Out-of-range indexes or a missing `traits_lookup` raise `SaveFormatError` (never `IndexError`).
- **Base skills**: `skills` is a read-only mapping (`diplomacy`, `martial`, `stewardship`, `intrigue`, `learning`, `prowess`) containing the character's **base** skill values in game order (`[T]` CK3 1.21.1.1). Trait bonuses (verified in `common/traits` `[V]`) and other modifiers (`[?]`) are not added.
- **Dead characters**: if the character is in `dead_unprunable`, `alive` is `False`, `death_date` is read from `dead_data.date` (`[T]`), and every living-only field (`gold`, `prestige`, `piety`, `stress`, `health`) is `None` (never `0`).
- **Missing or pruned characters**: if `char_id` is in neither `living` nor `dead_unprunable`, `SavePathError` is raised (`character <id> does not exist or was pruned by the game`).

## Soft Checks (`save.check`)

A live CK3 test run takes minutes, so stopping at the first plain `assert` hides every other broken value in the same save. `save.check()` returns a [`SoftCheck`](api.md#softcheck) collector (the same as `soft_checks()`) that runs every check in the block and raises a single `SoftCheckError` on exit if any failed:

```python
with Save.open("results/after_effect.ck3") as save:
    me = save.character(save.player_id)
    with save.check() as check:
        check.true(me.alive, "played character is alive")
        check.equal(me.culture, 140, "culture unchanged")
        check.at_least(me.gold, 200, "gold after event")
        check.contains(me.traits, "brave", "gained brave trait")
```

`SoftCheckError` is a subclass of `AssertionError`, so pytest (and `report.md`) reports it as a failed assertion. Its message lists every failure with its label, expected and actual values, file name, and line number (up to 15 lines, then `… and <K> more`):

```text
2 of 4 checks failed:
  1. gold after event: expected at least 200, got 115.5 (test_my_mod.py:18)
  2. gained brave trait: expected to contain 'brave', got ('temperate', 'trusting') (test_my_mod.py:19)
```

Available check methods: `true`, `false`, `equal`, `not_equal`, `at_least`, `at_most`, `between`, `approx`, `contains`, and `not_contains`. If a comparison itself raises an exception (such as `at_least(None, 200)` on a dead character's gold), the error is recorded as a failed check instead of aborting the block. Outside a `with` block, call `check.raise_if_failed()`. See [API Reference: `SoftCheck`](api.md#softcheck).

## Comparing Two Saves (`Save.diff`)

`Save.diff(a, b, *, scope, max_changes=200)` compares a single block across two saves and returns a [`SaveDiff`](api.md#savediff) (a `list[Change]` sorted by path, with `.truncated` counting changes beyond `max_changes`). Both `a` and `b` can be file paths or open `Save` instances; paths are opened and closed automatically.

### Character Before/After Example

`scope=("character", char_id)` is a shortcut that finds the character in `living` or `dead_unprunable` (`[T]` CK3 1.21.1.1), reports a transition between living and dead as `character.<id>.alive`, and resolves trait indexes through each save's own `traits_lookup` (`[T]`; whether `traits_lookup` keeps the same order across two saves is `[?]`):

```python
from puppetking import Save

changes = Save.diff(
    "results/before_effect.ck3",
    "results/after_effect.ck3",
    scope=("character", 50001),
)
print(changes)
```

Output when the character gained 100 gold and the `brave` trait:

```text
character.50001.alive_data.gold.value: 115.5 -> 215.5
character.50001.traits: added 'brave'
```

When nothing changed, `bool(changes)` is `False` and `str(changes)` returns `"no change"`.

### Any Other Scope

Pass any non-empty path tuple to compare another block, such as a landed title:

```python
title_changes = Save.diff(
    "results/before_effect.ck3",
    "results/after_effect.ck3",
    scope=("landed_titles", "landed_titles", 4001),
)
for change in title_changes:
    print(change.path, change.kind, change.before, "->", change.after)
```

Comparison details:

- Plain-value lists (such as `traits` or `laws`) are compared as multisets (order ignored, multiplicity preserved). Lists of blocks are compared by position.
- Floats (and `int`/`float` pairs) are considered equal within `1e-9` (`abs_tol=1e-9`); `bool` is never equal to `int` or `float`.
- If `scope` exists in only one save, `Save.diff()` reports a single `added` or `removed` change for the whole scope. If it is absent from both saves (or hits a repeated key), `SavePathError` is raised.

See [API Reference: `Save.diff`](api.md#savediff) for the full specification.

## Limits and Performance

### Save Format Changes Across Game Patches

Paradox does not promise a stable save schema across CK3 updates. A patch can move, rename, or restructure keys (for example faith stored under `rite`, or gold under `alive_data.gold.value`). The paths used by `Character` were measured on **CK3 1.21.1.1** (`[T]`). Whenever a game patch or mod stores data at a different path, `save.raw(...)` lets you read it directly without waiting for a library update.

### Values the Game Leaves Out

- **Omitted default values**: CK3 appears to omit some fields when they sit at their default value. On a measured `1066.9.15` save, `stress` was absent from `alive_data` for a living character with no stress (`[?]`, one case). `dread` is left out at `0` too (`[T]`, CK3 1.21.2, one save), while `county_control` and `prosperity` are written at `0`. Whether `gold`, `prestige`, and `piety` are also omitted at `0` is `[?]`. For living characters, `Character` defaults missing `gold`, `prestige`, `piety`, and `stress` to `0`, missing `traits` to `()`, missing `skills` to `{}`, and missing `health` to `None`.
- **Pruned characters**: CK3 prunes unimportant dead characters over time; looking up a pruned id raises `SavePathError`.
- **Uncomputed or external fields**: `Character.skills` holds base values only (not effective values with modifiers), `first_name` is the raw name or localization key, and dynasty renown is not stored inside the character block (`[T]` CK3 1.21.1.1).

### Scoped Diffs Only

`Save.diff()` always requires a `scope`: comparing two entire 170–340 MB saves is out of scope, and values that change on their own every game day are not filtered out. Point `scope` at the specific character, title, or block your test cares about.

### Size and Speed of Late-Game Saves

Plain-text CK3 saves grow substantially over a campaign. The measurements below come from [Measured Game Facts: Save Files](measured-facts.md#save-files-t) (`[T]`, CK3 1.21.1.1, Windows 11, game closed, file in disk cache), using a naive Python regex scan of top-level blocks that skips quoted strings:

| Metric | `1066.9.15` (game start) | `1118.10.16` (52 years advanced, AI on) |
|---|---|---|
| Plain-text save size | 167.0 MB | 336.4 MB |
| Raw file read | 0.18 s | 0.28 s |
| Naive top-level scan | 4.7 s | 9.7 s |
| `living` block | 39.2 MB (41,626 characters) | 74.8 MB (44,218 characters) |
| `dead_unprunable` block | 11.1 MB | 23.2 MB |

Puppet King's own reader (`[T]`, 20 December 2026): `Save.open()` takes a few hundredths of a second; the first `save.character()` call takes about 3.3 s on the 1066 save and about 11 s on the 1118 save, because it indexes the top level and the character's section; later calls on the same `Save` reuse that index (0.01 s at 1066, 2 s at 1118). Peak memory was about 175 MB at 1066 and 364 MB at 1118. A compressed save (kind `02`) is decompressed in memory: about the same time, but about 360 MB peak even at 1066. Open each save once per test and read several characters from it. Details in [Measured Game Facts](measured-facts.md#save-files-t).

Because a `Save` keeps the uncompressed game state bytes in memory once you query beyond `meta`, always use `with Save.open(path) as save:` so the buffer and index cache are freed as soon as your checks finish.

## Complete pytest Example

Copy `examples/run/puppetking_sample.txt` into the `run` folder of the CK3 user directory first (see [Test an Effect File](scripts.md#test-an-effect-file)). This test uses the [pytest plugin](pytest.md) (`game` fixture) to run an effect in the live game, save before and after, check the played character with `save.check()`, and inspect the diff:

```python
from puppetking import Save


def test_sample_effect_grants_gold(game):
    before = game.save("sample_before")

    game.run("run puppetking_sample.txt")

    after = game.save("sample_after")

    with Save.open(before) as save_before, Save.open(after) as save_after:
        player_id = save_after.player_id
        assert player_id is not None

        char_before = save_before.character(player_id)
        char_after = save_after.character(player_id)

        with save_after.check() as check:
            check.true(char_after.alive, "played character is alive")
            check.equal(save_after.meta.date, game.date, "save date matches game date")
            check.approx(
                char_after.gold,
                char_before.gold + 100,
                "gold increased by 100",
                abs=1.0,
            )

        changes = Save.diff(save_before, save_after, scope=("character", player_id))
        assert any(c.path[-2:] == ("gold", "value") for c in changes), str(changes)
```

Run it with:

```bash
python -m pytest --run-game --ck3-save MyMod_Test_1066_09_15
```

To try save reading offline without launching CK3, see the standalone script [`examples/assert_on_save.py`](../examples/assert_on_save.py).

## See Also

- [API Reference: `Save`](api.md#save)
- [Testing a Mod with pytest](pytest.md)
- [Getting Started](getting-started.md)
- [Measured Game Facts: Save Files](measured-facts.md#save-files-t)
- [Examples](../examples/README.md)
- [Documentation Index](README.md)
