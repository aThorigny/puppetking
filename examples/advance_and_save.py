"""Advance any non-Ironman save and collect two checkpoints.

Usage:
    python examples/advance_and_save.py "MySave_1180_03_02"

The save name is given without the ``.ck3`` extension. Without an argument,
``SAVE_NAME`` below is used. Time is advanced relative to the save's own
date, so the script works whatever the in-game date of the save.
"""

import sys

from puppetking import Game

SAVE_NAME = "MySave"  # fallback when no save name is given on the command line
OUTPUT_DIR = "results"


def main() -> None:
    save_name = sys.argv[1] if len(sys.argv) > 1 else SAVE_NAME
    with Game.launch(save_name, output=OUTPUT_DIR) as game:
        game.run("observe")
        game.advance(30)
        t0 = game.save("checkpoint_t0")
        game.advance(60)
        t1 = game.save("checkpoint_t1")
        print(f"Saved: {t0} -> {t1}")
    print("Guardian report:", game.report)


if __name__ == "__main__":
    main()
