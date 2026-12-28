# Sharing the Game Between Programs

Crusader Kings III runs once per computer. When several scripts, terminals, or AI agents use Puppet King on the same computer, they take the game **one after the other, in the order they asked**. You always come first: a game that you started yourself is never closed, and you can reserve the game.

There is nothing to install or to start. Every launch goes through the queue: `Game.launch()`, `check_load()`, `compare_launches()`, pytest, the [MCP server](mcp.md#when-the-game-is-in-use), and the commands `run`, `record`, `watch`, `selfcheck`, `errors`, `find-mod`, and `try-events`.

The queue covers one computer and one Windows account. It knows nothing about another computer.

## What a Waiting Program Shows

```text
Waiting for the game, up to 60 min. Ctrl+C gives up. To see the queue: python -m puppetking queue
Crusader Kings III is in use by pytest (save MyTest_1066_09_15) for 12 min, about 8 min left.
The game is free: going on.
```

- A line is printed when something changes, and every 5 minutes otherwise.
- The time left comes from the [timing journal](timing.md): it is known for a series that has already passed once, and "not known" otherwise.
- After one hour, the program gives up with `GameBusy`, and nothing was launched or changed. The time during which the computer sleeps does not count. In Python, `Game.launch(..., wait=600)` waits 10 minutes, and `wait=0` does not wait.
- The commands take `--wait MINUTES`, and pytest takes `--ck3-wait MINUTES`; `0` does not wait. A command that gave up returns the exit code `3`, so that a script can tell a game in use from a failed test. With pytest, the tests that need the game are in error, as for any launch that failed.
- An AI agent that asks for the game through the MCP server is told why it waits, for how long, and how to give up. See [When the Game Is in Use](mcp.md#when-the-game-is-in-use).
- A mistake that would refuse the launch, such as an unknown save, is reported at once and not after the wait.
- The time spent waiting is left out of the durations in the journal, the estimates, and the reports.

## See the Queue

```bash
python -m puppetking queue
```

```text
The game is in use by pytest (save MyTest_1066_09_15) for 12 min, about 8 min left. (process 14152)
Waiting, in this order:
  2: my_script.py (save MyTest_1066_09_15), for 3 min
```

`python -m puppetking queue --json` gives the same thing to a program: `free`, `playing`, `opened_by_the_player`, `reserved_by_the_player`, `waiting`, `ahead_of_you`, and `seconds_to_wait` (`null` when it is not known).

## Play, or Go First

Start the game as usual whenever it is free: every program waits until you quit it, then **two minutes more**, in case you start it again.

To be sure that no program takes it before you, reserve it:

```bash
python -m puppetking queue reserve --wait
```

The program that has the game finishes its session, no other one starts, and the command returns when the game is yours. The reservation ends after two hours (`--minutes N` for another time, up to a day), or when you type:

```bash
python -m puppetking queue release
```

To let one of the waiting programs go next, even before your reservation, give its number:

```bash
python -m puppetking queue first 2
```

## Keep the Game Between Several Launches

A turn lasts for one launch: from just before the start of the game until your files are restored. A script that launches the game ten times goes back to the end of the queue nine times, so that a short test does not wait for a whole night of runs. To keep the game all along:

```python
from puppetking import Game, game_turn

with game_turn("night runs"):
    for save in ("First_Save", "Second_Save"):
        with Game.launch(save, output=f"runs/{save}") as game:
            game.advance(365)
```

## When a Program Stops Suddenly

- **It was waiting**: it leaves the queue with its process.
- **It had the game**: the next one waits until that game is closed and until [your files are back](safety.md#recovery-after-a-crash-or-interrupted-script). Nobody closes that game: the message asks you to quit it.
- **It was waiting and no longer answers**, for example because text is selected in its terminal window: after one minute, the next one passes it. It keeps its place.
- **It has the game and no longer answers**: nobody passes it, because its game may still be open. Press `Esc` in its terminal window, or end that program.
- **It has finished with the game but never called `game.close()`**, for example in a notebook: end that program. `python -m puppetking queue` gives its process number.

## What Was Tried in the Real Game

One run of about 15 minutes, on one laptop, with a separate user folder and a player imitated by a script (24 December 2026, CK3 1.21.2, Windows) `[T]`:

- Five games were opened in all, by three scripts, the MCP server, and the imitated player. A look at the running programs twice a second never found two at once.
- Of two scripts started together, the second one opened its game about 2 s after the player files of the first one were back.
- A script was killed with its game open. The next one said so, left that game alone, and opened its own only once that game was closed and the files were back.
- `queue reserve --wait`, typed while a script played, returned once its files were back.
- The game opened by the imitated player was not closed, and the next launch came 124 s after its end. That game was ended by force, not quit from its menu.
- That game had changed `pdx_settings.txt`. The next run left the file as the player's game had left it.

Not tried: a person who plays and quits, a second computer, a computer that sleeps, a queue of several hours `[?]`.

## Limits

- `watch` keeps the game open between two changes of the mod: the others wait until you stop it, or until 30 minutes without a change. When it must launch the game again, it takes a new turn: the programs that were waiting go first.
- Puppet King 0.4 and earlier do not know the queue: they refuse to start while a game runs, they do not wait, and they do not see your reservation. A game that they started is treated like yours. Update Puppet King in every Python environment that uses it.
- Programs that start the game without Puppet King are treated like you: never closed, and waited for.
- The two minutes after your game are counted by the program that was waiting for it. A program that you start after you quit, or that was further back when the first one gave up, does not wait for them. To be sure, reserve the game.
- The queue is the file `%LOCALAPPDATA%\puppetking\queue.json`. If it cannot be written, a launch still waits while a game runs, but without any order. Do not delete it while a program has the game: another one could start its launch at the same moment, and one of the two would fail.
- `[?]` Python from the Microsoft Store may keep its own copy of that folder, and then has its own queue. The games of the other queue are treated like yours.
