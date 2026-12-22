"""The JSON schema for editors must list the same keys as the validation."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from puppetking import scenario

SCHEMA_FILE = Path(__file__).resolve().parents[1] / "schemas" / "ck3test.schema.json"


@pytest.fixture(scope="module")
def schema() -> dict:
    return json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))


def _required(options: list[dict]) -> set[str]:
    return {key for option in options for key in option.get("required", ())}


def test_same_keys_everywhere(schema):
    definitions = schema["definitions"]
    assert set(schema["properties"]) == set(scenario.TOP_KEYS)
    assert set(definitions["step"]["properties"]) == set(scenario.STEP_KEYS)
    assert set(definitions["check"]["properties"]) == set(scenario.EXPECT_KEYS)
    for table in (schema, definitions["step"], definitions["check"]):
        assert table["additionalProperties"] is False


def test_same_choices(schema):
    step, check = schema["definitions"]["step"], schema["definitions"]["check"]
    assert check["properties"]["field"]["enum"] == list(scenario.FIELDS)
    assert _required(step["oneOf"]) == {*scenario.ACTIONS, "expect"}
    assert _required(check["oneOf"]) == {*scenario.TEXT_CHECKS, *scenario.LOG_CHECKS}
    assert _required(check["oneOf"][0]["oneOf"]) == set(scenario.COMPARISONS)


def test_every_key_has_a_description(schema):
    for table in (schema, *schema["definitions"].values()):
        for key, value in table["properties"].items():
            assert value.get("description"), key
