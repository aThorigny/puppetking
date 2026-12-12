"""In-game smoke test. Skipped unless ``--run-game`` is passed; never runs in CI."""

from __future__ import annotations

from pathlib import Path

import pytest

from puppetking import Game

pytestmark = pytest.mark.game


def test_launch_command_save_close(ck3_save: str, ck3_output: Path) -> None:
    with Game.launch(ck3_save, output=ck3_output) as game:
        game.run("observe")
        saved = game.save("puppetking_smoke")
        assert saved.is_file()
        assert saved.parent == ck3_output.resolve()
    assert game.report is not None
    assert game.report.anomalies == []
