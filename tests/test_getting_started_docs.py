"""The path for newcomers names real commands, and links between the guides work."""

from __future__ import annotations

import argparse
import re
import shlex
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
GUIDE = ROOT / "docs" / "getting-started.md"
PAGES = [*sorted((ROOT / "docs").glob("*.md")), *ROOT.glob("README*.md"), ROOT / "ROADMAP.md"]
ONLINE = "https://github.com/aThorigny/puppetking/blob/main/"
COMMAND_RE = re.compile(r"^ *python -m (puppetking .+)$", re.MULTILINE)


def _text(page: Path) -> str:
    return page.read_text(encoding="utf-8")


def _without_code(page: Path) -> str:
    return re.sub(r"^ *```.*?^ *```", "", _text(page), flags=re.MULTILINE | re.DOTALL)


def _anchors(page: Path) -> set[str]:
    """Anchors that GitHub gives to the headings of a page, and those written by hand."""
    text = _without_code(page)
    titles = (re.sub(r"\]\([^)]*\)", "]", t) for t in re.findall(r"^#+ (.+)$", text, re.MULTILINE))
    slugs = {re.sub(r"[^\w\- ]", "", title.lower()).replace(" ", "-") for title in titles}
    return slugs | set(re.findall(r'<a id="([^"]+)">', text))


@pytest.mark.parametrize("page", PAGES, ids=lambda page: page.name)
def test_links_lead_to_a_file_and_a_heading(page):
    for link in re.findall(r"\]\(([^)\s]+)\)", _without_code(page)):
        name, _, anchor = link.partition("#")
        if name.startswith(ONLINE):
            target = ROOT / name.removeprefix(ONLINE)
        elif "://" in name or name.startswith("mailto:"):
            continue
        else:
            target = page.parent / name if name else page
        assert target.exists(), link
        if anchor and target.suffix == ".md":
            assert anchor in _anchors(target), link


def test_old_links_to_the_guide_still_work():
    # Published versions, their messages and other sites link to these parts, which moved.
    old = {
        "prerequisites",
        "1-install-puppet-king",
        "2-check-your-environment-with-doctor",
        "check-that-everything-works-in-the-game",
        "which-saves-work",
        "list-your-saves",
        "how-to-get-a-readable-save",
        "3-run-your-first-script",
        "4-where-to-find-the-produced-files",
        "5-test-an-effect-file",
    }
    assert old <= _anchors(GUIDE)


@pytest.mark.parametrize("name", ["docs/getting-started.md", "README.md", "README.fr.md"])
def test_the_path_is_the_same_everywhere(name):
    path = _text(ROOT / name)
    if name.startswith("README"):
        path = re.split(r"^## (?:Quick Start|Démarrage rapide)$", path, flags=re.MULTILINE)[1]
    words = [command.split()[1] for command in COMMAND_RE.findall(path)]
    assert list(dict.fromkeys(words))[:4] == ["doctor", "saves", "init", "run"]


@pytest.mark.parametrize("command", dict.fromkeys(COMMAND_RE.findall(_text(GUIDE))))
def test_commands_are_accepted(command, monkeypatch):
    pytest.importorskip("winreg", reason="the main command line needs Windows")
    from puppetking import __main__ as cli

    class Parsed(Exception):
        pass

    parse = argparse.ArgumentParser.parse_args

    def parse_only(self, args=None, namespace=None):
        raise Parsed(parse(self, args, namespace).command)

    monkeypatch.setattr(argparse.ArgumentParser, "parse_args", parse_only)
    words = shlex.split(command.replace("\\", "/"))[1:]
    with pytest.raises(Parsed, match=f"^{words[0]}$"):
        cli.main(words)
