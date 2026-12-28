"""Out-of-process Windows OCR worker for Puppet King.

Launched as a standalone script (``python ocr_service.py``) with no imports
from ``puppetking``. Binary stdin / stdout protocol:
- request: 4-byte big-endian length ``N``, followed by ``N`` bytes of PNG data;
- response: a UTF-8 JSON line terminated by ``\\n``, either
  ``{"lines": ["...", ...], "boxes": [[x, y, w, h], ...]}``,
  ``{"lines": ["...", ...]}`` (when ``recognize_fn`` returns plain strings),
  or ``{"error": "..."}``.
"""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import struct
import sys

_MSG_DEPS = 'optional dependency missing: pip install "puppetking[screen]"'
_event_loop: asyncio.AbstractEventLoop | None = None

# Windows OCR language tag -> locale of the Windows capability that reads it
# (``Language.OCR~~~<locale>~0.0.1.0``). Only the names written in the documentation of
# Microsoft are here: for any other language, the message says how to find the name.
_PACK_LOCALES: dict[str, str] = {
    "en": "en-US",
    "fr": "fr-FR",
    "es": "es-ES",
}


class _MissingDependencyError(Exception):
    pass


class _MissingLanguageError(Exception):
    pass


def missing_language_message(language: str) -> str:
    """Say that Windows cannot read ``language``, and how to install its OCR pack.

    ``winocr`` always names the English pack, whatever the language.
    """
    locale = _PACK_LOCALES.get(language)
    if locale is not None:
        action = f'run: Add-WindowsCapability -Online -Name "Language.OCR~~~{locale}~0.0.1.0"'
    else:
        action = (
            "find the name of the pack with: Get-WindowsCapability -Online | "
            f"Where-Object {{ $_.Name -Like 'Language.OCR*~{language.split('-')[0]}-*' }}; "
            'then run: Add-WindowsCapability -Online -Name "<name found>"'
        )
    return (
        f"Windows cannot read text in the language '{language}': its OCR language pack is not "
        f"installed. In PowerShell opened as an administrator, {action}"
    )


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
        except _MissingLanguageError as exc:
            _write_response(stdout, {"error": str(exc)})
        except Exception as exc:  # noqa: BLE001
            _write_response(stdout, {"error": f"{type(exc).__name__}: {exc}"})
        else:
            items = list(lines)
            if items and all(isinstance(item, str) for item in items):
                _write_response(stdout, {"lines": items})
            else:
                texts: list[str] = []
                boxes: list[list[int]] = []
                for text, box in items:
                    texts.append(str(text))
                    boxes.append([int(v) for v in box])
                _write_response(stdout, {"lines": texts, "boxes": boxes})


def recognize(image, language: str = "en") -> list[tuple[str, tuple[int, int, int, int]]]:
    """Run Windows OCR on a single reusable asyncio loop for the worker process.

    Returns one ``(text, (x, y, w, h))`` entry per OCR line, where the box is
    the integer pixel union of the line's word bounding rectangles.
    """
    global _event_loop
    try:
        import winocr
    except ImportError as exc:
        raise _MissingDependencyError(_MSG_DEPS) from exc
    if not winocr.OcrEngine.is_language_supported(winocr.Language(language)):
        raise _MissingLanguageError(missing_language_message(language))
    if _event_loop is None or _event_loop.is_closed():
        _event_loop = asyncio.new_event_loop()
    result = _event_loop.run_until_complete(
        winocr.to_coroutine(winocr.recognize_pil(image, language))
    )
    output: list[tuple[str, tuple[int, int, int, int]]] = []
    for line in result.lines:
        words = getattr(line, "words", None) or []
        if words:
            left = min(w.bounding_rect.x for w in words)
            top = min(w.bounding_rect.y for w in words)
            right = max(w.bounding_rect.x + w.bounding_rect.width for w in words)
            bottom = max(w.bounding_rect.y + w.bounding_rect.height for w in words)
            x = round(left)
            y = round(top)
            box = (x, y, max(0, round(right) - x), max(0, round(bottom) - y))
        else:
            box = (0, 0, 0, 0)
        output.append((line.text, box))
    return output


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Out-of-process Windows OCR worker")
    parser.add_argument("--language", default="en", help="Windows OCR language tag (default: en)")
    args = parser.parse_args(argv)
    try:
        serve(
            sys.stdin.buffer,
            sys.stdout.buffer,
            lambda img: recognize(img, language=args.language),
        )
    finally:
        if _event_loop is not None and not _event_loop.is_closed():
            _event_loop.close()


if __name__ == "__main__":
    main()
