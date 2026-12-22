"""Ask the running game questions, without writing a save.

Usage:
    python examples/ask_the_game.py "MySave_1180_03_02"

Prints two live numbers of the played character, then says which condition of a
trigger is false. Use a non-Ironman save with a played character.
"""

import sys

from puppetking import Game

SAVE_NAME = "MySave"  # fallback when no save name is given on the command line
OUTPUT_DIR = "results"

# The content of a trigger block, pasted from an event or a decision.
TRIGGER = """
    is_adult = yes
    is_at_war = no
    gold >= 100      # the price of the feast
"""


def main() -> None:
    save_name = sys.argv[1] if len(sys.argv) > 1 else SAVE_NAME
    with Game.launch(save_name, output=OUTPUT_DIR) as game:
        print(game.values({"gold": "gold", "prestige": "prestige"}))
        print(game.explain(TRIGGER))


if __name__ == "__main__":
    main()
