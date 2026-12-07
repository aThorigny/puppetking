"""Execute a CK3 ``run/`` script file and inspect its console output."""

from puppetking import Game

SAVE_NAME = "MySave_1066_09_15"
OUTPUT_DIR = "results"
RUN_SCRIPT = "my_test.txt"  # placed in your CK3 user directory under run/


def main() -> None:
    with Game.launch(SAVE_NAME, output=OUTPUT_DIR) as game:
        game.run("observe")
        game.save("before_effect")
        game.run(f"run {RUN_SCRIPT}")
        reply = game.response(f"run {RUN_SCRIPT}")
        print("Console response:", reply)
        game.advance(30)
        game.save("after_effect")
    print("Guardian report:", game.report)


if __name__ == "__main__":
    main()
