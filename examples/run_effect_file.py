"""Run a CK3 effect file from the console and show the game's reply.

Usage:
    python examples/run_effect_file.py "MySave_1180_03_02"

Before running, copy ``examples/run/puppetking_sample.txt`` to
``<CK3 user directory>\\run\\`` (create the ``run`` folder if it is missing).
The sample gives 100 gold to the played character.
"""

import sys

from puppetking import Game

SAVE_NAME = "MySave"  # fallback when no save name is given on the command line
OUTPUT_DIR = "results"
RUN_SCRIPT = "puppetking_sample.txt"  # must be in <CK3 user directory>\run\


def main() -> None:
    save_name = sys.argv[1] if len(sys.argv) > 1 else SAVE_NAME
    with Game.launch(save_name, output=OUTPUT_DIR) as game:
        game.run("observe")
        before = game.save("before_effect")
        game.run(f"run {RUN_SCRIPT}")
        reply = game.response(f"run {RUN_SCRIPT}")
        print("Console reply:", reply)
        after = game.save("after_effect")
    print("Guardian report:", game.report)
    print(
        "\nWhat to check:\n"
        f"- The played character should have 100 more gold in {after} than in {before}.\n"
        "- If the gold did not change, the console reply above probably says the file\n"
        "  was not found: check that the file is in <CK3 user directory>\\run\\."
    )


if __name__ == "__main__":
    main()
