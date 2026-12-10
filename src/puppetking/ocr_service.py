"""Out-of-process Windows OCR worker for Puppet King.

Launched as a standalone script (``python ocr_service.py``) with no imports
from ``puppetking``. Binary stdin / stdout protocol:
- request: 4-byte big-endian length ``N``, followed by ``N`` bytes of PNG data;
- response: a UTF-8 JSON line terminated by ``\\n``, either
  ``{"lines": ["...", ...]}`` or ``{"error": "..."}``.
"""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import struct
import sys

# TODO(#36): switch to pip install "puppetking[screen]" once the package is on PyPI.
_MSG_DEPS = 'optional dependency missing: pip install -e ".[screen]" (from the cloned repository)'
_event_loop: asyncio.AbstractEventLoop | None = None


class _MissingDependencyError(Exception):
    pass


def _read_exact(stream, size: int) -> bytes:
    chunks: list[bytes] = []
    remaining = size
    while remaining > 0:
        block = stream.read(remaining)
        if not block:
            return b""
        chunks.append(block)
        remaining -= len(block)
    return b"".join(chunks)


def _write_response(stdout, payload: dict[str, object]) -> None:
    line = json.dumps(payload, ensure_ascii=False).encode("utf-8") + b"\n"
    stdout.write(line)
    stdout.flush()


def serve(stdin, stdout, recognize_fn) -> None:
    """Read length-prefixed PNG images from ``stdin`` and write JSON lines to ``stdout``."""
    while True:
        header = _read_exact(stdin, 4)
        if len(header) < 4:
            return
        (size,) = struct.unpack(">I", header)
        data = _read_exact(stdin, size)
        if len(data) < size:
            return
        try:
            from PIL import Image
        except ImportError:
            _write_response(stdout, {"error": _MSG_DEPS})
            continue
        try:
            with Image.open(io.BytesIO(data)) as img:
                pil_image = img.convert("RGB")
            lines = recognize_fn(pil_image)
        except _MissingDependencyError:
            _write_response(stdout, {"error": _MSG_DEPS})
        except Exception as exc:  # noqa: BLE001
            _write_response(stdout, {"error": f"{type(exc).__name__}: {exc}"})
        else:
            _write_response(stdout, {"lines": list(lines)})


def recognize(image, language: str = "en") -> list[str]:
    """Run Windows OCR on a single reusable asyncio loop for the worker process."""
    global _event_loop
    try:
        import winocr
    except ImportError as exc:
        raise _MissingDependencyError(_MSG_DEPS) from exc
    if _event_loop is None or _event_loop.is_closed():
        _event_loop = asyncio.new_event_loop()
    result = _event_loop.run_until_complete(
        winocr.to_coroutine(winocr.recognize_pil(image, language))
    )
    return [line.text for line in result.lines]


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Out-of-process Windows OCR worker")
    parser.add_argument("--language", default="en", help="Windows OCR language tag (default: en)")
    args = parser.parse_args(argv)
    try:
        serve(sys.stdin.buffer, sys.stdout.buffer, lambda img: recognize(img, language=args.language))
    finally:
        if _event_loop is not None and not _event_loop.is_closed():
            _event_loop.close()


if __name__ == "__main__":
    main()
