"""Fake game for the experiment tests: dates, a value that moves with chance, failures."""

# ruff: noqa: S311  random numbers for tests, not for security
from __future__ import annotations

import random
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

from puppetking import dates

START = "1066.9.15"


class FakeGame:
    """Gold grows by a random amount each day.

    With ``replay=True`` every reload brings back the same chance, otherwise each
    reload draws new events.
    """

    def __init__(self, output: Path, *, replay: bool = False, seed: int = 1) -> None:
        self.output = output
        self.save_name = "Test_1066"
        self.save_date = START
        self.date: str | None = START
        self.gold = 0.0
        self.calls: list[str] = []
        self.steps: list[str] = []
        self.reloads = 0
        self.fail_on_reload: dict[int, BaseException] = {}
        self.exited = False
        self.process = SimpleNamespace(
            args=["ck3.exe", "-disable_ai"], poll=lambda: 1 if self.exited else None
        )
        self.replay = replay
        self._source = random.Random(seed)
        self._chance = random.Random(0)

    @contextmanager
    def step(self, name: str) -> Iterator[None]:
        self.steps.append(name)
        yield

    def reload(self) -> None:
        self.reloads += 1
        self.calls.append("reload")
        if self.reloads in self.fail_on_reload:
            self.date = None
            raise self.fail_on_reload[self.reloads]
        self.date = START
        self.gold = 100.0
        self._chance = random.Random(0 if self.replay else self._source.random())

    def _pass(self, days: int) -> None:
        assert self.date is not None
        self.date = dates.add_days(self.date, days)
        self.gold += sum(self._chance.gauss(0, 1) for _ in range(days))

    def advance(self, days: int) -> None:
        self.calls.append(f"advance {days}")
        self._pass(days)

    def wait_until(
        self,
        condition: Callable[[], object],
        *,
        max_days: int,
        step_days: int = 1,
        message: str | None = None,
    ) -> int:
        passed = 0
        while not condition():
            assert passed < max_days
            self.calls.append(f"wait {step_days}")
            self._pass(step_days)
            passed += step_days
        return passed


def read_gold(game: FakeGame) -> dict[str, object]:
    return {"gold": game.gold}


def give(amount: float) -> Callable[[FakeGame], None]:
    def prepare(game: FakeGame) -> None:
        game.gold += amount

    return prepare
