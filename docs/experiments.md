# Measuring a Mechanic: Repeat and Compare

Does an event really bring in more gold over a year? Does a mod slow the game down? One run with it and one run without it cannot tell: the game has a lot of chance in it. `compare` runs each case several times from the same save, alternates the cases, and says whether the difference is larger than chance usually makes it.

To see which *tests* changed between two pytest runs, use the `compare-runs` command instead: see [Compare Two Runs](report.md#compare-two-runs).

See also the [API Reference](api.md#compare-and-compare_launches), [Reading and Checking Saves](saves.md), and the [Documentation Index](README.md).

> **Read this first `[T]`.** With the AI off, which is the default of `Game.launch`, the game replays **exactly the same history** each time the same save is reloaded, and also after a new launch (CK3 1.21.1.1, 22 December 2026). Repeating a run then adds nothing: ten runs are ten copies. Puppet King detects it and gives no conclusion. With the AI on, runs from one save can differ or be exact copies: 11 runs gave 4 different histories (CK3 1.21.1.1, 23 December 2026). See [Does the game replay the same chance?](#does-the-game-replay-the-same-chance).

## A First Experiment

```python
from puppetking import Game, Save, compare

def read_player(game):
    path = game.save("experiment_point")      # about 170 MB in 1066, deleted below
    try:
        with Save.open(path) as save:
            me = save.character(save.player_id)
            return {"gold": me.gold, "prestige": me.prestige}
    finally:
        path.unlink()

def give_gold(game):
    game.run("effect add_gold = 100")

with Game.launch("MyThrowaway_1066_09_15", output="results") as game:
    result = compare(
        game,
        arms={"control": None, "gift": give_gold},
        measure=read_player,
        days=360,
        repeat=2,     # the AI is off: the second run only checks that it is a copy
        path="results/gift.jsonl",
    )

print(result)
result.to_csv("results/gift.csv")
```

- An **arm** is one case to compare. Its function prepares the game right after the reload and must not advance time; `None` changes nothing. The first arm is the baseline.
- **`measure`** returns a dict of numbers. `None` means "no value this time"; `True` and `False` count as 1 and 0, so a mean of 0.3 reads "in 30 % of the runs".
- For each run, Puppet King reloads the starting save, prepares the arm, advances `days` days, checks the date, and calls `measure`.
- The arms take turns (A B, B A, B A, A B, ...), so that something that changes during the night does not fall on one arm only.

This example is also in [`examples/compare_gold.py`](../examples/compare_gold.py).

## Know the Cost First

Reloading took 36 to 72 s each time it was measured ([Measured Game Facts](measured-facts.md)). Two arms repeated 10 times, for runs that differ, need 20 reloads: **12 to 24 minutes for the reloads alone**. Puppet King prints this before it starts, then the time left after each run.

Each reload borrows the mouse several times and needs the `screen` extra and the English user interface: see [What Reloading Needs](pytest.md#what-reloading-needs). Run long experiments when you do not use the computer; if you do need the mouse, see [When You Use the Mouse](#when-you-use-the-mouse).

With the AI on, event windows for the played character can block a long advance ([Measured Game Facts](measured-facts.md)). Such a run is recorded as failed. It does not always happen: on CK3 1.21.2, two advances of 360 days reached the end with an event window open, and the reload after each of them worked `[T]`.

## Reading the Result

With the AI off, expect `identical runs, no conclusion`: the difference shown is exact for this save and these days, and says nothing about other ones. The rest of this section is about runs that do differ. The numbers below are invented.

```text
| Measure | Arm | Runs | Mean | Median | Min | Max |
|---|---|---|---|---|---|---|
| gold | control | 10 | 212.4 | 214 | 180.5 | 241 |
| gold | gift | 10 | 309.8 | 311.5 | 270 | 338.5 |

| Measure | Arm | Difference | 95 % interval | Result |
|---|---|---|---|---|
| gold | gift | +97.4 | +79.2 to +115.6 | clear difference |
```

| Result | Meaning |
|---|---|
| `clear difference` | The interval leaves out zero. Without any real difference, this still happens in about 5 comparisons out of 100. |
| `no visible difference` | The interval contains zero. There may still be a difference: the interval shows how large it could be. |
| `not enough runs` | Fewer than 5 values in one of the arms. The difference is shown, without a conclusion. |
| `identical runs, no conclusion` | The runs are copies of each other: see below. |
| `some runs are copies, no conclusion` | Some runs repeat exactly the values of another one: see below. |
| `replay not checked, no conclusion` | With `vary_start`, the run that checks for copies failed: see below. |

What the result does not say:

- It holds for **this save, these dates, and this setup**. Another start may give another answer.
- With many measures or arms, some differences look clear by accident. Decide which one matters before you start.
- Do not add runs until the result turns "clear", then stop: that makes accidents much more likely. Choose `repeat` first.
- A failed run is kept and shown, never made again in silence. If one arm fails more often, its remaining values may not represent it.
- With several measures or arms, each comparison has its own 5 chances in 100: with 5 comparisons, at least one false "clear" happens about 23 times in 100. The notes give this number.
- If the values of one arm are far more spread out than those of the other, false "clear" results become more frequent. In our simulations: 6 to 7 in 100 with 10 runs per arm, 8 to 12 with 5 runs, and 10 to 18 when one arm also has fewer runs than the other (after failures). The notes say when the spreads differ that much.
- Values that often tie, such as 0 and 1, give false "clear" results less often than 5 in 100, but also miss more real differences.

<details>
<summary>How the interval is computed</summary>

The interval inverts a permutation test on the difference of the means: it keeps every shift for which the measurements could plausibly have been dealt the other way round between the two arms. All the ways are tried when there are at most 20,000 of them; otherwise 10,000 are drawn with a fixed seed, so the same file always gives the same result. A bootstrap interval would be too narrow with 5 to 10 runs.

</details>

## Does the Game Replay the Same Chance?

Ten identical runs are not ten measurements. If CK3 draws the same random events again after a reload, repeating shows the same history ten times.

| Setup | Does the same history come back? |
|---|---|
| AI off, save reloaded in the same launch | Yes, 5 runs out of 5 `[T]` |
| AI off, a new launch for each run | Yes, 3 runs out of 3, and the same history as after a reload `[T]` |
| AI on (`Game.launch(..., ai=True)`), save reloaded in the same launch | Sometimes: 5 runs gave 3 different histories `[T]` |
| AI on, a new launch for each run | Yes, 3 runs out of 3 `[T]`: too few to say that it always does |
| AI on, a new launch with `-random_seed=12345` for each run | No: 3 runs gave 3 different histories, 2 of them already seen without this option `[T]` |

Measured on one save, over 360 days in observe mode, by comparing every living character of the saves (CK3 1.21.1.1). With the AI on, 5 reloads of another save on CK3 1.21.2 also gave 3 different histories, one of them 3 times. Another version of the game may behave differently.

`compare` checks this in every experiment by comparing the runs made in the same conditions (`result.replayed`). When they all give exactly the same values, it says so during the run, gives no interval, and concludes `identical runs, no conclusion`. Then either the game replays the same chance, or your values do not depend on chance. To find out, also measure something that usually changes, such as the gold of several characters.

With the AI on, the game replays the same chance only sometimes `[T]`. Then a few runs are copies and the others are not, and an interval would be far too narrow. When a run repeats exactly the values of another one, with a number that is not whole (chance gives the same 0 or 3 again, but practically never the same 212.437), `compare` warns during the run and concludes `some runs are copies, no conclusion` (`result.copies`). Measures that are all whole numbers cannot be checked this way: add one that is not, such as a gold value.

If the game does replay the same chance:

- `repeat=2` is enough: the second run only confirms the replay;
- the difference shown is real for that one history, but nothing says how much of it is due to chance;
- compare the arms from **several starting saves**, one experiment per save;
- `vary_start=1` prepares each new round one day later. It shows whether the difference holds on other days, but it does **not** create independent runs: an arm that changes nothing follows the same history, read a few days later. One extra run checks whether the game replays the same chance, and the notes give the range of the difference over the start days. Measured on CK3 1.21.2 with the AI off: 100 gold against nothing gave a difference of exactly 100 on each of 5 start days `[T]`. If that check run fails, nothing tells copies from measurements, so the result is `replay not checked, no conclusion`.

## When You Use the Mouse

Puppet King only asks for the mouse when it has not moved for 2 s, then beeps and gives you 3 s to press `Pause` before each loan. If you keep using the mouse for more than 30 s when a run needs it, `compare` says so once and waits. When the mouse has not moved for 10 s, it makes the same run again from the start. Nothing is recorded as failed, and the time spent waiting is not counted in the run.

- **Limit**: one run gets 30 minutes, tries included, to find the mouse free (`mouse_wait`, in seconds). After that the experiment stops, and you can continue it later.
- **Stop now**: press `Pause` while the experiment waits for the mouse, or from the moment it asks for the mouse until it gives it back. The experiment stops at once, nothing is recorded for that run, and you can continue later. At any other moment, such as while days pass, `Pause` does nothing: use Ctrl+C.
- **Menus left open**: if the pause or load menu could not be closed after a refusal, the run is recorded as failed. After `Pause`, the experiment stops too.
- **`mouse_policy="keyboard_only"`**: `compare` refuses to start, since every run needs the mouse.

This is about `compare`. `compare_launches` does not reload, so it does not need the mouse; if your own `measure` borrows it and is refused, the run is recorded as failed.

## Stopping and Continuing

Each run is written to the file as soon as it ends. After Ctrl+C or a crash, run the same script again with the same `path`: finished runs are kept, failed ones included, and only the missing ones are made. With `compare`, a file made with another save, number of days, set of arms, `vary_start`, AI setting, or mod list is refused. With `compare_launches`, a file with other arms or days is refused, and a run that starts on another date or with other mods than the earlier runs of its arm is recorded as failed. Puppet King cannot see that you changed the code of an arm or of `measure`: use a new file when you do.

The experiment stops by itself after 3 failed runs in a row, when the game has exited, or [because of the mouse](#when-you-use-the-mouse). `result.stopped` says why. To read a file later, without the game:

```python
from puppetking import read_experiment

print(read_experiment("results/gift.jsonl"))
```

## With and Without a Mod

Mods are chosen when the game starts, so each run needs its own launch:

```python
from puppetking import Game, compare_launches, measure_speed

SAVE = "MyThrowaway_1066_09_15"

result = compare_launches(
    {
        "without": lambda folder: Game.launch(SAVE, output=folder),
        "with_mod": lambda folder: Game.launch(SAVE, output=folder, mods=("mod/my_mod.mod",)),
    },
    measure=lambda game: {"days_per_second": measure_speed(game, days=1825).days_per_second},
    days=0,
    repeat=5,
    output="results/speed",
)
print(result)
```

A new launch does not bring new chance either: with the AI off, the same save gives the same history after each launch `[T]`. Repeating is useful here for the speed of the game, which can vary from one launch to the next, not for what happens in it.

Each function receives the output folder of the run and must pass it to `Game.launch`. The game is closed after each run. If the player files may not be fully restored after a run, the experiment stops before the next launch: follow [Save Safety and Crash Recovery](safety.md).

Without `mods`, `Game.launch` leaves `dlc_load.json` as it is, so the game loads the playset currently chosen in the Paradox launcher. With `mods`, only the mods listed are enabled. So in the example above, `without` runs with your usual mods, and `with_mod` with `my_mod` alone. To compare with and without one mod and nothing else, choose an empty playset in the launcher first, or give both arms the same list and add the mod to one of them.

A save made with a mod may not load the same way without it. Use a save made without the mod.

## Game Speed

`measure_speed(game, days=1825)` advances the game and returns the in-game days passed per second:

```text
50.0 days per second (48.6 to 51.5), 1750 days in 35 s
```

The time is read from the clock of `debug.log`, which counts whole seconds. The range in brackets is that reading error only: two measures in a row can differ by more. A measure under 20 s is refused, with a number of days to ask for.

If the measure fails because `debug.log` is silent, the game stopped writing the lines that give the time. Launch it again: a reload does not bring them back.

Compare speeds only on the same computer, from the same save, and with the same number of days. Close other programs first.
