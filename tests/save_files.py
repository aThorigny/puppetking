"""Build small invented saves for the tests."""

from __future__ import annotations

from pathlib import Path

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "saves"


def fixture_bytes(name: str) -> bytes:
    return (FIXTURES / name).read_bytes().replace(b"\r\n", b"\n")


def write_save(path: Path, state: bytes | str, *, date: str | None = None) -> Path:
    """Write a plain-text save with the metadata fixture, on ``date`` if given."""
    meta = fixture_bytes("plain_1066_meta.txt")
    if date is not None:
        assert b"meta_date=1066.9.15" in meta
        meta = meta.replace(b"meta_date=1066.9.15", f"meta_date={date}".encode())
    data = state.encode("utf-8") if isinstance(state, str) else state
    path.write_bytes(f"SAV01005d8326f0{len(meta):08x}\n".encode("ascii") + meta + data)
    return path
