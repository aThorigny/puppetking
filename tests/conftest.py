"""Shared pytest configuration.

The ``game`` marker, the ``--run-game`` / ``--ck3-*`` options and the fixtures come from
the package's own pytest plugin (``puppetking.pytest_plugin``), loaded through its
``pytest11`` entry point once the package is installed (``pip install -e .``). When the
tests run from a source tree without that entry point (``PYTHONPATH=src``), load it here.
Loading it both ways would fail: pytest refuses to register a plugin twice.
"""

from __future__ import annotations

from importlib.metadata import entry_points

import pytest
import windows_stubs

windows_stubs.install()

PLUGIN = "puppetking.pytest_plugin"

pytest_plugins = ["pytester"]
if not any(ep.value == PLUGIN for ep in entry_points(group="pytest11")):
    pytest_plugins.append(PLUGIN)


@pytest.fixture(autouse=True)
def _no_discord_webhook(monkeypatch):
    """Never let a real Discord webhook from the environment reach a test run."""
    monkeypatch.delenv("PUPPETKING_DISCORD_WEBHOOK", raising=False)


@pytest.fixture(autouse=True)
def _own_app_data(monkeypatch, tmp_path_factory):
    """Keep the timings and the session records of this computer out of the tests."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path_factory.mktemp("appdata")))


class FakeWatcher:
    """Stands for the process that restores the files after a sudden stop."""

    def __init__(self, watch):
        self.watch = watch
        self.in_job = False
        self.events: list[object] = []

    def is_alive(self) -> bool:
        return "released" not in self.events

    def game_started(self, pid: int) -> None:
        self.events.append(pid)

    def release(self) -> None:
        self.events.append("released")


@pytest.fixture(autouse=True)
def watchers(monkeypatch) -> list[FakeWatcher]:
    """Never start the real watching process around a simulated game; list the fake ones."""
    started: list[FakeWatcher] = []

    def start(watch):
        started.append(FakeWatcher(watch))
        return started[-1]

    monkeypatch.setattr("puppetking.restore_watch.start", start)
    return started


@pytest.fixture(autouse=True)
def _default_user_dir(request, monkeypatch):
    """Ignore the CK3_USER_DIR of this computer, except in the tests that launch the game."""
    if request.node.get_closest_marker("game") is None:
        monkeypatch.delenv("CK3_USER_DIR", raising=False)
