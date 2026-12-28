"""Offline unit tests for the out-of-process OCR worker."""

from __future__ import annotations

import importlib.util
import io
import json
import struct
import subprocess
import sys
import time
import types
from pathlib import Path

import pytest

from puppetking import ocr_service
from puppetking import screen as screen_mod
from puppetking.game import PilotError
from puppetking.screen import OcrService, Screen

SERVICE_PATH = (
    Path(__file__).resolve().parents[1] / "src" / "puppetking" / "ocr_service.py"
)


def _png_packet(width: int, height: int) -> bytes:
    image_mod = pytest.importorskip("PIL.Image")
    buf = io.BytesIO()
    image_mod.new("RGB", (width, height), (12, 34, 56)).save(buf, format="PNG")
    data = buf.getvalue()
    return struct.pack(">I", len(data)) + data


def _write_script(path: Path, body: str) -> list[str]:
    path.write_text(body, encoding="utf-8")
    return [sys.executable, str(path)]


_FAKE_SERVICE_HEADER = """\
import json
import os
import struct
import sys
import time


def read_exact(stream, n):
    chunks = []
    remaining = n
    while remaining > 0:
        block = stream.read(remaining)
        if not block:
            return b""
        chunks.append(block)
        remaining -= len(block)
    return b"".join(chunks)


def reply(obj):
    sys.stdout.buffer.write(json.dumps(obj, ensure_ascii=False).encode("utf-8") + b"\\n")
    sys.stdout.buffer.flush()
"""


def _size_script(path: Path) -> list[str]:
    return _write_script(
        path,
        _FAKE_SERVICE_HEADER
        + """
while True:
    header = read_exact(sys.stdin.buffer, 4)
    if len(header) < 4:
        break
    (size,) = struct.unpack(">I", header)
    data = read_exact(sys.stdin.buffer, size)
    if len(data) < size:
        break
    width, height = struct.unpack(">II", data[16:24])
    reply({"lines": [f"{width}x{height}"]})
""",
    )


def _spy_popen(monkeypatch) -> list[subprocess.Popen]:
    spawned: list[subprocess.Popen] = []
    orig_popen = screen_mod.subprocess.Popen

    def _wrapped(*args, **kwargs):
        proc = orig_popen(*args, **kwargs)
        spawned.append(proc)
        return proc

    monkeypatch.setattr(screen_mod.subprocess, "Popen", _wrapped)
    return spawned


def test_service_serve_loop():
    assert SERVICE_PATH.is_file(), f"missing file: {SERVICE_PATH}"
    spec = importlib.util.spec_from_file_location("ocr_service_test", SERVICE_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    stdin = io.BytesIO(_png_packet(40, 20) + _png_packet(10, 10))
    stdout = io.BytesIO()
    calls = {"n": 0}

    def _fake_recognize(pil_image):
        calls["n"] += 1
        if calls["n"] == 1:
            return [f"{pil_image.width}x{pil_image.height}"]
        raise RuntimeError("simulated error")

    module.serve(stdin, stdout, _fake_recognize)

    lines = stdout.getvalue().decode("utf-8").splitlines()
    assert len(lines) == 2
    assert json.loads(lines[0]) == {"lines": ["40x20"]}
    reply2 = json.loads(lines[1])
    assert "error" in reply2
    assert "RuntimeError" in reply2["error"]


def test_service_responds_same_pid(tmp_path):
    image_mod = pytest.importorskip("PIL.Image")
    cmd = _size_script(tmp_path / "fake_ocr_size.py")
    service = OcrService(command=cmd)
    try:
        assert service.read(image_mod.new("RGB", (40, 20))) == ["40x20"]
        pid1 = service._proc.pid
        assert service.read(image_mod.new("RGB", (64, 32))) == ["64x32"]
        pid2 = service._proc.pid
        assert pid1 == pid2
        assert service.restarts == 0
    finally:
        service.close()


def test_service_restarts_after_crash(tmp_path):
    image_mod = pytest.importorskip("PIL.Image")
    marker = tmp_path / "already_crashed.txt"
    cmd = _write_script(
        tmp_path / "fake_ocr_crash_once.py",
        _FAKE_SERVICE_HEADER
        + f"""
marker = {str(marker)!r}
while True:
    header = read_exact(sys.stdin.buffer, 4)
    if len(header) < 4:
        break
    (size,) = struct.unpack(">I", header)
    data = read_exact(sys.stdin.buffer, size)
    if len(data) < size:
        break
    if not os.path.exists(marker):
        with open(marker, "w", encoding="utf-8") as f:
            f.write("1")
        os._exit(5)
    width, height = struct.unpack(">II", data[16:24])
    reply({{"lines": [f"{{width}}x{{height}}"]}})
""",
    )
    notes: list[str] = []
    service = OcrService(command=cmd, log=notes.append)
    try:
        assert service.read(image_mod.new("RGB", (50, 25))) == ["50x25"]
        assert service.restarts == 1
        assert any("restarted" in note for note in notes)
    finally:
        service.close()


def test_service_fails_after_second_crash(tmp_path, monkeypatch):
    image_mod = pytest.importorskip("PIL.Image")
    cmd = _write_script(
        tmp_path / "fake_ocr_always_dead.py",
        _FAKE_SERVICE_HEADER
        + """
header = read_exact(sys.stdin.buffer, 4)
if len(header) == 4:
    (size,) = struct.unpack(">I", header)
    read_exact(sys.stdin.buffer, size)
os._exit(5)
""",
    )
    procs = _spy_popen(monkeypatch)
    service = OcrService(command=cmd)
    try:
        with pytest.raises(PilotError, match="OCR unavailable"):
            service.read(image_mod.new("RGB", (30, 15)))
        assert service.restarts == 1
        assert len(procs) == 2
        assert all(p.poll() is not None for p in procs)
    finally:
        service.close()


def test_service_kills_slow_process(tmp_path, monkeypatch):
    image_mod = pytest.importorskip("PIL.Image")
    cmd = _write_script(
        tmp_path / "fake_ocr_slow.py",
        _FAKE_SERVICE_HEADER
        + """
while True:
    header = read_exact(sys.stdin.buffer, 4)
    if len(header) < 4:
        break
    (size,) = struct.unpack(">I", header)
    data = read_exact(sys.stdin.buffer, size)
    if len(data) < size:
        break
    time.sleep(5)
    reply({"lines": ["too late"]})
""",
    )
    procs = _spy_popen(monkeypatch)
    service = OcrService(command=cmd, timeout=0.5)
    try:
        started = time.monotonic()
        with pytest.raises(PilotError):
            service.read(image_mod.new("RGB", (20, 20)))
        elapsed = time.monotonic() - started
        assert elapsed < 4.0
        assert len(procs) >= 1
        assert all(p.poll() is not None for p in procs)
    finally:
        service.close()


def test_service_app_error_does_not_restart(tmp_path):
    image_mod = pytest.importorskip("PIL.Image")
    cmd = _write_script(
        tmp_path / "fake_ocr_error.py",
        _FAKE_SERVICE_HEADER
        + """
while True:
    header = read_exact(sys.stdin.buffer, 4)
    if len(header) < 4:
        break
    (size,) = struct.unpack(">I", header)
    data = read_exact(sys.stdin.buffer, size)
    if len(data) < size:
        break
    reply({"error": "optional dependency missing"})
""",
    )
    service = OcrService(command=cmd)
    try:
        with pytest.raises(PilotError, match="optional dependency missing"):
            service.read(image_mod.new("RGB", (20, 20)))
        assert service.restarts == 0
    finally:
        service.close()


def test_service_close_stops_process_idempotently(tmp_path):
    image_mod = pytest.importorskip("PIL.Image")
    cmd = _size_script(tmp_path / "fake_ocr_close.py")
    service = OcrService(command=cmd)
    assert service.read(image_mod.new("RGB", (24, 12))) == ["24x12"]
    proc = service._proc
    assert proc is not None
    service.close()
    assert proc.poll() is not None
    service.close()


def test_screen_delegates_ocr_to_service(tmp_path):
    image_mod = pytest.importorskip("PIL.Image")
    cmd = _size_script(tmp_path / "fake_ocr_screen.py")
    scr = Screen(hwnd=1, ocr_command=cmd)
    try:
        lines = scr.read(image=image_mod.new("RGB", (40, 20)))
        assert lines == ["80x40"]
    finally:
        scr.close()


# --- OCR language CLI argument (Section 4.8) ---------------------------------


def test_ocr_service_passes_language(monkeypatch):
    seen_commands: list[list[str]] = []

    def _fake_popen(cmd, **kwargs):
        seen_commands.append(list(cmd))
        raise OSError("stop before spawning (test)")

    monkeypatch.setattr(screen_mod.subprocess, "Popen", _fake_popen)

    service = OcrService(language="de")
    assert service._command[-2:] == ["--language", "de"]
    lines, reason = service._send_and_read(b"\x00\x00\x00\x00")
    assert lines is None
    assert reason is not None
    assert seen_commands == [service._command]

    default_service = OcrService()
    assert default_service._command[-2:] == ["--language", "en"]


# --- OCR boxes (issue #114) --------------------------------------------------


def test_service_serve_with_boxes_and_plain_strings():
    spec = importlib.util.spec_from_file_location("ocr_service_boxes_test", SERVICE_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    stdin = io.BytesIO(_png_packet(40, 20) + _png_packet(30, 15))
    stdout = io.BytesIO()
    calls = {"n": 0}

    def _fake_recognize(_pil_image):
        calls["n"] += 1
        if calls["n"] == 1:
            return [("Load Game", (10, 20, 120, 30)), ("Load", (50, 80, 60, 24))]
        return ["plain line"]

    module.serve(stdin, stdout, _fake_recognize)

    lines = stdout.getvalue().decode("utf-8").splitlines()
    assert len(lines) == 2
    assert json.loads(lines[0]) == {
        "lines": ["Load Game", "Load"],
        "boxes": [[10, 20, 120, 30], [50, 80, 60, 24]],
    }
    reply2 = json.loads(lines[1])
    assert reply2 == {"lines": ["plain line"]}
    assert "boxes" not in reply2


def test_service_read_boxes_and_missing_boxes(tmp_path):
    image_mod = pytest.importorskip("PIL.Image")
    cmd_boxes = _write_script(
        tmp_path / "fake_ocr_boxes.py",
        _FAKE_SERVICE_HEADER
        + """
while True:
    header = read_exact(sys.stdin.buffer, 4)
    if len(header) < 4:
        break
    (size,) = struct.unpack(">I", header)
    data = read_exact(sys.stdin.buffer, size)
    if len(data) < size:
        break
    reply({
        "lines": ["Load Game", "Load"],
        "boxes": [[10, 20, 120, 30], [50, 80, 60, 24]],
    })
""",
    )
    service = OcrService(command=cmd_boxes)
    try:
        img = image_mod.new("RGB", (40, 20))
        assert service.read_boxes(img) == [
            ("Load Game", (10, 20, 120, 30)),
            ("Load", (50, 80, 60, 24)),
        ]
        assert service.read(img) == ["Load Game", "Load"]
    finally:
        service.close()

    cmd_no_boxes = _size_script(tmp_path / "fake_ocr_no_boxes.py")
    service_no_boxes = OcrService(command=cmd_no_boxes)
    try:
        with pytest.raises(PilotError, match="no text positions"):
            service_no_boxes.read_boxes(image_mod.new("RGB", (40, 20)))
    finally:
        service_no_boxes.close()


# --- missing Windows OCR language pack (issue #371) --------------------------

ENGLISH_PACK = 'Add-WindowsCapability -Online -Name "Language.OCR~~~en-US~0.0.1.0"'


def _fake_winocr(monkeypatch, installed: set[str]) -> list[str]:
    """Install a ``winocr`` that reads ``installed`` and always names the English pack."""
    read: list[str] = []

    def _supported(tag: str) -> bool:
        return tag in installed

    def _recognize_pil(_image, tag):
        assert _supported(tag), ENGLISH_PACK
        read.append(tag)
        return types.SimpleNamespace(lines=[types.SimpleNamespace(text="Charger", words=[])])

    async def _to_coroutine(value):
        return value

    fake = types.SimpleNamespace(
        Language=str,
        OcrEngine=types.SimpleNamespace(is_language_supported=_supported),
        recognize_pil=_recognize_pil,
        to_coroutine=_to_coroutine,
    )
    monkeypatch.setitem(sys.modules, "winocr", fake)
    return read


def _reply_in(language: str) -> dict[str, object]:
    stdout = io.BytesIO()
    ocr_service.serve(
        io.BytesIO(_png_packet(8, 8)),
        stdout,
        lambda image: ocr_service.recognize(image, language=language),
    )
    return json.loads(stdout.getvalue())


@pytest.fixture
def _own_event_loop(monkeypatch):
    monkeypatch.setattr(ocr_service, "_event_loop", None)
    yield
    if ocr_service._event_loop is not None:
        ocr_service._event_loop.close()


@pytest.mark.parametrize(
    ("language", "locale"),
    [
        ("en", "en-US"),
        ("fr", "fr-FR"),
        ("es", "es-ES"),
    ],
)
def test_a_missing_language_names_its_own_pack(monkeypatch, language, locale):
    _fake_winocr(monkeypatch, installed=set())
    error = str(_reply_in(language)["error"])
    assert f"'{language}'" in error
    assert "administrator" in error
    assert f'Add-WindowsCapability -Online -Name "Language.OCR~~~{locale}~0.0.1.0"' in error
    assert "AssertionError" not in error


@pytest.mark.parametrize(
    ("language", "start"),
    [("de", "de"), ("ru", "ru"), ("ko", "ko"), ("zh-Hans", "zh"), ("pt", "pt")],
)
def test_an_unconfirmed_pack_name_is_looked_up_not_guessed(monkeypatch, language, start):
    _fake_winocr(monkeypatch, installed={"en"})
    error = str(_reply_in(language)["error"])
    assert f"'{language}'" in error
    assert "administrator" in error
    assert (
        "Get-WindowsCapability -Online | "
        f"Where-Object {{ $_.Name -Like 'Language.OCR*~{start}-*' }}" in error
    )
    assert "Language.OCR~~~" not in error


@pytest.mark.usefixtures("_own_event_loop")
def test_an_installed_language_is_read(monkeypatch):
    read = _fake_winocr(monkeypatch, installed={"en", "fr"})
    assert _reply_in("fr") == {"lines": ["Charger"], "boxes": [[0, 0, 0, 0]]}
    assert read == ["fr"]
