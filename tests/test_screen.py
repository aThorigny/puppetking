"""Offline unit tests for screen capture, cropping, and fuzzy OCR matching."""

from __future__ import annotations

import subprocess
import sys
import types
from pathlib import Path

import pytest

from puppetking import game as game_mod
from puppetking import screen as screen_mod
from puppetking.game import PilotError
from puppetking.screen import CaptureEntry, Screen, crop_client, text_matches


def test_crop_client():
    image_mod = pytest.importorskip("PIL.Image")
    img = image_mod.new("RGB", (1922, 1112), (0, 0, 0))
    img.putpixel((1, 31), (255, 0, 0))
    cropped = crop_client(img, (1920, 1080))
    assert cropped.size == (1920, 1080)
    assert cropped.getpixel((0, 0)) == (255, 0, 0)


def test_text_matches():
    assert text_matches("Frcnch Culturc", "French Culture") is True
    assert text_matches("Rornan Ritc", "Roman Rite") is True
    assert text_matches("King Hcnry I 'the Bold' of West Francia, 24", "Henry") is True
    assert text_matches("1 October 1066 AD", "1 October 1066") is True
    assert text_matches("Catholic Faith", "French Culture") is False
    assert text_matches("15 September 1066", "1 October 1066") is False


def test_wait_for_text(tmp_path):
    image_mod = pytest.importorskip("PIL.Image")
    captures_dir = tmp_path / "captures"
    scr = Screen(hwnd=1234, output_dir=captures_dir)
    img1 = image_mod.new("RGB", (20, 20), (10, 0, 0))
    img2 = image_mod.new("RGB", (20, 20), (0, 10, 0))
    img3 = image_mod.new("RGB", (20, 20), (0, 0, 10))
    frames = iter([img1, img2, img3])
    ocr_replies = iter(
        [
            ["Nothing useful"],
            ["Still nothing"],
            ["Frcnch Culturc", "Traditions"],
        ]
    )
    scr.capture = lambda: next(frames)
    scr.read = lambda zone=None, image=None: next(ocr_replies)

    found = scr.wait_for_text("French Culture", timeout=2.0, poll=0.01)
    assert found is img3

    # Failure case: text never appears.
    fail_img = image_mod.new("RGB", (20, 20), (200, 100, 50))
    scr.capture = lambda: fail_img
    scr.read = lambda zone=None, image=None: ["Catholic Faith"]
    with pytest.raises(PilotError) as exc_info:
        scr.wait_for_text("French Culture", timeout=0.06, poll=0.02)

    msg = str(exc_info.value)
    assert "French Culture" in msg
    assert "Catholic Faith" in msg
    failure_images = list(captures_dir.glob("failure_*.png"))
    assert len(failure_images) == 1
    assert str(failure_images[0]) in msg


def test_import_puppetking_without_pillow():
    src_dir = Path(__file__).resolve().parents[1] / "src"
    code = (
        "import sys; "
        f"sys.path.insert(0, {str(src_dir)!r}); "
        'sys.modules["PIL"] = None; '
        "import puppetking; "
        "assert hasattr(puppetking, 'Game')"
    )
    res = subprocess.run(  # noqa: S603  fixed argument list, no shell
        [sys.executable, "-c", code],
        check=False,
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, res.stderr


def test_capture_window_without_frame_stops_capture(monkeypatch):
    pytest.importorskip("PIL.Image")

    class _FakeControl:
        def __init__(self, raise_on_stop: bool = False):
            self.stops = 0
            self.raise_on_stop = raise_on_stop

        def stop(self) -> None:
            self.stops += 1
            if self.raise_on_stop:
                raise RuntimeError("session already closed")

    controls: list[_FakeControl] = []
    raise_mode = {"value": False}

    class _FakeWindowsCapture:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

        def event(self, fn):
            return fn

        def start_free_threaded(self):
            ctrl = _FakeControl(raise_on_stop=raise_mode["value"])
            controls.append(ctrl)
            return ctrl

    fake_wc = types.ModuleType("windows_capture")
    fake_wc.WindowsCapture = _FakeWindowsCapture
    fake_np = types.ModuleType("numpy")

    monkeypatch.setitem(sys.modules, "windows_capture", fake_wc)
    monkeypatch.setitem(sys.modules, "numpy", fake_np)
    monkeypatch.setattr(screen_mod, "_ensure_dpi", lambda: None)

    scr = Screen(hwnd=1234)
    with pytest.raises(PilotError, match="no frame"):
        scr._capture_window(timeout=0.05)
    assert len(controls) == 1
    assert controls[0].stops == 1

    # Even if stop() raises, PilotError is still raised.
    raise_mode["value"] = True
    with pytest.raises(PilotError, match="no frame"):
        scr._capture_window(timeout=0.05)
    assert len(controls) == 2
    assert controls[1].stops == 1


# --- OCR language detection (Section 4.4) ------------------------------------


def test_ocr_language_from_settings(tmp_path):
    settings = tmp_path / "pdx_settings.txt"
    settings.write_text(
        '"System"={\n\t"language"={\n\t\tversion=0\n\t\tvalue="l_french"\n\t}\n}\n',
        encoding="utf-8",
    )
    assert game_mod.detect_ocr_language(tmp_path) == "fr"

    settings.write_text(
        '"System"={\n\t"language"={\n\t\tversion=0\n\t\tvalue="l_simp_chinese"\n\t}\n}\n',
        encoding="utf-8",
    )
    assert game_mod.detect_ocr_language(tmp_path) == "zh-Hans"


def test_ocr_language_falls_back_to_en(tmp_path):
    # Missing pdx_settings.txt
    assert game_mod.detect_ocr_language(tmp_path) == "en"

    # File present without language key
    settings = tmp_path / "pdx_settings.txt"
    settings.write_text('"System"={\n\t"scroll_speed"={\n\t\tvalue=50\n\t}\n}\n', encoding="utf-8")
    assert game_mod.detect_ocr_language(tmp_path) == "en"

    # Unknown language value
    settings.write_text(
        '"System"={\n\t"language"={\n\t\tversion=0\n\t\tvalue="l_unknown"\n\t}\n}\n',
        encoding="utf-8",
    )
    assert game_mod.detect_ocr_language(tmp_path) == "en"


def test_wait_for_text_records_capture_with_step(tmp_path):
    image_mod = pytest.importorskip("PIL.Image")
    fail_img = image_mod.new("RGB", (20, 20), (200, 100, 50))

    # With a step provider.
    captures_with_step = tmp_path / "with_step"
    scr = Screen(hwnd=1234, output_dir=captures_with_step, step=lambda: "s1")
    scr.capture = lambda: fail_img
    scr.read = lambda zone=None, image=None: ["Catholic Faith"]
    with pytest.raises(PilotError):
        scr.wait_for_text("French Culture", timeout=0.05, poll=0.01)

    assert len(scr.captures) == 1
    entry = scr.captures[0]
    assert isinstance(entry, CaptureEntry)
    assert entry.path.is_file()
    assert entry.path.parent == captures_with_step
    assert entry.step == "s1"
    assert entry.step_path == ("s1",)
    assert isinstance(entry.time, float)

    # Without a step provider.
    captures_no_step = tmp_path / "no_step"
    scr_plain = Screen(hwnd=1234, output_dir=captures_no_step)
    scr_plain.capture = lambda: fail_img
    scr_plain.read = lambda zone=None, image=None: ["Catholic Faith"]
    with pytest.raises(PilotError):
        scr_plain.wait_for_text("French Culture", timeout=0.05, poll=0.01)

    assert len(scr_plain.captures) == 1
    assert scr_plain.captures[0].path.is_file()
    assert scr_plain.captures[0].step is None
    assert scr_plain.captures[0].step_path == ()

    # With a step path provider.
    scr_path = Screen(
        hwnd=1234,
        output_dir=tmp_path / "with_path",
        step=lambda: "b",
        step_path=lambda: ("a", "b"),
    )
    scr_path.capture = lambda: fail_img
    scr_path.read = lambda zone=None, image=None: ["Catholic Faith"]
    with pytest.raises(PilotError):
        scr_path.wait_for_text("French Culture", timeout=0.05, poll=0.01)

    assert scr_path.captures[0].step == "b"
    assert scr_path.captures[0].step_path == ("a", "b")


# --- Text positions and find (issue #114) ------------------------------------


class _FakeBoxService:
    def __init__(self, replies):
        self._replies = list(replies)
        self.seen_sizes: list[tuple[int, int]] = []

    def read_boxes(self, image):
        self.seen_sizes.append(image.size)
        if len(self._replies) > 1:
            return self._replies.pop(0)
        return self._replies[0]


def test_screen_positions_scales_and_offsets_zone():
    image_mod = pytest.importorskip("PIL.Image")
    img = image_mod.new("RGB", (400, 300), (0, 0, 0))
    scr = Screen(hwnd=1234)
    fake_svc = _FakeBoxService(
        [
            [("Load Game", (200, 100, 160, 40))],
            [("Load", (20, 40, 80, 24))],
        ]
    )
    scr._service = fake_svc

    assert scr.positions(image=img) == [("Load Game", (100, 50, 80, 20))]
    assert fake_svc.seen_sizes[0] == (800, 600)

    assert scr.positions(zone=(50, 80, 250, 200), image=img) == [("Load", (60, 100, 40, 12))]
    assert fake_svc.seen_sizes[1] == (400, 240)


def test_screen_find_exact_and_fuzzy():
    image_mod = pytest.importorskip("PIL.Image")
    img = image_mod.new("RGB", (400, 400), (0, 0, 0))
    scr = Screen(hwnd=1234)
    scr._service = _FakeBoxService(
        [[("Load Game", (20, 40, 200, 40)), ("Load", (400, 600, 120, 40))]]
    )

    # Exact match skips "Load Game" and returns the center of "Load": (200 + 30, 300 + 10).
    assert scr.find("Load", image=img) == (230, 310)
    assert scr.find("Missing", image=img) is None

    scr._service = _FakeBoxService([[("Frcnch Culturc", (100, 200, 160, 40))]])
    assert scr.find("French Culture", image=img, exact=True) is None
    assert scr.find("French Culture", image=img, exact=False) == (90, 110)


def test_screen_wait_for_position_found_and_timeout(tmp_path):
    image_mod = pytest.importorskip("PIL.Image")
    captures_dir = tmp_path / "captures"
    scr = Screen(hwnd=1234, output_dir=captures_dir)
    img1 = image_mod.new("RGB", (400, 300), (10, 0, 0))
    img2 = image_mod.new("RGB", (400, 300), (0, 10, 0))
    frames = iter([img1, img2])
    scr.capture = lambda: next(frames)
    scr._service = _FakeBoxService(
        [
            [("Resume", (20, 20, 100, 20))],
            [("Load Game", (200, 100, 160, 40))],
        ]
    )

    assert scr.wait_for_position("Load Game", timeout=2.0, poll=0.01) == (140, 60)

    fail_img = image_mod.new("RGB", (400, 300), (200, 100, 50))
    scr.capture = lambda: fail_img
    scr._service = _FakeBoxService([[("Resume", (20, 20, 100, 20))]])
    with pytest.raises(PilotError) as exc_info:
        scr.wait_for_position("Load Game", timeout=0.06, poll=0.02)

    msg = str(exc_info.value)
    assert "Load Game" in msg
    assert "Resume" in msg
    assert len(scr.captures) == 1
    assert scr.captures[0].path.is_file()
    assert str(scr.captures[0].path) in msg
