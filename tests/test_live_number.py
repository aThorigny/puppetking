"""Numbers read from the game: what is accepted, and what is refused."""

from __future__ import annotations

from decimal import Decimal

import pytest
from live_fakes import FakeScriptEngine

from puppetking.live_number import Value, parse_number
from puppetking.live_script import AnswerError, build, read


@pytest.mark.parametrize(
    ("number", "times", "negative", "expected"),
    [
        ("0", "0", False, 0.0),
        ("159", "159000", False, 159.0),
        ("7.38329", "7383.29", False, 7.38329),
        ("7.38", "7383.29", False, 7.38329),  # rounded for the player
        ("7", "7383", False, 7.383),  # no decimals at all
        ("8", "7,900", False, 7.9),  # rounded up
        ("0", "383", False, 0.383),
        ("0.00", "-0.01", True, -0.00001),
        ("1,234.5", "1,234,500", False, 1234.5),
        ("1.234,5", "1.234.500", False, 1234.5),  # other separators
        ("1 234,5", "1 234 500", False, 1234.5),
        ("1\u00a0234", "1\u00a0234\u00a0000", False, 1234.0),
        ("1,234", "1,234,000", False, 1234.0),
        ("1,234", "1234", False, 1.234),  # a decimal comma
        ("1.234", "1,234", False, 1.234),
        ("-20", "-20000", True, -20.0),
        ("\u221220", "\u221220,000", True, -20.0),
        ("+5", "+5000", False, 5.0),
    ],
)
def test_number_is_read(number, times, negative, expected):
    assert parse_number(number, times, negative) == expected


@pytest.mark.parametrize(
    ("number", "times", "negative"),
    [
        ("yes", "yes", False),
        ("", "", False),
        ("#N -20#!", "#N -20000#!", True),
        ("12", "15000", False),  # do not agree
        ("20", "20000", True),  # sign lost
        ("-20", "-20000", False),
        ("0", "0", True),  # too small to be seen
        ("184467440737075516.16", "184467440717551616", True),  # -20 as an unsigned number
        ("9223372036854775808", "9223372036854775808000", False),
        ("1,2,3", "1,2,3,000", False),
        ("1.2K", "1234", False),
    ],
)
def test_doubtful_number_is_refused(number, times, negative):
    with pytest.raises(AnswerError):
        parse_number(number, times, negative)


@pytest.mark.parametrize("style", ["{:f}", "{:,f}", "{:.2f}", "{:,.0f}"])
def test_every_style_gives_the_number_or_an_error(style):
    for value in map(Decimal, ("0", "0.001", "-0.5", "1", "999.99", "-1000", "1234.567", "98765")):
        shown = [style.format(value), style.format(value * 1000)]
        try:
            result = parse_number(*shown, value < 0)
        except AnswerError:
            continue
        assert abs(Decimal(str(result)) - value) <= Decimal("0.0005"), (shown, result)


@pytest.mark.parametrize(
    "text",
    ["", "gold >= 100", "gold prestige", "yes", '"gold"', "gold }", "@x", "{ value = 1 } days = 5"],
)
def test_text_that_is_not_a_value_is_refused(text):
    with pytest.raises(ValueError):
        Value(text)


def _ask(engine, *questions):
    script = build("ab12", questions)
    debug, errors = engine.run(script.filename, script.text.encode("utf-8-sig"))
    return read(script, debug, errors)


def test_values_are_read_and_no_variable_is_left():
    engine = FakeScriptEngine()
    engine.numbers = {"gold": Decimal("28.51557"), "{ value = gold multiply = -2 }": Decimal(-57)}
    questions = [Value("gold"), Value("{ value = gold multiply = -2 }", "title:k_x.holder")]
    assert _ask(engine, *questions) == [28.51557, -57.0]
    assert engine.variables == {}


def test_value_that_the_game_does_not_find_is_an_error():
    (result,) = _ask(FakeScriptEngine(), Value("var:never_set"))
    assert "no value" in str(result)


def test_incomplete_answer_is_an_error():
    with pytest.raises(AnswerError, match="complete"):
        Value("gold").read({"number": "5", "sign": "positive"})
