"""Verify your Puppet King setup against any non-Ironman save.

Usage:
    python examples/smoke_test.py "MySave_1180_03_02"

The save name is given without the ``.ck3`` extension. Without an argument,
``SAVE_NAME`` below is used.
"""

import sys

from puppetking import Game

SAVE_NAME = "MySave"  # fallback when no save name is given on the command line
OUTPUT_DIR = "results"


def main() -> None:
    save_name = sys.argv[1] if len(sys.argv) > 1 else SAVE_NAME
    with Game.launch(save_name, output=OUTPUT_DIR) as game:
        game.advance(1)  # sends "tick_day 1" and keeps track of the in-game date
        reply = game.response("tick_day 1")
        print("Console reply:", reply)
        game.advance(3)
        saved = game.save("smoke_test")
        print("Saved:", saved)
    print("Guardian report:", game.report)
    print(
        "\nWhat to check:\n"
        '- The console reply above should be "Game ticked 1 days.".\n'
        f"- A save file should exist in {OUTPUT_DIR} ({saved}).\n"
        "- The guardian report above should show no anomalies."
    )


if __name__ == "__main__":
    main()
