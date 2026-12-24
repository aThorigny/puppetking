"""Live questions in the real game. Skipped unless ``--run-game`` is passed.

Run on a throwaway, non-Ironman save with a played character::

    python -m pytest tests/test_live_query_game.py --run-game --ck3-save NAME -v -s

Each test prints what the game answered and how long it took: these are the values to
record in ``docs/measured-facts.md``. The first test only prints the raw lines of one
question file, so the open points get measured even if every checked answer is refused.
The last test enters observe mode, so it stays last.
"""

from __future__ import annotations

import secrets
import time
from contextlib import suppress

import pytest

from puppetking import LiveQueryError, Save, live_script
from puppetking.debug_log import DebugLog
from puppetking.live_number import Value
from puppetking.live_script import Condition

pytestmark = pytest.mark.game


@pytest.fixture(autouse=True)
def _show_log(game):
    """Print the raw lines of both logs, whatever the result of the test."""
    game.debug_log.read()
    start = len(game.debug_log.lines)
    error_path = game.error_log.path
    error_start = error_path.stat().st_size if error_path.exists() else 0
    begin = time.monotonic()
    yield
    print(f"\n--- {time.monotonic() - begin:.1f} s")
    game.debug_log.read()
    for line in game.debug_log.lines[start:]:
        if "PUPPETKING|" in line or "puppetking_q_" in line or "console_" in line:
            print("debug.log:", line)
    if error_path.exists():
        with error_path.open("rb") as f:
            f.seek(error_start)
            print("error.log:", f.read(20_000).decode("utf-8", errors="replace"))


def test_raw_lines_of_one_question_file(game):
    """Run one question file by hand and print both logs, without judging the answers.

    The extra lines ask what an empty ``OR`` and an empty ``limit`` are worth, and
    whether an unknown trigger and the answers reach ``error.log``, and when.
    """
    token = secrets.token_hex(4)
    script = live_script.build(
        token,
        [
            Condition("always = yes"),
            Condition("always = no"),
            Condition("glod >= 100"),
            Condition("gold >= 0 glod >= 100"),
            Condition("county_control >= 0"),
            Value("{ value = 0 subtract = 1234.5 }"),
        ],
    )
    say = live_script.Writer(token, 0).say

    def ask(limit: str, word: str) -> str:
        yes, no = say(f"{word}=yes"), say(f"{word}=no")
        return f"if = {{ limit = {{ {limit} }} {yes} }} else = {{ {no} }}"

    extra = [
        ask("OR = { }", "empty_or"),
        ask("", "empty_limit"),
        say("raw_end=yes"),
    ]
    print("\n" + script.text + "\n".join(extra))
    _run_by_hand(game, script.filename, script.text + "\n".join(extra) + "\n")


def _run_by_hand(game, name: str, text: str) -> None:
    """Run ``text`` as an effect file and leave both logs time to be written."""
    run_dir = game.guardian.user_dir / "run"
    made_dir = not run_dir.is_dir()
    run_dir.mkdir(exist_ok=True)
    path = run_dir / name
    with path.open("xb") as file:  # never replaces a file of the player
        file.write(text.encode("utf-8-sig"))
    try:
        game.run(f"run {name}")
        time.sleep(2)
        game.run("effect debug_log_date = yes")  # releases the lines held back in debug.log [T]
        time.sleep(5)
        game.run("effect debug_log_date=yes")
        time.sleep(5)
    finally:
        with suppress(OSError):
            path.unlink()
        if made_dir:
            with suppress(OSError):
                run_dir.rmdir()


def test_error_log_writes_the_same_numbers_and_every_repeated_line(game):
    """Answers are read from ``error.log`` only: it must say what ``debug.log`` says."""
    token = secrets.token_hex(4)
    lines = []
    amounts = ("7.38329", "-20", "1234.5", "-12345", "1234567", "0", "0.00001")
    for number, amount in enumerate(amounts, start=1):
        name = f"puppetking_{token}_{number}"
        text = f"{live_script.MARK}|{token}|{number}|n=[GetGlobalVariable('{name}').GetValue]"
        lines += [
            f"set_global_variable = {{ name = {name} value = {amount} }}",
            f'debug_log = "{text}"',
            f'error_log = "{text}"',
            f"remove_global_variable = {name}",
        ]
    same = f"{live_script.MARK}|{token}|0|same=yes"
    lines += [f'error_log = "{same}"'] * 20
    lines.append(f'error_log = "{live_script.MARK}|{token}|0|end=yes"')  # releases the last one
    errors = DebugLog(game.error_log.path)
    errors.skip_existing()
    game.debug_log.read()
    start = len(game.debug_log.lines)
    _run_by_hand(game, f"{live_script.FILE_PREFIX}{token}.txt", "\n".join(lines) + "\n")
    errors.read()
    game.debug_log.read()

    def numbers(log: list[str], level: str) -> list[str]:
        mark = f"{live_script.MARK}|{token}|"
        return [x.partition(mark)[2] for x in log if mark in x and level in x and "|n=" in x]

    written = numbers(errors.lines, "][E][")
    print(written)
    assert len(written) == len(amounts)
    assert written == numbers(game.debug_log.lines[start:], "][D][")
    assert sum(same in line for line in errors.lines) == 20


def test_true_and_false(game):
    assert game.is_true("always = yes") is True
    assert game.is_true("always = no") is False


def test_numbers_as_the_game_writes_them(game):
    wanted = {
        "small": (7.38329, "{ value = 7.38329 }"),
        "negative": (-20.0, "{ value = 0 subtract = 20 }"),
        "thousands": (1234.5, "{ value = 1234.5 }"),
        "negative_thousands": (-12345.0, "{ value = 0 subtract = 12345 }"),
        "million": (1_234_567.0, "{ value = 1234567 }"),
        "zero": (0.0, "{ value = 0 }"),
    }
    read = game.values({name: text for name, (_, text) in wanted.items()})
    assert read == pytest.approx({name: number for name, (number, _) in wanted.items()})


def test_gold_matches_the_save_of_the_same_day(game):
    live = game.values({"gold": "gold", "same_by_root": ("root.primary_title.holder", "gold")})
    path = game.save(f"pk_live_gold_{int(time.time())}")
    with Save.open(path) as save:
        gold = save.character(save.player_id).gold
    assert live == pytest.approx({"gold": gold, "same_by_root": gold}, abs=0.001)


def test_questions_leave_the_save_unchanged(game):
    stamp = int(time.time())
    before = game.save(f"pk_live_before_{stamp}")
    game.is_true("gold >= 0")
    game.values({"gold": "gold"})
    after = game.save(f"pk_live_after_{stamp}")
    assert b"puppetking_" not in after.read_bytes()
    with Save.open(before) as old, Save.open(after) as new:
        player = old.player_id
        assert new.character(player).gold == old.character(player).gold


def test_missing_scope_is_an_error(game):
    with pytest.raises(LiveQueryError) as caught:
        game.is_true("is_alive = yes", scope="title:k_puppetking_nowhere.holder")
    print(caught.value)


@pytest.mark.parametrize("condition", ["glod >= 100", "gold >= 0 glod >= 100"])
def test_unknown_trigger_is_an_error(game, condition):
    with pytest.raises(LiveQueryError) as caught:
        game.is_true(condition)
    print(caught.value)


def test_trigger_in_the_wrong_scope_is_an_error(game):
    with pytest.raises(LiveQueryError) as caught:
        game.is_true("county_control >= 0")
    print(caught.value)


def test_unknown_value_is_an_error(game):
    with pytest.raises(LiveQueryError) as caught:
        game.value("glod")
    print(caught.value)


def test_explain_thirty_conditions_in_one_file(game):
    result = game.explain([f"gold >= {-n}" for n in range(1, 30)] + ["always = no"])
    print(result)
    assert result.ok is False
    assert result.blocking == ["always = no"]
    assert result.unknown == []


def test_observe_mode_has_no_played_character(game):
    game.run("observe")
    with pytest.raises(LiveQueryError) as caught:
        game.is_true("is_alive = yes")
    print(caught.value)
    with pytest.raises(LiveQueryError):
        game.is_true("is_alive = yes", scope="primary_title.holder")
    assert game.is_true("exists = holder", scope="title:e_hre") is True
