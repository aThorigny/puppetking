"""Verify package version consistency between pyproject.toml and puppetking.__version__."""

from __future__ import annotations

import tomllib
from pathlib import Path

import puppetking


def test_version_matches_pyproject() -> None:
    pyproject_path = Path(__file__).resolve().parents[1] / "pyproject.toml"
    pyproject = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
    expected = pyproject["project"]["version"]
    actual = puppetking.__version__
    assert actual == expected, (
        f"puppetking.__version__ ({actual!r}) does not match "
        f"pyproject.toml project.version ({expected!r})"
    )
