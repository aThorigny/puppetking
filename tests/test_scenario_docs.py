"""The guide and the example must stay valid and complete."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from puppetking import scenario

ROOT = Path(__file__).resolve().parents[1]
GUIDE = (ROOT / "docs" / "scenarios.md").read_text(encoding="utf-8")
EXAMPLES = sorted((ROOT / "examples" / "scenarios").glob(f"*{scenario.SUFFIX}"))


def test_examples_exist():
    assert EXAMPLES


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda path: path.name)
def test_examples_are_valid(path):
    loaded = scenario.load_scenario(path)
    assert loaded.source.startswith(f"#:schema {_schema_url()}")


def _schema_url() -> str:
    text = (ROOT / "schemas" / "ck3test.schema.json").read_text(encoding="utf-8")
    match = re.search(r'"\$id": "([^"]+)"', text)
    assert match is not None
    return match.group(1)


def test_scenarios_of_the_guide_are_valid():
    blocks = re.findall(r"```toml\n(.*?)```", GUIDE.replace("\n   ", "\n"), re.DOTALL)
    scenarios = [block for block in blocks if "[[step]]" in block]
    assert scenarios
    for block in scenarios:
        scenario.parse_scenario(block)
    assert f"#:schema {_schema_url()}" in GUIDE


@pytest.mark.parametrize(
    "key", [*scenario.TOP_KEYS, *scenario.STEP_KEYS, *scenario.EXPECT_KEYS, *scenario.FIELDS]
)
def test_the_guide_explains_every_key(key):
    assert re.search(rf"[`{{ ,\[]{key}\b", GUIDE)
