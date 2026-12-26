"""Series events, progress milestones and an optional Discord webhook.

A :class:`~puppetking.Series` emits :class:`SeriesEvent` objects to a user
callback (``on_event``) and, optionally, to a Discord webhook. The webhook
address is a secret: anyone who has it can post to the channel. It is read
only from the ``PUPPETKING_DISCORD_WEBHOOK`` environment variable or from the
``discord_webhook=`` argument, and it never appears in any file, log line,
exception message or ``repr()``.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.request
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from .estimate import format_duration

EVENT_KINDS: tuple[str, ...] = (
    "series_start",
    "scenario_end",
    "failure",
    "stalled",
    "milestone",
    "series_end",
)
DISCORD_ENV = "PUPPETKING_DISCORD_WEBHOOK"
DISCORD_PREFIXES: tuple[str, ...] = (
    "https://discord.com/api/webhooks/",
    "https://discordapp.com/api/webhooks/",
)
WEBHOOK_LABEL = "<webhook removed>"
# The slashes can be written in JSON ("\\/") or in another web address ("%2F").
_SLASH = r"(?:[\\/]|%5C|%2F)"
_ADDRESS_RE = re.compile(
    rf"""(?:https?(?::|%3A){_SLASH}|discord(?:app)?\.com{_SLASH}+api{_SLASH}"""
    rf"""|hooks\.[\w-]+\.[a-z]+{_SLASH}|webhooks?{_SLASH}+\d+{_SLASH})[^\s"'<>]+""",
    re.IGNORECASE,
)
_WEBHOOK_RE = re.compile(rf"webhook|(?:^|{_SLASH})hooks\.", re.IGNORECASE)
DISCORD_KINDS: frozenset[str] = frozenset({"series_end", "failure", "stalled", "milestone"})
DISCORD_MAX_CHARS = 2000
SEND_TIMEOUT_S = 5.0
FLUSH_TIMEOUT_S = 5.0

MILESTONE_HINT = (
    "Progress milestones are off: pass milestones=(25, 50, 75) to Series, "
    "or --ck3-milestones 25,50,75 to pytest, to be told along the way."
)

_urlopen = urllib.request.urlopen


@dataclass(frozen=True)
class SeriesEvent:
    """One event of a series: its kind, names and a small dict of data (never a path)."""

    kind: str
    series: str
    run: str | None
    scenario: str | None = None
    data: Mapping[str, Any] = field(default_factory=dict)


def check_milestones(milestones: Iterable[int] | None) -> tuple[int, ...]:
    """Validate milestone percentages (integers from 1 to 99), sorted without duplicates."""
    if milestones is None:
        return ()
    if isinstance(milestones, (str, bytes)):
        raise TypeError("milestones must be a list of integers, for example (25, 50, 75)")
    values: set[int] = set()
    for value in milestones:
        if isinstance(value, bool) or not isinstance(value, int):
            raise TypeError("milestones must be integers from 1 to 99")
        if not 1 <= value <= 99:
            raise ValueError("milestones must be integers from 1 to 99")
        values.add(value)
    return tuple(sorted(values))


def _check_webhook(address: object) -> str:
    if not isinstance(address, str):
        raise TypeError("the Discord webhook address must be a string")
    address = address.strip()
    if not address.startswith(DISCORD_PREFIXES):
        # Never echo the address: it is a secret, even when it is wrong.
        raise ValueError(
            "the Discord webhook address must start with "
            "https://discord.com/api/webhooks/ or https://discordapp.com/api/webhooks/"
        )
    return address


def hide_webhooks(text: str) -> str:
    """Replace every webhook address of ``text``, of Discord or of another service."""

    def hide(match: re.Match[str]) -> str:
        return WEBHOOK_LABEL if _WEBHOOK_RE.search(match.group(0)) else match.group(0)

    return _ADDRESS_RE.sub(hide, text)


def discord_message(event: SeriesEvent) -> str | None:
    """Short Discord text for ``event``, or ``None`` when Discord does not send it."""
    if event.kind not in DISCORD_KINDS:
        return None
    data = event.data
    where = event.series if event.scenario is None else f"{event.series} / {event.scenario}"
    if event.kind == "series_end":
        outcome = data.get("outcome", "passed")
        state = {"passed": "finished", "failed": "failed", "interrupted": "was interrupted"}
        text = f"Puppet King: series {where} {state.get(outcome, outcome)}"
        text += f" ({data.get('done', 0)} passed, {data.get('failed', 0)} failed"
        seconds = data.get("seconds")
        if isinstance(seconds, (int, float)):
            text += f", {format_duration(seconds)}"
        return text + ")"
    if event.kind == "failure":
        text = f"Puppet King: {where} failed"
        seconds = data.get("seconds")
        if isinstance(seconds, (int, float)):
            text += f" after {format_duration(seconds)}"
        return text + ", see report.md"
    if event.kind == "stalled":
        text = f"Puppet King: {where}: {data.get('label')} is taking much longer than usual"
        threshold = data.get("threshold_s")
        expected = data.get("expected_s")
        if isinstance(threshold, (int, float)) and isinstance(expected, (int, float)):
            text += f" ({format_duration(threshold)}, usually {format_duration(expected)})"
        return text
    text = f"Puppet King: series {event.series} is {data.get('percent')}% done"
    left = data.get("eta_s")
    if isinstance(left, (int, float)):
        text += f", about {format_duration(left)} left"
    return text


class DiscordNotifier:
    """Send short messages to a Discord webhook in background threads.

    Failures are logged without the address and ignored; :meth:`flush`
    waits at most a few seconds for pending messages.
    """

    def __init__(self, address: str, log: Callable[[str], None] | None = None) -> None:
        self.__address = _check_webhook(address)
        self.log = log
        self._threads: list[threading.Thread] = []

    def __repr__(self) -> str:
        return "DiscordNotifier(<webhook hidden>)"

    @classmethod
    def from_settings(
        cls, address: str | None, log: Callable[[str], None] | None = None
    ) -> DiscordNotifier | None:
        """Build a notifier from ``address`` or the environment variable, or return ``None``."""
        if address is None:
            address = os.environ.get(DISCORD_ENV, "").strip() or None
        if address is None:
            return None
        return cls(address, log)

    def _log(self, message: str) -> None:
        if self.log is None:
            return
        try:
            self.log(message)
        except Exception:  # noqa: BLE001
            return

    def _request(self, text: str) -> urllib.request.Request:
        from . import __version__

        body = json.dumps(
            {"content": text[:DISCORD_MAX_CHARS], "allowed_mentions": {"parse": []}}
        ).encode("utf-8")
        return urllib.request.Request(  # noqa: S310  address checked for Discord https prefix
            self.__address,
            data=body,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "User-Agent": f"puppetking/{__version__}",
            },
        )

    def _send(self, text: str) -> None:
        try:
            with _urlopen(self._request(text), timeout=SEND_TIMEOUT_S) as response:
                response.read()
        except Exception as exc:  # noqa: BLE001
            code = getattr(exc, "code", None)
            detail = f" {code}" if isinstance(code, int) else ""
            self._log(f"discord notification failed: {type(exc).__name__}{detail}")

    def send(self, event: SeriesEvent) -> None:
        """Queue the message for ``event`` when Discord sends this kind."""
        text = discord_message(event)
        if text is None:
            return
        thread = threading.Thread(target=self._send, args=(text,), daemon=True)
        self._threads.append(thread)
        thread.start()

    def flush(self, timeout: float = FLUSH_TIMEOUT_S) -> None:
        """Wait at most ``timeout`` seconds in total for pending messages."""
        deadline = time.monotonic() + timeout
        for thread in self._threads:
            thread.join(max(0.0, deadline - time.monotonic()))
        self._threads = [t for t in self._threads if t.is_alive()]


__all__ = [
    "DISCORD_ENV",
    "EVENT_KINDS",
    "MILESTONE_HINT",
    "DiscordNotifier",
    "SeriesEvent",
    "check_milestones",
    "discord_message",
]
