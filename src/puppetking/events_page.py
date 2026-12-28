"""``events-NNN.html``: the events of a mod and their windows, on one page.

It shows the data of ``events-NNN.json`` and the images of ``captures``, with the same rules as
``report.html``: nothing is trusted, and nothing comes from the network.
"""

from __future__ import annotations

from typing import Any

from .report_html import render_page

__all__ = ["render_events_page"]


def render_events_page(data: dict[str, Any]) -> str:
    """Render the page from ``Results.as_dict()``."""
    return render_page("events.html", ("style.css", "events.css"), ("common.js", "events.js"), data)
