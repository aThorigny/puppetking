"""Follow the stress and gold of the played character for 90 days, then draw them.

Usage:
    python examples/track_stress.py "MySave_1180_03_02"

Each point writes a full save (about 170 to 340 MB), reads it, and deletes it.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from puppetking import Game, track_values

OUTPUT_DIR = Path("results")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("save", help="non-Ironman save name, without .ck3")
    args = parser.parse_args()

    with Game.launch(args.save, output=OUTPUT_DIR) as game:
        track = track_values(
            game,
            {
                "stress": ("character", "player", "stress"),
                "gold": ("character", "player", "gold"),
            },
            days=90,
            every=30,
            csv=OUTPUT_DIR / "stress.csv",
        )
    chart = track.to_svg(OUTPUT_DIR / "stress.svg", title="Stress and gold over 90 days")
    print(f"Stress: {track['stress']}")
    print(f"Chart: {chart}")


if __name__ == "__main__":
    main()
