"""Advance a save to a target date and collect checkpoints."""

from puppetking import Game

SAVE_NAME = "MySave_1066_09_15"
OUTPUT_DIR = "results"


def main() -> None:
    with Game.launch(SAVE_NAME, output=OUTPUT_DIR) as game:
        game.run("observe")
        game.advance_to("1067.1.2")
        t0 = game.save("checkpoint_t0")
        game.advance(60)
        t1 = game.save("checkpoint_t1")
        print(f"Saved: {t0} -> {t1}")
    print("Guardian report:", game.report)


if __name__ == "__main__":
    main()
