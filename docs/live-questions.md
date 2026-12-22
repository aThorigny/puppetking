# Asking the Running Game

Read the state of the game while it runs, without writing a save, and find out which condition of an event is false.

```python
game.is_true("gold >= 100")                                   # True or False, for the played character
game.is_true("is_at_war = yes", scope="title:k_poland.holder")
game.value("gold")                                            # 159.0
game.values({"gold": "gold", "control": ("title:c_bethen", "county_control")})
print(game.explain("is_adult = yes  is_at_war = no  gold >= 100"))
```

> **Not measured in the game yet `[?]`.** This feature was written from facts measured for `run` files and `debug.log`, and tested against a fake game. What remains to be measured is listed in [Measured Game Facts](measured-facts.md#not-yet-measured-).

See also the [Documentation Index](README.md).

## Why Does My Event Not Fire?

Paste the content of its `trigger` block in `explain`. Comments and line breaks are fine, and so is the `trigger = { ... }` around it:

```python
print(game.explain("""
    is_adult = yes
    is_at_war = no
    gold >= 100      # the price of the feast
"""))
```

```text
Whole trigger, for the played character: FALSE
  true   is_adult = yes
  true   is_at_war = no
  FALSE  gold >= 100
```

`?` marks a condition that the game could not evaluate, followed by the game's error. This is normal for a line protected by the one before it: in `exists = liege  liege = { gold >= 1 }`, the second line has no meaning alone when there is no liege.

In a script, use `result.ok` (`True`, `False`, or `None` without a clear answer), `result.blocking` (the false conditions) and `result.unknown`. `assert game.explain(...)` works too, and shows the list when it fails.

Two things are different from the real event:

- `root` is the played character, also when you give a `scope`.
- Scopes saved earlier by the event (`scope:actor`...), file constants (`@price`) and parameters (`$TRAIT$`) do not exist here. Replace constants and parameters with their value; they are refused before anything is sent.

## Conditions and Scopes

A condition is written as in a mod file: `trigger = value`. Several triggers in one text must all be true. Anything that is not a condition raises `ValueError` before anything is sent to the game.

`scope` says where to evaluate it. Without it, that is the played character. A path that starts with a plain word starts from the played character: `scope="primary_title"` is `root.primary_title`.

- Aim at a character through a title (`title:k_poland.holder`). `character:<id>` takes the id of the history files, not the id found in a save.
- A scope is one target. To check several, use a trigger such as `any_vassal = { ... }` in the condition.

## Numbers

`value` reads one number, `values` reads several from the same file, so on the same day and for the price of one. A number is a numeric trigger (`gold`) or a script value block (`{ value = gold multiply = 2 }`).

The game writes numbers as text meant for players, where digits can be missing and `1,234` can be read in two ways. Puppet King asks for the number, for 1000 times the number, and for its sign. If the three do not agree, you get an error, not a guess. The result has at least three decimals.

## No Answer Is Never "False"

`is_true`, `value` and `values` raise `LiveQueryError` (a `PilotError`) when the answer is missing or doubtful:

| Case | How it is seen |
|---|---|
| The scope does not exist | The file tests it first and says so |
| No played character (observe mode) | Same; questions with an explicit `scope` may still work `[?]` |
| Unknown or misplaced trigger | The game writes an error about our file in `error.log`; each trigger is also asked after `always = yes` and inside `OR = { always = no ... }`: the two answers differ if the game ignored it `[?]` |
| `error.log` is late | Each file ends with a mark in `error.log`; without it, the answer is refused |
| The game wrote nothing | The last line of the file never comes: event windows open, or observe mode |

If an error about an earlier question still arrives later, the next question raises it.

## Waiting for a Condition

```python
days = game.wait_until(lambda: game.is_true("has_trait = scarred"), max_days=60, step_days=5)
```

## What It Costs

A console command takes 6 to 7 s `[T]`, and a paused game holds its answer back until the next command `[T]`, so a question takes about 13 s: two commands. All the conditions of one call are in the same file, which should add little time `[?]`: prefer `values` and `explain` to several calls. For many values of many characters, [read a save](saves.md) instead.

## What It Touches

- One file `run/puppetking_q_<random>.txt` in the CK3 user directory for each question, deleted as soon as the answer is read. An existing file is never replaced. If your script is killed in the middle of a question, that file can stay: it is safe to delete.
- For numbers, a global variable `puppetking_<random>_<n>`, removed in the same file.
- A question cannot change the game: your text is only written inside a condition or a value, and text that would leave that place is refused.
- `game.errors()` and the pytest report leave out the `error.log` lines caused by questions. The questions and their answers are in `pilot_log.txt`.
