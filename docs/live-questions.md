# Asking the Running Game

Read the state of the game while it runs, without writing a save, and find out which condition of an event is false.

```python
game.is_true("gold >= 100")                                   # True or False, for the played character
game.is_true("is_at_war = yes", scope="title:k_poland.holder")
game.value("gold")                                            # 159.0
game.values({"gold": "gold", "control": ("title:c_bethen", "county_control")})
print(game.explain("is_adult = yes  is_at_war = no  gold >= 100"))
```

> **Tried in the game `[T]`** (22 December 2026, CK3 1.21.1.1, English interface). Conditions, numbers and refusals, the one in observe mode included, gave the right answers, with and without the AI. The answers were read from `debug.log` then. They are now read from `error.log`: tried on CK3 1.21.2 (23 December 2026), also during three real silences of `debug.log`, with the right answers each time. Details are in [Measured Game Facts](measured-facts.md).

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

## Where the Answer Is Written

The question file writes its answers with `error_log`, and Puppet King reads them in `error.log`, never in `debug.log`. The game writes to `error.log` at once, even when it is paused `[T]`, and still does when `debug.log` goes [silent](api.md#gameresponse) `[T]`. So questions still work during a silence, and there is no need to launch the game again for them.

These lines are not errors: they do not appear in `game.errors()`, in the reports, or in `no_new_errors`. You see them if you open `error.log` yourself, as lines that contain `PUPPETKING|`. The game copies them to `debug.log`, where Puppet King ignores them.

## No Answer Is Never "False"

`is_true`, `value` and `values` raise `LiveQueryError` (a `PilotError`) when the answer is missing or doubtful:

| Case | How it is seen |
|---|---|
| The scope does not exist | The file tests it first and says so |
| No played character (observe mode) | There, `root` is a character led by the AI `[T]`: the file checks that `root` is not. Questions that name their own target, such as `scope="title:e_hre"`, still work `[T]`, as long as they use neither `root` nor `prev` |
| Unknown or misplaced trigger | The game writes an error about our file in `error.log`; each trigger is also asked after `always = yes` and inside `OR = { always = no ... }`: the two answers differ if the game ignored it `[T]` |
| `error.log` is late | Each file ends with a mark, waited for until `timeout`. An answer that comes later is never used for another question |
| A line is missing, damaged, or comes twice | Each line has the random name of its question; the first, the last, and all the answers in between are needed, once each |
| The game wrote nothing | The last line of the file never comes: event windows may be open |

A mistake that the game reports up to half a second after the answers is still found. If one about an earlier question arrives later, the next question raises it.

## Waiting for a Condition

```python
days = game.wait_until(lambda: game.is_true("has_trait = scarred"), max_days=60, step_days=5)
```

## What It Costs

A question is one console command, with one condition as with thirty in the same file. It took 7.3 s `[T]` (median of 12, CK3 1.21.2), for one condition as for thirty numbers. Commands are typed faster since then: about 2.5 s for one condition `[T]` (4 questions, 24 December 2026, same computer). So prefer `values` and `explain` to several calls. For many values of many characters, [read a save](saves.md) instead.

## What It Touches

- One file `run/puppetking_q_<random>.txt` in the CK3 user directory for each question, deleted as soon as the answer is read. An existing file is never replaced. If your script is killed in the middle of a question, that file stays until your files are restored: it is safe to delete.
- For numbers, a global variable `puppetking_<random>_<n>`, removed in the same file.
- A question cannot change the game: your text is only written inside a condition or a value, and text that would leave that place is refused.
- `game.errors()` and the pytest report leave out the `error.log` lines caused by questions. The questions and their answers are in `pilot_log.txt`.
