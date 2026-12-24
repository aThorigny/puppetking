"""docs/game-updates.md names real files, headings, commands, options and steps."""

from __future__ import annotations

import argparse
import re
import shlex
from pathlib import Path

import pytest

from puppetking.selfcheck import STEPS

ROOT = Path(__file__).resolve().parents[1]
GUIDE = ROOT / "docs" / "game-updates.md"
TEXT = GUIDE.read_text(encoding="utf-8")
COMMANDS = re.findall(r"^ *python -m (.+)$", TEXT, re.MULTILINE)
COMMANDS += re.findall(r"`python -m (puppetking [^`]+)`", TEXT)


def _anchors(page: Path) -> set[str]:
    """Anchors that GitHub gives to the headings of a page."""
    headings = re.findall(r"^#+ (.+)$", page.read_text(encoding="utf-8"), re.MULTILINE)
    return {re.sub(r"[^\w\- ]", "", title.lower()).replace(" ", "-") for title in headings}


def test_links_lead_to_a_file_and_a_heading():
    links = [link for link in re.findall(r"\]\(([^)]+)\)", TEXT) if "://" not in link]
    assert links
    for link in links:
        name, _, anchor = link.partition("#")
        page = (GUIDE.parent / name).resolve() if name else GUIDE
        assert page.is_file(), link
        assert not anchor or anchor in _anchors(page), link


@pytest.mark.parametrize(
    "name", ["README.md", "README.fr.md", "docs/README.md", "docs/faq.md", "docs/measured-facts.md"]
)
def test_the_guide_is_linked(name):
    assert "game-updates.md" in (ROOT / name).read_text(encoding="utf-8")


def test_the_issue_form_asks_for_the_self_check():
    form = (ROOT / ".github/ISSUE_TEMPLATE/game_update.yml").read_text(encoding="utf-8")
    assert "python -m puppetking selfcheck --save NAME" in form
    assert "blob/main/docs/game-updates.md" in form


def test_the_steps_of_the_self_check_have_their_real_names():
    titles = {step.title for step in STEPS if not step.closing}
    table = TEXT.partition("| Failed step |")[2].partition("\n\n")[0]
    named = {name for row in table.splitlines()[2:] for name in _code(row.split("|")[1])}
    assert named == titles
    assert "`launch the game and load the save` failed" in TEXT


def _code(cell: str) -> list[str]:
    return re.findall(r"`([^`]+)`", cell)


class _Parsed(Exception):
    pass


@pytest.mark.parametrize("command", [c for c in COMMANDS if c.startswith("puppetking ")])
def test_puppetking_commands_are_accepted(command, monkeypatch):
    pytest.importorskip("winreg", reason="the main command line needs Windows")
    from puppetking import __main__ as cli

    parse = argparse.ArgumentParser.parse_args

    def parse_only(self, args=None, namespace=None):
        raise _Parsed(parse(self, args, namespace).command)

    monkeypatch.setattr(argparse.ArgumentParser, "parse_args", parse_only)
    words = shlex.split(command)[1:]
    with pytest.raises(_Parsed, match=f"^{words[0]}$"):
        cli.main(words)


@pytest.mark.parametrize("command", [c for c in COMMANDS if c.startswith("pytest ")])
def test_pytest_commands_use_real_options_and_files(command, pytestconfig):
    for word in shlex.split(command):
        if word.startswith("--"):
            pytestconfig.getoption(word)  # raises ValueError for an unknown option
        elif word.startswith("tests/"):
            assert (ROOT / word).is_file()


def test_the_results_files_are_those_compared():
    written = re.findall(r"--ck3-results (\S+)", TEXT)
    assert f"compare-runs {' '.join(written)}\n" in TEXT
    saved = re.search(r"--save-baseline (\S+)", TEXT)
    read = re.search(r" --baseline (\S+)", TEXT)
    assert saved and read and saved[1] == read[1]
