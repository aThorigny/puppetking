"""In-game smoke test. Skipped unless ``--run-game`` is passed; never runs in CI."""

from __future__ import annotations

from pathlib import Path

import pytest

from puppetking import Game

pytestmark = pytest.mark.game


def test_launch_command_save_close(game_save: str, tmp_path: Path) -> None:
    with Game.launch(game_save, output=tmp_path) as game:
        game.run("observe")
        saved = game.save("puppetking_smoke")
        assert saved.is_file()
        assert saved.parent == tmp_path
    assert game.report is not None
    assert game.report.anomalies == []
