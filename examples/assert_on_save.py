"""Open a CK3 save offline, print its header and played character, and run two soft checks.

Usage:
    python examples/assert_on_save.py results/checkpoint_t0.ck3

This script uses only the offline save reader (no Windows-only imports, does not
launch CK3). It exits with code 0 when both checks pass and code 1 if any check
fails or the save cannot be inspected.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from puppetking import Save, SaveError, SoftCheckError


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Inspect a plain-text Crusader Kings III save file and run two soft "
            "checks on the played character."
        ),
    )
    parser.add_argument(
        "save_path",
        type=Path,
        help="Path to a non-Ironman plain-text .ck3 save file.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        with Save.open(args.save_path) as save:
            print(f"Save: {save.path.name}")
            print(f"Date: {save.meta.date or 'unknown'}")
            print(f"Game version: {save.meta.version or 'unknown'}")
            print(f"Player: {save.meta.player_name or '(none)'}")
            print(f"Title: {save.meta.title_name or '(none)'}")

            player_id = save.player_id
            if player_id is None:
                print(
                    "No played character in this save (observe mode?); cannot run checks.",
                    file=sys.stderr,
                )
                return 1

            me = save.character(player_id)
            traits = ", ".join(me.traits) if me.traits else "(none)"
            print(
                f"Played character: {me.first_name or '(unnamed)'} "
                f"(id={me.id}, alive={me.alive}, gold={me.gold}, "
                f"prestige={me.prestige}, piety={me.piety})"
            )
            print(f"Traits: {traits}")

            try:
                with save.check() as check:
                    check.true(me.alive, "played character is alive")
                    check.at_least(me.gold, 100, "played character has at least 100 gold")
            except SoftCheckError as exc:
                print(exc, file=sys.stderr)
                return 1
    except (OSError, SaveError) as exc:
        print(f"Cannot read save: {exc}", file=sys.stderr)
        return 1

    print("All checks passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
