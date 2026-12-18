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

PLUGIN = "puppetking.pytest_plugin"

pytest_plugins = ["pytester"]
if not any(ep.value == PLUGIN for ep in entry_points(group="pytest11")):
    pytest_plugins.append(PLUGIN)


@pytest.fixture(autouse=True)
def _no_discord_webhook(monkeypatch):
    """Never let a real Discord webhook from the environment reach a test run."""
    monkeypatch.delenv("PUPPETKING_DISCORD_WEBHOOK", raising=False)
