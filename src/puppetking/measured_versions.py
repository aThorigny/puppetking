"""The versions of Crusader Kings III on which Puppet King was measured.

This is the only list. ``tests/test_version.py`` checks that the badge and the docs say the
same. Add a version only after the in-game test suite passed on it, in full, and note that
run in ``docs/measured-facts.md``.
"""

from __future__ import annotations

# Oldest first.
MEASURED_VERSIONS = ("1.21.1.1", "1.21.2")

CHECK_COMMAND = "python -m pytest tests/test_game_live.py --run-game --ck3-save NAME"


def version_notice(version: str | None) -> str | None:
    """Return what to say about ``version``, or ``None`` when it was measured or is unknown."""
    if version is None or version in MEASURED_VERSIONS:
        return None
    return (
        f"{version}, never measured with Puppet King (measured: {', '.join(MEASURED_VERSIONS)}). "
        "It may work. To check, with a throwaway save and the source code of Puppet King: "
        f"{CHECK_COMMAND}"
    )


def describe_version(version: str | None) -> str:
    """Return ``version`` for a log or a header, with the notice if there is one."""
    return version_notice(version) or version or "unknown"
