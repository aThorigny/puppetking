"""Offline checks for shipped example files."""

from __future__ import annotations

from pathlib import Path

UTF8_BOM = b"\xef\xbb\xbf"
RUN_EXAMPLES_DIR = Path(__file__).resolve().parent.parent / "examples" / "run"


def test_run_examples_start_with_utf8_bom() -> None:
    files = sorted(RUN_EXAMPLES_DIR.glob("*.txt"))
    assert files, f"No .txt files found in {RUN_EXAMPLES_DIR}"
    for path in files:
        header = path.read_bytes()[:3]
        assert header == UTF8_BOM, (
            f"{path.name} must start with UTF-8 BOM ({UTF8_BOM!r}), got {header!r}"
        )
