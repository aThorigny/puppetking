"""Question files: what is written, what is refused, and how the answer is read."""

from __future__ import annotations

import pytest
from live_fakes import FakeScriptEngine

from puppetking.live_script import (
    AnswerError,
    Condition,
    Writer,
    answers,
    build,
    clean_scope,
    game_errors,
    read,
    split_entries,
    split_triggers,
    token_in,
    tokenize,
)


@pytest.fixture
def engine():
    return FakeScriptEngine()


def _ask(engine, *questions):
    script = build("ab12", questions)
    debug, errors = engine.run(script.filename, script.text.encode("utf-8-sig"))
    entries = ["\n".join(errors[i] for i in span) for span in split_entries(errors)]
    return read(script, debug, entries)


# --- Text given by the user ---------------------------------------------------


def test_split_triggers_removes_comments_and_line_breaks():
    text = """
        is_adult = yes # not "a child {
        gold>=100
        OR = {
            has_trait = brave
            culture ?= { has_cultural_pillar = heritage_x }
        }
    """
    assert split_triggers(text) == [
        "is_adult = yes",
        "gold >= 100",
        "OR = { has_trait = brave culture ?= { has_cultural_pillar = heritage_x } }",
    ]


def test_comment_at_the_end_is_not_read_as_script():
    assert split_triggers("gold >= 100 # the price") == ["gold >= 100"]
    assert split_triggers("gold >= 100 #\n  # b = yes\n") == ["gold >= 100"]


def test_split_triggers_keeps_a_trigger_if_together():
    text = "trigger_if = { limit = { a = yes } b = yes } trigger_else = { c = yes } d = no"
    assert split_triggers(text) == [
        "trigger_if = { limit = { a = yes } b = yes } trigger_else = { c = yes }",
        "d = no",
    ]


@pytest.mark.parametrize(
    "text",
    [
        "",
        "  # only a comment",
        "gold",
        "yes",
        "gold >=",
        "gold => 100",
        "gold >= 100 }",
        "gold >= 100 } add_gold = 5 limit = { always = yes",
        "OR = { gold >= 100",
        '"gold >= 100',
        'name = "a',
        r'name = "a\" } add_gold = 5 "',
        "gold >= @price",
        "has_trait = $TRAIT$",
        "gold ! 100",
        "= yes",
        "{ gold >= 100 }",
        "trigger_else = { a = yes }",
    ],
)
def test_text_that_is_not_a_condition_is_refused(text):
    with pytest.raises(ValueError):
        Condition(text)


def test_tokenize_refuses_other_types():
    with pytest.raises(TypeError):
        tokenize(None)


def test_quoted_text_can_hold_braces_and_hashes():
    assert split_triggers('has_name = "a } # b"') == ['has_name = "a } # b"']


@pytest.mark.parametrize(
    ("scope", "written"),
    [
        (None, None),
        ("root", None),
        ("this", None),
        (" title:k_poland.holder ", "title:k_poland.holder"),
        ("primary_title.holder", "root.primary_title.holder"),
        ("root.liege", "root.liege"),
        ("global_var:pk_x", "global_var:pk_x"),
        ("add_gold", "root.add_gold"),
    ],
)
def test_clean_scope(scope, written):
    assert clean_scope(scope) == written


@pytest.mark.parametrize(
    "scope", ["", "title:k_poland = { }", "a b", "every_vassal", "root.random_child", "a..b", "x}"]
)
def test_invalid_scope_is_refused(scope):
    with pytest.raises(ValueError):
        clean_scope(scope)


# --- The file -----------------------------------------------------------------


def test_spans_cover_the_lines_of_each_question():
    script = build("ab12", [Condition("a = yes"), Condition("b = yes", "title:k_x.holder")])
    lines = script.text.splitlines()
    for word, span in zip(("a = yes", "b = yes"), script.spans, strict=True):
        assert [n for n, line in enumerate(lines, start=1) if word in line]
        assert all(n in span for n, line in enumerate(lines, start=1) if word in line)
    # The two lines between questions belong to both.
    assert script.spans[1].start == script.spans[0].stop - 2
    assert set(script.player_lines).isdisjoint(script.spans[0])
    assert script.filename == "puppetking_q_ab12.txt"


def test_build_needs_a_question():
    with pytest.raises(ValueError):
        build("ab12", [])


# --- The answer ---------------------------------------------------------------


def test_true_and_false_conditions(engine):
    engine.truth = {"gold >= 100": True, "is_at_war = yes": False}
    assert _ask(engine, Condition("gold >= 100"), Condition("is_at_war = yes")) == [True, False]


def test_several_triggers_must_all_be_true(engine):
    engine.truth = {"a = yes": True, "b = yes": False}
    assert _ask(engine, Condition("a = yes b = yes"), Condition("a = yes a = yes")) == [False, True]


def test_scope_changes_the_answer(engine):
    engine.truth = {"root|gold >= 100": True, "title:k_x.holder|gold >= 100": False}
    questions = [Condition("gold >= 100"), Condition("gold >= 100", "title:k_x.holder")]
    assert _ask(engine, *questions) == [True, False]


def test_missing_scope_is_an_error_not_false(engine):
    engine.truth = {"a = yes": True}
    engine.missing_scopes = {"title:k_nowhere"}
    bad, good = _ask(engine, Condition("a = yes", "title:k_nowhere"), Condition("a = yes"))
    assert isinstance(bad, AnswerError)
    assert "scope not found" in str(bad)
    assert good is True


def test_observe_mode_only_blocks_questions_about_the_player(engine):
    engine.truth = {"a = yes": True}
    engine.has_player = False
    bad, good = _ask(engine, Condition("a = yes"), Condition("a = yes", "title:k_x"))
    assert "no played character" in str(bad)
    assert good is True


@pytest.mark.parametrize(
    ("text", "scope"),
    [
        ("a = yes", "root.primary_title"),
        ("a = yes", "primary_title"),
        ("a = yes", "this.primary_title"),
        ("holder = root", "title:k_x"),
        ("holder = { this = root.liege }", "title:k_x"),
        ("is_vassal_of = prev", "title:k_x.holder"),
        ("holder = { this = ROOT }", "title:k_x"),
    ],
)
def test_observe_mode_blocks_every_use_of_root(text, scope):
    script = build("ab12", [Condition(text, scope)])
    answer = ["PUPPETKING|ab12|1|scope=yes", "PUPPETKING|ab12|1|is=yes"]
    answer.append("PUPPETKING|ab12|1|check1=yes")
    (blocked,) = read(script, answer, [])
    assert "no played character" in str(blocked)
    assert read(script, ["PUPPETKING|ab12|0|player=yes", *answer], []) == [True]


@pytest.mark.parametrize("text", ["has_trait = root_of_evil", "has_trait = previous_lover"])
def test_a_name_that_contains_root_is_not_root(text):
    script = build("ab12", [Condition(text, "title:k_x.holder")])
    answer = [f"PUPPETKING|ab12|1|{word}=yes" for word in ("scope", "is", "check1")]
    assert read(script, answer, []) == [True]


def test_unknown_trigger_is_an_error_not_true(engine):
    engine.truth = {"a = yes": True}
    engine.dropped = {"glod >= 100"}
    bad, good = _ask(engine, Condition("glod >= 100"), Condition("a = yes"))
    assert "Unknown trigger" in str(bad)
    assert good is True


def test_unknown_trigger_without_a_game_error_is_still_caught(engine):
    engine.dropped = {"glod >= 100"}
    engine.report_dropped = False
    (bad,) = _ask(engine, Condition("glod >= 100"))
    assert "two different answers" in str(bad)


def test_error_while_evaluating_is_an_error_not_false(engine):
    engine.runtime_errors = {"county_control > 5": "wrong scope"}
    (bad,) = _ask(engine, Condition("county_control > 5"))
    assert "wrong scope" in str(bad)
    assert "Script system error!" in str(bad)


def test_trigger_if_has_no_or_control():
    question = Condition("trigger_if = { limit = { a = yes } b = yes }")
    assert not any("OR" in line for line in question.body(Writer("ab12", 1)))
    assert question.read({"is": "yes"}) is True


def test_split_entries_groups_the_lines_of_one_error():
    lines = ["  end of an older entry", "[1:00:00][E] a", "  Error: b", "[1:00:01][E] c"]
    assert split_entries(lines) == [range(0, 1), range(1, 3), range(3, 4)]
    assert split_entries([]) == []


def test_missing_answer_is_an_error():
    script = build("ab12", [Condition("a = yes")])
    (result,) = read(script, ["x PUPPETKING|ab12|0|player=yes"], [])
    assert "no answer" in str(result)


def test_scope_never_reached_is_an_error():
    script = build("ab12", [Condition("a = yes", "title:k_x")])
    (result,) = read(script, [], [])
    assert "never reached" in str(result)


def test_answers_of_another_question_are_ignored():
    script = build("ab12", [Condition("a = yes")])
    assert answers(script, ["PUPPETKING|ffff|1|is=yes", "other"]) == [{}, {}]


@pytest.mark.parametrize(
    "line",
    ["PUPPETKING|ab12|9|is=yes", "PUPPETKING|ab12|x|is=yes", "PUPPETKING|ab12|1|broken"],
)
def test_unreadable_marked_line_is_an_error(line):
    with pytest.raises(AnswerError):
        answers(build("ab12", [Condition("a = yes")]), [line])


def test_error_mark_copied_into_debug_log_is_ignored():
    script = build("ab12", [Condition("a = yes")])
    mark = "[14:56:43][E][jomini_effect_impl.cpp:444]: file: run/x.txt line: 15: "
    lines = [mark + script.error_mark] * 2
    assert answers(script, ["PUPPETKING|ab12|1|is=yes", *lines]) == [{}, {"is": "yes"}]


def test_answer_given_twice_is_an_error():
    script = build("ab12", [Condition("a = yes")])
    with pytest.raises(AnswerError, match="twice"):
        answers(script, ["PUPPETKING|ab12|1|is=yes", "PUPPETKING|ab12|1|is=no"])


def test_game_error_without_a_known_line_stops_the_whole_file():
    script = build("ab12", [Condition("a = yes")])
    with pytest.raises(AnswerError, match="odd"):
        read(script, [], [f"[12:00:00][E][x]: odd problem in run/{script.filename}"])


def test_token_in():
    assert token_in('in file: "run/puppetking_q_ab12.txt"') == "ab12"
    assert token_in("[E] PUPPETKING|cd34|errors") == "cd34"
    assert token_in("run/puppetking_sample.txt") is None


def test_unknown_trigger_among_others_without_a_game_error_is_still_caught(engine):
    engine.truth = {"gold >= 0": True}
    engine.dropped = {"glod >= 100"}
    engine.report_dropped = False
    (bad,) = _ask(engine, Condition("gold >= 0 glod >= 100"))
    assert "two different answers to 'glod >= 100'" in str(bad)


def test_empty_or_being_true_does_not_hide_an_unknown_trigger(engine, monkeypatch):
    engine.dropped = {"glod >= 100"}
    engine.report_dropped = False
    real = engine._trigger

    def empty_or_is_true(key, value, scope):
        if key == "OR" and not engine._known(value):
            return True
        return real(key, value, scope)

    monkeypatch.setattr(engine, "_trigger", empty_or_is_true)
    (bad,) = _ask(engine, Condition("glod >= 100"))
    assert isinstance(bad, AnswerError)


@pytest.mark.parametrize("shift", [-1, 0, 1])
def test_error_next_to_its_line_is_never_lost_or_given_to_another_question(shift):
    questions = [Condition("a = yes"), Condition("glod >= 1"), Condition("c = yes")]
    script = build("ab12", questions)
    line = next(
        n for n, text in enumerate(script.text.splitlines(), start=1) if "glod >= 1" in text
    ) + shift
    entry = f'Error: "Unknown trigger: glod" in file: "run/{script.filename}" near line: {line}'
    errors = game_errors(script, [entry])
    assert 2 in errors
    assert 0 not in errors


def test_error_on_the_line_before_the_first_question_is_not_taken_for_the_frame():
    script = build("ab12", [Condition("glod >= 1")])
    first = next(
        n for n, text in enumerate(script.text.splitlines(), start=1) if "glod >= 1" in text
    )
    entry = f'Error in file: "run/{script.filename}" near line: {first - 1}'
    assert 1 in game_errors(script, [entry])


@pytest.mark.parametrize("text", ["gold >= 1\x00 }", "gold\x0b>= 1", "a = yes\u2028b = yes"])
def test_control_characters_are_refused(text):
    with pytest.raises(ValueError, match="control character"):
        tokenize(text)


def test_a_guard_still_protects_the_triggers_after_it(engine):
    engine.missing_scopes = {"liege"}
    engine.runtime_errors = {"liege = { gold >= 1 }": "unset scope"}
    script = build("ab12", [Condition("exists = liege liege = { gold >= 1 }")])
    for line in script.text.splitlines():
        if "liege = { gold" in line:
            assert line.index("exists = liege") < line.index("liege = { gold")
    assert _ask(engine, Condition("exists = liege liege = { gold >= 1 }")) == [False]


def test_trigger_if_is_asked_without_the_or_check(engine):
    engine.truth = {"a = yes": True}
    question = Condition("trigger_if = { limit = { a = yes } a = yes } a = yes")
    lines = question.body(Writer("ab12", 1))
    assert not any("always = no trigger_if" in line for line in lines)
    assert any("OR = { always = no a = yes }" in line for line in lines)
