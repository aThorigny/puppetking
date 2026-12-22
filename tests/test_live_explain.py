"""``explain``: one answer per condition, and a verdict that is never a guess."""

from __future__ import annotations

from pathlib import Path

import pytest
from live_fakes import FakeScriptEngine

from puppetking.live_explain import explanation, questions
from puppetking.live_script import AnswerError, build, read, split_entries


def _explain(engine, conditions, scope=None):
    asked = questions(conditions, scope)
    script = build("ab12", asked)
    debug, errors = engine.run(script.filename, script.text.encode("utf-8-sig"))
    entries = ["\n".join(errors[i] for i in span) for span in split_entries(errors)]
    return explanation(asked, read(script, debug, entries))


@pytest.fixture
def engine():
    engine = FakeScriptEngine()
    engine.truth = {"is_adult = yes": True, "gold >= 100": False, "is_at_war = no": True}
    return engine


def test_blocking_condition_is_named(engine):
    result = _explain(engine, ["is_adult = yes", "gold >= 100", "is_at_war = no"])
    assert result.ok is False
    assert not result
    assert result.blocking == ["gold >= 100"]
    assert result.unknown == []
    assert str(result).splitlines() == [
        "Whole trigger, for the played character: FALSE",
        "  true   is_adult = yes",
        "  FALSE  gold >= 100",
        "  true   is_at_war = no",
    ]


@pytest.mark.parametrize(
    "text",
    ["is_adult = yes is_at_war = no", "trigger = {\n is_adult = yes # note\n is_at_war = no\n}"],
)
def test_pasted_trigger_is_split(engine, text):
    result = _explain(engine, text, "title:k_x.holder")
    assert [a.condition for a in result] == ["is_adult = yes", "is_at_war = no"]
    assert result
    assert "title:k_x.holder" in repr(result)


def test_condition_that_only_works_after_a_guard_is_unknown_not_false(engine):
    """``exists = liege`` protects the second line in the whole trigger, not alone."""
    engine.truth["exists = liege"] = False
    engine.runtime_errors = {"liege = { gold >= 1 }": "unset scope"}
    result = _explain(engine, "exists = liege liege = { gold >= 1 }")
    assert result.blocking == ["exists = liege"]
    assert result.unknown == ["liege = { gold >= 1 }"]
    assert "unset scope" in result[1].error


def test_unknown_trigger_leaves_no_verdict(engine):
    engine.dropped = {"glod >= 1"}
    result = _explain(engine, ["is_adult = yes", "glod >= 1"])
    assert result.ok is None
    assert result[0].result is True
    assert result[1].result is None
    with pytest.raises(ValueError, match="no clear answer"):
        bool(result)


@pytest.mark.parametrize(
    ("whole", "each"), [(True, [True, False]), (False, [True, True])]
)
def test_contradiction_leaves_no_verdict(whole, each):
    result = explanation(questions("a = yes b = yes", None), [whole, *each])
    assert result.ok is None
    assert "whole trigger" in result.error


def test_unknown_condition_may_explain_a_false_trigger():
    result = explanation(questions("a = yes b = yes", None), [False, True, AnswerError("odd")])
    assert result.ok is False
    assert result.unknown == ["b = yes"]


@pytest.mark.parametrize("conditions", ["", [], ["gold"], "trigger = { }"])
def test_invalid_conditions_are_refused(conditions):
    with pytest.raises(ValueError):
        questions(conditions, None)


def test_guide_shows_the_real_output():
    guide = Path(__file__).resolve().parent.parent / "docs" / "live-questions.md"
    text = guide.read_text(encoding="utf-8")
    source = text.split('print(game.explain("""')[1].split('"""')[0]
    shown = text.split("```text\n")[1].split("```")[0]
    engine = FakeScriptEngine()
    engine.truth = {"is_adult = yes": True, "is_at_war = no": True, "gold >= 100": False}
    assert str(_explain(engine, source)) == shown.rstrip()


def test_example_trigger_is_valid():
    example = Path(__file__).resolve().parent.parent / "examples" / "ask_the_game.py"
    trigger = example.read_text(encoding="utf-8").split('TRIGGER = """')[1].split('"""')[0]
    assert len(questions(trigger, None)) == 4
