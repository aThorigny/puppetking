"""The version of the package, and the versions of the game it was measured on."""

from __future__ import annotations

import argparse
import re
import tomllib
from pathlib import Path

import pytest

import puppetking
from puppetking import selfcheck
from puppetking.measured_versions import (
    CHECK_COMMAND,
    MEASURED_VERSIONS,
    describe_version,
    version_notice,
)

ROOT = Path(__file__).resolve().parents[1]


def test_version_matches_pyproject() -> None:
    pyproject_path = Path(__file__).resolve().parents[1] / "pyproject.toml"
    pyproject = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
    expected = pyproject["project"]["version"]
    actual = puppetking.__version__
    assert actual == expected, (
        f"puppetking.__version__ ({actual!r}) does not match "
        f"pyproject.toml project.version ({expected!r})"
    )


# --- versions of the game ---
def test_a_measured_version_gives_no_notice():
    for version in MEASURED_VERSIONS:
        assert version_notice(version) is None
        assert describe_version(version) == version


@pytest.mark.parametrize("version", ["1.21.3", "1.21", "1.21.1", "1.21.1.10", "2.0"])
def test_another_version_gives_a_notice_with_the_command(version):
    notice = version_notice(version)
    assert notice is not None and notice == describe_version(version)
    assert notice.startswith(f"{version}, never measured")
    assert CHECK_COMMAND in notice


def test_an_unreadable_version_is_unknown():
    assert version_notice(None) is None
    assert describe_version(None) == "unknown"


def test_the_check_command_is_accepted_by_selfcheck():
    parser = argparse.ArgumentParser()
    selfcheck.add_command(parser.add_subparsers(dest="command"))
    start, _, arguments = CHECK_COMMAND.partition("puppetking ")
    assert start == "python -m "
    args = parser.parse_args(arguments.split())
    assert (args.command, args.save) == ("selfcheck", "NAME")


def _documents() -> dict[str, str]:
    names = ("README.md", "README.fr.md", "docs/faq.md", "docs/README.md", "docs/measured-facts.md")
    return {name: (ROOT / name).read_text(encoding="utf-8") for name in names}


def _missing(documents: dict[str, str], versions: tuple[str, ...]) -> list[str]:
    """Return what the documents do not say, or say about other versions."""
    badge = f"badge/CK3-{'%20%7C%20'.join(versions)}%20tested-"
    expected = [
        ("README.md", badge),
        ("README.md", f"[![CK3 {' and '.join(versions)} tested]"),
        ("README.md", f"(**CK3 {'** or **'.join(versions)}**)"),
        ("README.fr.md", badge),
        ("README.fr.md", f"[![CK3 {' et '.join(versions)} testés]"),
        ("README.fr.md", f"(**CK3 {'** ou **'.join(versions)}**)"),
        ("docs/faq.md", f"(**CK3 {'** or **'.join(versions)}**)"),
        ("docs/faq.md", f"The in-game test suite was last run on CK3 {versions[-1]}.\n"),
        ("docs/README.md", f"(`[T]` on CK3 {' or '.join(versions)})"),
    ]
    missing = [f"{name}: {text}" for name, text in expected if text not in documents[name]]
    # A version is measured once the whole in-game suite passed on it.
    passed = re.findall(
        r"passed (\d+) out of \1 on CK3 (\d+(?:\.\d+)+)", documents["docs/measured-facts.md"]
    )
    if {version for _, version in passed} != set(versions):
        missing.append(f"docs/measured-facts.md: full runs of the suite on {versions}")
    return missing


def test_the_docs_and_the_badge_name_the_measured_versions():
    assert _missing(_documents(), MEASURED_VERSIONS) == []


@pytest.mark.parametrize("versions", [(*MEASURED_VERSIONS, "9.9"), MEASURED_VERSIONS[:1]])
def test_a_list_that_does_not_match_the_docs_is_seen(versions):
    named = {line.split(":")[0] for line in _missing(_documents(), versions)}
    assert named == set(_documents())
