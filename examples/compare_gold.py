"""Repeat a year with and without a gift of 100 gold, and compare the gold left.

Usage:
    python examples/compare_gold.py "MyThrowaway_1066_09_15"

The AI is off, so the game replays the same history after each reload: the second
run only checks that it is a copy of the first, and the result holds for this save
alone. Start again from other saves to know more (see docs/experiments.md).

Use a throwaway, non-Ironman save with a played character. Every run reloads the
save: the mouse is borrowed several times, so leave the computer alone. Needs
``pip install "puppetking[screen]"`` and the English user interface. Run the
script again to continue an experiment that stopped.
"""

import sys
from pathlib import Path

from puppetking import Game, Save, compare

SAVE_NAME = "MySave"  # fallback when no save name is given on the command line
OUTPUT_DIR = Path("results")
DAYS = 360
REPEAT = 2


def give_gold(game: Game) -> None:
    game.run("effect add_gold = 100")


def read_player(game: Game) -> dict[str, float | None]:
    path = game.save("experiment_point")
    try:
        with Save.open(path) as save:
            if save.player_id is None:
                raise RuntimeError("no played character in this save")
            me = save.character(save.player_id)
            return {"gold": me.gold, "prestige": me.prestige}
    finally:
        path.unlink()


def main() -> None:
    save_name = sys.argv[1] if len(sys.argv) > 1 else SAVE_NAME
    with Game.launch(save_name, output=OUTPUT_DIR) as game:
        result = compare(
            game,
            arms={"control": None, "gift": give_gold},
            measure=read_player,
            days=DAYS,
            repeat=REPEAT,
            path=OUTPUT_DIR / f"gift_{save_name}.jsonl",
        )
    print(result)
    print("CSV:", result.to_csv(OUTPUT_DIR / f"gift_{save_name}.csv"))
    print("Guardian report:", game.report)


if __name__ == "__main__":
    main()
