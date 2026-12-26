"""Background window capture and Windows OCR for Crusader Kings III (experimental).

Measured facts (CK3 1.21.1.1, Windows 11):
- Windows Graphics Capture on a 1920x1080 windowed frame returns 1922x1112
  (1 px border on each side, 31 px title bar): the client area starts at (1, 31).
- Windows OCR is isolated in a dedicated Python subprocess (``ocr_service.py``)
  using a single asyncio event loop, and restarted once if ``winocr`` crashes
  natively.
- ``windows-capture`` crashed natively too, which stopped Puppet King before it could
  close the game and restore the player files: it runs in ``capture_service.py``.

Optional dependencies (``pillow``, ``numpy``, ``windows-capture``, ``winocr``)
are imported lazily on first use.
"""

from __future__ import annotations

import ctypes
import difflib
import io
import json
import queue
import struct
import subprocess
import sys
import threading
import time
import unicodedata
from collections.abc import Callable
from ctypes import wintypes
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

if TYPE_CHECKING:
    from PIL import Image

from .game import PilotError

user32 = ctypes.WinDLL("user32", use_last_error=True)

_DPI_INITIALIZED = False
_MSG_DEPS = 'optional dependency missing: pip install "puppetking[screen]"'


def _ensure_dpi() -> None:
    global _DPI_INITIALIZED
    if _DPI_INITIALIZED:
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except (OSError, AttributeError):
        pass
    _DPI_INITIALIZED = True


def _client_size(hwnd: int) -> tuple[int, int]:
    _ensure_dpi()
    rect = wintypes.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(rect))
    return rect.right, rect.bottom


def _normalize(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    no_accents = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    cleaned = "".join(ch if ch.isalnum() else " " for ch in no_accents.lower())
    return " ".join(cleaned.split())


def crop_client(image: Image.Image, client_size: tuple[int, int]) -> Image.Image:
    """Strip window borders and title bar to keep only the client area."""
    client_w, client_h = client_size
    border = (image.width - client_w) // 2
    title_bar = image.height - client_h - border
    if border < 0 or title_bar < 0:
        return image
    return image.crop((border, title_bar, border + client_w, title_bar + client_h))


def text_matches(observed: str, expected: str, threshold: float = 0.8) -> bool:
    """Fuzzy-compare OCR text against an expected string."""
    target = _normalize(expected)
    haystack = _normalize(observed)
    if not target or not haystack:
        return False
    if target in haystack:
        return True
    if len(haystack) < len(target):
        return difflib.SequenceMatcher(None, haystack, target).ratio() >= threshold
    width = len(target)
    best = 0.0
    for i in range(len(haystack) - width + 1):
        ratio = difflib.SequenceMatcher(None, haystack[i : i + width], target).ratio()
        if ratio >= threshold:
            return True
        best = max(best, ratio)
    return best >= threshold


def _lines_contain(lines: list[str], expected: str, threshold: float) -> bool:
    if any(text_matches(line, expected, threshold) for line in lines):
        return True
    return bool(lines and text_matches(" ".join(lines), expected, threshold))


def _find_in_positions(
    items: list[tuple[str, tuple[int, int, int, int]]],
    expected: str,
    *,
    exact: bool = True,
    threshold: float = 0.8,
) -> tuple[int, int] | None:
    target = _normalize(expected)
    for line, (x, y, w, h) in items:
        if exact:
            matched = bool(target) and _normalize(line) == target
        else:
            matched = text_matches(line, expected, threshold)
        if matched:
            return (x + w // 2, y + h // 2)
    return None


class _Worker:
    """Own one worker subprocess: start it, exchange binary messages with it, stop it."""

    def __init__(self, command: list[str], timeout: float, log=None):
        self._command = list(command)
        self.timeout = timeout
        self._log = log
        self.restarts: int = 0
        self._proc: subprocess.Popen | None = None
        self._queue: queue.Queue[bytes | None] | None = None

    @staticmethod
    def _read_reply(stream) -> bytes:
        """Read one whole reply from the worker; empty at the end of the stream."""
        return stream.readline()

    def _start(self) -> None:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.Popen(  # noqa: S603  argument list built by Puppet King, no shell
            self._command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags,
        )
        responses: queue.Queue[bytes | None] = queue.Queue()

        def _read_stdout(stream, q: queue.Queue[bytes | None]) -> None:
            try:
                while True:
                    reply = self._read_reply(stream)
                    if not reply:
                        break
                    q.put(reply)
            except (OSError, ValueError):  # ValueError: stream closed by _kill
                pass
            finally:
                q.put(None)

        thread = threading.Thread(target=_read_stdout, args=(proc.stdout, responses), daemon=True)
        thread.start()
        self._proc = proc
        self._queue = responses

    def _kill(self) -> None:
        proc = self._proc
        self._proc = None
        self._queue = None
        if proc is None:
            return
        if proc.stdin is not None:
            try:
                proc.stdin.close()
            except OSError:
                pass
        if proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass
            try:
                proc.wait(timeout=3.0)
            except (OSError, subprocess.TimeoutExpired):
                pass
        if proc.stdout is not None:
            try:
                proc.stdout.close()
            except OSError:
                pass

    def _exchange(self, packet: bytes) -> tuple[bytes | None, str | None]:
        """Send ``packet`` and return ``(reply, None)``, or ``(None, reason)`` on failure."""
        if self._proc is None:
            try:
                self._start()
            except OSError as exc:
                return None, f"failed to start: {exc}"
        proc = self._proc
        responses = self._queue
        if proc is None or proc.stdin is None or responses is None:
            return None, "service not initialized"
        try:
            proc.stdin.write(packet)
            proc.stdin.flush()
            reply = responses.get(timeout=self.timeout)
        except queue.Empty:
            return None, f"timeout ({self.timeout:g} s)"
        except (OSError, ValueError) as exc:
            return None, f"write failed: {exc}{self._exit_code(proc)}"
        except BaseException:  # interrupted: a late reply must not answer the next request
            self._kill()
            raise
        if reply is None:
            return None, f"end of stream{self._exit_code(proc)}"
        return reply, None

    @staticmethod
    def _exit_code(proc: subprocess.Popen) -> str:
        """Describe how a dead worker ended; a native crash gives ``0xc0000005``."""
        try:
            code = proc.wait(timeout=1.0)
        except (OSError, subprocess.TimeoutExpired):
            return ""
        return f", exit code {code if -256 < code < 256 else hex(code & 0xFFFFFFFF)}"

    def close(self) -> None:
        """Close stdin, wait up to 3 s, then terminate the worker if needed."""
        proc = self._proc
        self._proc = None
        self._queue = None
        if proc is None:
            return
        if proc.stdin is not None:
            try:
                proc.stdin.close()
            except OSError:
                pass
        if proc.poll() is None:
            try:
                proc.wait(timeout=3.0)
            except subprocess.TimeoutExpired:
                try:
                    proc.kill()
                    proc.wait(timeout=3.0)
                except (OSError, subprocess.TimeoutExpired):
                    pass
        if proc.stdout is not None:
            try:
                proc.stdout.close()
            except OSError:
                pass


class OcrService(_Worker):
    """Manage a dedicated out-of-process OCR worker, restarting it once if it dies."""

    def __init__(
        self,
        command: list[str] | None = None,
        timeout: float = 20.0,
        log=None,
        language: str = "en",
    ):
        self.language = language
        super().__init__(
            command
            if command is not None
            else [
                sys.executable,
                str(Path(__file__).with_name("ocr_service.py")),
                "--language",
                language,
            ],
            timeout,
            log,
        )

    def _send_and_read(
        self, packet: bytes
    ) -> tuple[tuple[list[str], list[tuple[int, int, int, int]] | None] | None, str | None]:
        line, reason = self._exchange(packet)
        if line is None:
            return None, reason
        try:
            reply = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None, "unreadable response"
        if not isinstance(reply, dict):
            return None, "unreadable response"
        if "error" in reply:
            raise PilotError(str(reply["error"]))
        lines = reply.get("lines")
        if not isinstance(lines, list):
            return None, "unreadable response"
        parsed_lines = [str(x) for x in lines]
        raw_boxes = reply.get("boxes")
        parsed_boxes: list[tuple[int, int, int, int]] | None = None
        if isinstance(raw_boxes, list):
            boxes: list[tuple[int, int, int, int]] = []
            valid = True
            for item in raw_boxes:
                if (
                    isinstance(item, list)
                    and len(item) == 4
                    and all(
                        isinstance(v, (int, float)) and not isinstance(v, bool) for v in item
                    )
                ):
                    boxes.append((int(item[0]), int(item[1]), int(item[2]), int(item[3])))
                else:
                    valid = False
                    break
            if valid:
                parsed_boxes = boxes
        return (parsed_lines, parsed_boxes), None

    def _request(
        self, image
    ) -> tuple[list[str], list[tuple[int, int, int, int]] | None]:
        buf = io.BytesIO()
        image.save(buf, format="PNG")
        payload = buf.getvalue()
        packet = struct.pack(">I", len(payload)) + payload

        for attempt in (0, 1):
            result, reason = self._send_and_read(packet)
            if reason is None and result is not None:
                return result
            self._kill()
            if attempt == 0:
                self.restarts += 1
                if self._log is not None:
                    self._log(f"OCR service restarted ({reason})")
            else:
                raise PilotError(f"OCR unavailable: {reason}")
        raise PilotError("OCR unavailable")  # pragma: no cover

    def read(self, image) -> list[str]:
        """Send a PIL ``image`` to the OCR worker and return recognized lines."""
        lines, _ = self._request(image)
        return lines

    def read_boxes(self, image) -> list[tuple[str, tuple[int, int, int, int]]]:
        """Send a PIL ``image`` to the OCR worker and return ``(text, (x, y, w, h))`` entries."""
        lines, boxes = self._request(image)
        if boxes is None or len(boxes) != len(lines):
            raise PilotError("OCR service returned no text positions")
        return list(zip(lines, boxes, strict=True))


class CaptureService(_Worker):
    """Manage the out-of-process capture worker, restarting it when it dies or freezes."""

    ATTEMPTS = 3
    _HEADER = struct.Struct(">IIQ")  # see capture_service.py
    _MAX_PAYLOAD = 1 << 30

    def __init__(self, command: list[str] | None = None, timeout: float = 20.0, log=None):
        super().__init__(
            command
            if command is not None
            # -P: the modules of this package must not hide those of the standard library.
            else [sys.executable, "-P", str(Path(__file__).with_name("capture_service.py"))],
            timeout,
            log,
        )
        self._lock = threading.Lock()

    @classmethod
    def _read_reply(cls, stream) -> bytes:
        header = stream.read(cls._HEADER.size)
        if len(header) < cls._HEADER.size:
            return b""
        size = cls._HEADER.unpack(header)[2]
        if size > cls._MAX_PAYLOAD:
            return b""
        payload = stream.read(size)
        return header + payload if len(payload) == size else b""

    def grab(self, hwnd: int, frame_timeout: float = 5.0) -> tuple[int, int, bytes]:
        """Return ``(width, height, RGB pixels)`` for one frame of the window ``hwnd``.

        A worker that dies or gives no reply within ``timeout`` is replaced, up to
        ``ATTEMPTS`` tries. An error that the worker reports itself is not tried again.
        """
        if not hwnd:
            raise PilotError("no game window to capture")
        request = struct.pack(">Qd", hwnd, frame_timeout)
        reason: str | None = None
        with self._lock:
            for attempt in range(1, self.ATTEMPTS + 1):
                reply, reason = self._exchange(request)
                if reply is not None:
                    width, height, size = self._HEADER.unpack_from(reply)
                    payload = reply[self._HEADER.size :]
                    if width == 0 and height == 0:
                        raise PilotError(payload.decode("utf-8", "replace"))
                    if size == width * height * 3:
                        return width, height, payload
                    reason = "unreadable response"
                self._kill()
                if attempt < self.ATTEMPTS:
                    self.restarts += 1
                    if self._log is not None:
                        self._log(f"capture service restarted ({reason})")
        raise PilotError(f"window capture unavailable after {self.ATTEMPTS} attempts: {reason}")


class CaptureEntry(NamedTuple):
    """A screenshot saved to disk, with its timestamp, optional step, and full step path."""

    time: float
    path: Path
    step: str | None
    step_path: tuple[str, ...] = ()


class Screen:
    """Windows Graphics Capture and OCR over the game's client area."""

    def __init__(
        self,
        hwnd: int,
        output_dir: Path | None = None,
        ocr_command: list[str] | None = None,
        log=None,
        language: str = "en",
        *,
        step: Callable[[], str | None] | None = None,
        step_path: Callable[[], tuple[str, ...]] | None = None,
        capture_command: list[str] | None = None,
    ):
        self.hwnd = hwnd
        self.output_dir = Path(output_dir) if output_dir is not None else None
        self._service = OcrService(ocr_command, log=log, language=language)
        self._grabber = CaptureService(capture_command, log=log)
        self._step = step
        self._step_path = step_path
        self.captures: list[CaptureEntry] = []

    def _capture_window(self, timeout: float = 5.0) -> Image.Image:
        """Capture one raw frame via Windows Graphics Capture (no cursor or border)."""
        try:
            from PIL import Image
        except ImportError as exc:
            raise PilotError(_MSG_DEPS) from exc
        _ensure_dpi()
        width, height, pixels = self._grabber.grab(self.hwnd, timeout)
        return Image.frombytes("RGB", (width, height), pixels)

    def capture(self) -> Image.Image:
        """Capture the game window client area as an RGB PIL image."""
        raw = self._capture_window()
        return crop_client(raw, _client_size(self.hwnd)).convert("RGB")

    def _ocr(self, image: Image.Image) -> list[str]:
        return self._service.read(image)

    def _ocr_boxes(self, image: Image.Image) -> list[tuple[str, tuple[int, int, int, int]]]:
        """Run OCR on ``image`` as it is, with positions in ``image``."""
        return self._service.read_boxes(image)

    def read(
        self,
        zone: tuple[int, int, int, int] | None = None,
        image: Image.Image | None = None,
    ) -> list[str]:
        """Run OCR on a client-coordinate ``zone`` (upscaled 2x)."""
        try:
            from PIL import Image
        except ImportError as exc:
            raise PilotError(_MSG_DEPS) from exc
        img = self.capture() if image is None else image
        if zone is not None:
            img = img.crop(zone)
        img = img.resize((img.width * 2, img.height * 2), Image.LANCZOS)
        return self._ocr(img)

    def positions(
        self,
        zone: tuple[int, int, int, int] | None = None,
        image: Image.Image | None = None,
    ) -> list[tuple[str, tuple[int, int, int, int]]]:
        """Run OCR on a client-coordinate ``zone`` (upscaled 2x) and return client-space boxes."""
        try:
            from PIL import Image
        except ImportError as exc:
            raise PilotError(_MSG_DEPS) from exc
        img = self.capture() if image is None else image
        ox, oy = (zone[0], zone[1]) if zone is not None else (0, 0)
        if zone is not None:
            img = img.crop(zone)
        img = img.resize((img.width * 2, img.height * 2), Image.LANCZOS)
        raw = self._service.read_boxes(img)
        return [
            (text, (round(x / 2) + ox, round(y / 2) + oy, round(w / 2), round(h / 2)))
            for text, (x, y, w, h) in raw
        ]

    def find(
        self,
        expected: str,
        zone: tuple[int, int, int, int] | None = None,
        image: Image.Image | None = None,
        *,
        exact: bool = True,
        threshold: float = 0.8,
    ) -> tuple[int, int] | None:
        """Return client-coordinate center ``(x, y)`` of the first line matching ``expected``."""
        items = self.positions(zone=zone, image=image)
        return _find_in_positions(items, expected, exact=exact, threshold=threshold)

    def contains(
        self,
        expected: str,
        zone: tuple[int, int, int, int] | None = None,
        image: Image.Image | None = None,
        threshold: float = 0.8,
    ) -> bool:
        """Return True if any OCR line (or the joined lines) matches ``expected``."""
        lines = self.read(zone=zone, image=image)
        return _lines_contain(lines, expected, threshold)

    def _save_failure(self, image: Image.Image | None) -> Path | None:
        if self.output_dir is None or image is None:
            return None
        self.output_dir.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:19]
        failure_path = self.output_dir / f"failure_{timestamp}.png"
        image.save(failure_path)
        current_step = self._step() if self._step is not None else None
        step_path = (
            tuple(self._step_path())
            if self._step_path is not None
            else ((current_step,) if current_step else ())
        )
        self.captures.append(CaptureEntry(time.time(), failure_path, current_step, step_path))
        return failure_path

    def wait_for_text(
        self,
        expected: str,
        zone: tuple[int, int, int, int] | None = None,
        timeout: float = 10.0,
        poll: float = 0.4,
        threshold: float = 0.8,
    ) -> Image.Image:
        """Poll screen captures until ``expected`` is read, or raise :class:`PilotError`."""
        deadline = time.monotonic() + timeout
        last_img: Image.Image | None = None
        last_lines: list[str] = []
        while True:
            last_img = self.capture()
            last_lines = self.read(zone=zone, image=last_img)
            if _lines_contain(last_lines, expected, threshold):
                return last_img
            if time.monotonic() >= deadline:
                break
            time.sleep(poll)

        failure_path = self._save_failure(last_img)
        image_detail = f"; screenshot: {failure_path}" if failure_path is not None else ""
        raise PilotError(
            f"expected text not found after {timeout:g} s: {expected!r}; "
            f"read lines: {last_lines!r}{image_detail}"
        )

    def wait_for_position(
        self,
        expected: str,
        zone: tuple[int, int, int, int] | None = None,
        timeout: float = 10.0,
        poll: float = 0.4,
        *,
        exact: bool = True,
        threshold: float = 0.8,
    ) -> tuple[int, int]:
        """Poll screen captures until ``expected`` is found, returning its client center."""
        deadline = time.monotonic() + timeout
        last_img: Image.Image | None = None
        last_lines: list[str] = []
        while True:
            last_img = self.capture()
            items = self.positions(zone=zone, image=last_img)
            last_lines = [line for line, _ in items]
            pos = _find_in_positions(items, expected, exact=exact, threshold=threshold)
            if pos is not None:
                return pos
            if time.monotonic() >= deadline:
                break
            time.sleep(poll)

        failure_path = self._save_failure(last_img)
        image_detail = f"; screenshot: {failure_path}" if failure_path is not None else ""
        raise PilotError(
            f"text not found on screen after {timeout:g} s: {expected!r}; "
            f"read lines: {last_lines!r}{image_detail}"
        )

    def close(self) -> None:
        """Stop the out-of-process capture and OCR workers."""
        try:
            self._grabber.close()
        finally:
            self._service.close()
