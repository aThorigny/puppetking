"""The page of ``try-events``: only its own script, texts that stay texts, no verdict."""

from __future__ import annotations

import base64
import hashlib
import json
import re

from puppetking.events_page import render_events_page

HOSTILE = "<img src=x onerror=alert(1)></script><script>alert(2)</script>{{CSP}} & \"q\" 'q'"


def _data(**fields) -> dict:
    event = {
        "id": "town.1",
        "title": HOSTILE,
        "file": "events/a.txt",
        "line": 3,
        "type": "character_event",
        "hidden": False,
        "scope": "character",
        "state": "fired",
        "to_check": True,
        "reason": None,
        "reply": "Fired Event: town.1",
        "windows": [],
        "other_screens": [{"why": HOSTILE, "image": None}],
        "notes": [HOSTILE],
        "errors": [{"text": HOSTILE, "count": 2}],
        "seconds": 12.5,
    }
    return {
        "format": 1,
        "puppetking_version": "0.5.0",
        "game_version": "1.21.2",
        "mod": "mod/pk_sample.mod",
        "save": "demo",
        "started_at": "2026-12-24T14:02:00+01:00",
        "seconds": 30.0,
        "complete": True,
        "stopped": None,
        "captures": True,
        "file_problems": [],
        "loading_errors": [],
        "events": [event],
        **fields,
    }


def test_texts_of_the_mod_never_leave_the_data_block():
    data = _data()
    page = render_events_page(data)
    assert "alert(1)" in page and "<img src=x" not in page and "<script>alert" not in page
    block = re.search(r'<script type="application/json" id="report-data">(.*?)</script>', page)
    assert block is not None and json.loads(block[1]) == data


def test_the_policy_allows_only_the_style_and_script_of_the_page():
    page = render_events_page(_data())
    policy = re.search(r'Content-Security-Policy" content="([^"]+)"', page)
    assert policy is not None and "default-src 'none'" in policy[1]
    for tag in ("script", "style"):
        source = re.search(rf"<{tag}>(.*?)</{tag}>", page, re.DOTALL)
        assert source is not None
        digest = base64.b64encode(hashlib.sha256(source[1].encode()).digest()).decode()
        assert f"{tag}-src 'sha256-{digest}'" in policy[1]
    assert not re.search(r"(?:src|href)=\"https?:", page)


def test_the_page_gives_no_verdict():
    page = render_events_page(_data())
    assert "does not say if an event is good or broken" in page
    assert "This may be a bug, or only come from firing the event on its own" in page
    assert "{{" not in page.replace("{{CSP}}", "")
