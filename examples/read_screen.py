"""Open a game panel via shortcut, hover a tooltip, and read text with Windows OCR.

Requires the optional screen extra: ``pip install "puppetking[screen]"``.
"""

from puppetking import Game

SAVE_NAME = "MySave_1066_09_15"
OUTPUT_DIR = "results"


def main() -> None:
    with Game.launch(SAVE_NAME, output=OUTPUT_DIR, mouse_policy="shared") as game:
        assert game.screen is not None
        assert game.mouse is not None

        game.shortcut("hud_culture")
        game.screen.wait_for_text("Culture", zone=(0, 0, 960, 120))
        game.shortcut("close_window")

        with game.mouse.borrow("read gold tooltip", max_duration=3.0) as loan:
            loan.hover(1318, 14)
            frame = game.screen.capture()

        lines = game.screen.read(zone=(1100, 0, 1920, 500), image=frame)
        print("OCR lines:", lines)


if __name__ == "__main__":
    main()
