"""A fake game that writes small readable saves, shared by the scenario tests."""

from __future__ import annotations

import types
from contextlib import contextmanager
from pathlib import Path

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "saves"


def fixture_save(gold: float = 215.5, *, player: int = 50001) -> bytes:
    """A hand-written save: Berengar (50001) alive, with the given gold."""
    meta = (FIXTURES / "plain_1066_meta.txt").read_bytes().replace(b"\r\n", b"\n")
    state = (FIXTURES / "characters_1066_gamestate.txt").read_bytes().replace(b"\r\n", b"\n")
    state = state.replace(b"value=215.5", b"value=" + str(gold).encode())
    state = state.replace(b"character=50001", b"character=" + str(player).encode())
    return f"SAV01005d8326f0{len(meta):08x}\n".encode("ascii") + meta + state


class FakeScreen:
    def __init__(self, text: str = "") -> None:
        self.text = text
        self.captures: list = []

    def wait_for_text(self, expected: str, timeout: float) -> None:
        if expected not in self.text:
            raise RuntimeError(f"expected text not found after {timeout:g} s: {expected!r}")


class FakeGame:
    """Records each action; ``run`` can change the gold or add error.log lines."""

    def __init__(self, output: Path, *, user_dir: Path | None = None) -> None:
        self.output = Path(output)
        self.calls: list[tuple] = []
        self.gold = 115.5
        self.player = 50001
        self.replies: dict[str, str] = {}
        self.fail_on: dict[str, BaseException] = {}
        self.log: list[str] = []
        self.screen: FakeScreen | None = FakeScreen("My Event")
        self.guardian = types.SimpleNamespace(
            user_dir=user_dir, saves_dir=self.output / "_fake_saves"
        )
        self.process = types.SimpleNamespace(poll=lambda: None)
        self.date = "1066.9.15"
        self.game_version = "1.21.1.1"
        self.report = None
        self.history: list = []
        self.timings: tuple = ()
        self.current_step_path: tuple[str, ...] = ()

    def _act(self, *call: object) -> None:
        self.calls.append(call)
        if call[0] in self.fail_on:
            raise self.fail_on[call[0]]

    @contextmanager
    def step(self, name: str):
        previous = self.current_step_path
        self.current_step_path = (*previous, name)
        try:
            yield
        finally:
            self.current_step_path = previous

    def run(self, command: str, **kwargs: object) -> None:
        self._act("run", command, kwargs)
        self.history.append(
            types.SimpleNamespace(command=command, step_path=self.current_step_path, probe=False)
        )
        if command.startswith("effect add_gold = "):
            self.gold += float(command.rpartition(" ")[2])
        if command.startswith("effect log "):
            self.log.append(command.removeprefix("effect log "))

    def response(self, command: str) -> str:
        self._act("response", command)
        return self.replies[command]

    def advance(self, days: int, **kwargs: object) -> None:
        self._act("advance", days, kwargs)

    def advance_to(self, date: str, **kwargs: object) -> None:
        self._act("advance_to", date, kwargs)

    def expect_text(self, text: str, *, within_days: int, step_days: int) -> None:
        self._act("expect_text", text, within_days, step_days)

    def shortcut(self, name: str) -> None:
        self._act("shortcut", name)

    def reload(self, **kwargs: object) -> None:
        self._act("reload", kwargs)
        self.gold = 115.5

    def save(self, name: str, **kwargs: object) -> Path:
        self._act("save", name, kwargs)
        self.output.mkdir(parents=True, exist_ok=True)
        path = self.output / f"{name}.ck3"
        path.write_bytes(fixture_save(self.gold, player=self.player))
        return path

    def errors(self) -> list[str]:
        return list(self.log)
