"""The recording guide shows what the recorder really writes."""

from __future__ import annotations

import re
from pathlib import Path

from puppetking.recording import Entry, check_dates
from puppetking.recording_file import Header, render
from puppetking.scenario import parse_scenario

GUIDE = Path(__file__).resolve().parents[1] / "docs" / "recording.md"


def test_example_is_what_the_recorder_writes():
    example = re.search(r"```toml\n(.*?)```", GUIDE.read_text(encoding="utf-8"), re.DOTALL)
    assert example is not None
    items = check_dates(
        [
            Entry("save before", saved_date="1066.9.15"),
            Entry("run my_event.txt", reply="Executing effect"),
            Entry("save after", saved_date="1066.9.27"),
        ],
        "1066.9.15",
        "1066.9.27",
    )
    path = Path("gold_event.ck3test.toml")
    header = Header("gold_event", "MyMod_Test_1066_09_15", mods=("mod/my_mod.mod",))
    text = render(path, header, items)
    assert example.group(1) in text
    assert parse_scenario(example.group(1), path).name.endswith("1 to check)")
