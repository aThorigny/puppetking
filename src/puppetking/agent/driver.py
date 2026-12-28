"""The real :class:`~puppetking.agent.session.Backend`: Crusader Kings III on Windows."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from ..game import (
    Game,
    GameBusy,
    PilotError,
    game_turn,
    is_another_game_running,
    is_game_running,
    launch_user_dir,
)
from ..game_queue import GameInUse, Turn, Waiting
from ..guardian import Guardian
from .policy import Policy, PolicyError
from .session import Control


class OperationCancelled(PilotError):
    """Raised inside a waiting loop when the agent or the person stopped the operation."""


class AgentGame(Game):
    """A :class:`Game` whose waiting loops can be stopped from another thread.

    Every waiting loop of ``Game`` calls ``_ensure_alive``, which makes it the one place
    where a cancellation is noticed. Two parts are protected: sending a command, so that
    ``history`` always matches what the game received, and reloading, which would leave a
    menu open.
    """

    control: Control

    def __init__(self, process, *args, **kwargs):
        super().__init__(process, *args, **kwargs)
        self.control.game_started(process.pid)

    @classmethod
    def _start_watcher(cls, guardian: Guardian, output: Path) -> None:
        """Do nothing: the session has its own process for that, the keeper."""

    def _ensure_alive(self) -> None:
        if self.control.cancelled():
            raise OperationCancelled("stopped on request")
        super()._ensure_alive()

    def _run(self, command: str, timeout: float = 15, probe: bool = False) -> None:
        with self.control.hold():
            super()._run(command, timeout, probe)

    def _reload(self, timeout: float, menu_timeout: float) -> None:
        with self.control.hold():
            super()._reload(timeout, menu_timeout)


class GameBackend:
    """Launch and look for the real game, in the user folder that ``policy`` asks for."""

    keeper_command: list[str] | None = None

    def __init__(self, policy: Policy):
        try:
            self._user_dir, _ = launch_user_dir(policy.user_dir, policy.game_options)
        except (PilotError, ValueError) as exc:
            raise PolicyError(str(exc)) from None

    def user_dir(self) -> Path:
        return self._user_dir

    def is_running(self) -> bool:
        return is_game_running()

    def is_another_running(self, pid: int) -> bool:
        return is_another_game_running(pid)

    def wait_for_game(
        self,
        policy: Policy,
        *,
        what: str,
        on_news: Callable[[Waiting], None],
        stop: Callable[[], bool],
    ) -> Turn:
        try:
            return game_turn(
                what,
                wait=policy.wait_minutes * 60,
                user_dir=policy.user_dir,
                options=policy.game_options,
                say=lambda line: None,  # the agent asks for the news
                on_news=on_news,
                stop=stop,
            )
        except GameBusy as exc:
            raise GameInUse(str(exc), {}) from None

    def launch(
        self,
        policy: Policy,
        control: Control,
        *,
        save: str,
        folder: Path,
        ai: bool,
        mods: tuple[str, ...],
    ) -> Game:
        # Game.launch builds the object itself: hand it the control through the class.
        session_game = type("AgentGame", (AgentGame,), {"control": control})
        return session_game.launch(
            save,
            output=folder,
            ai=ai,
            mods=mods,
            options=policy.game_options,
            mouse_policy=policy.mouse,
            console_scancode=policy.console_scancode,
            user_dir=policy.user_dir,
        )
