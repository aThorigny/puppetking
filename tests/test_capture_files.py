"""Offline tests for the image files of the report (synthetic images only)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from puppetking.capture_files import CaptureFiles


class _Image:
    def __init__(self, width: int = 1280, height: int = 720, error: Exception | None = None):
        self.width = width
        self.height = height
        self.error = error

    def resize(self, size):
        return _Image(*size)

    def save(self, path, *, format, quality):
        Path(path).write_text(f"{format} {quality} {self.width}x{self.height}", encoding="utf-8")
        if self.error is not None:
            raise self.error


def test_names_are_short_clean_and_unique(tmp_path):
    files = CaptureFiles(tmp_path)
    first = files.name_for("tests/sub/test_a.py::TestX::test_y[1/2]")
    assert first == "test_a_TestX_test_y_1_2"
    assert files.name_for("tests/sub/test_a.py::TestX::test_y[1/2]") == first
    assert files.name_for("tests/other/test_a.py::TestX::test_y[1 2]") == f"{first}_2"
    assert files.name_for("tests\\test_a.py::testx::TEST_Y[1_2]") == "test_a_testx_TEST_Y_1_2_3"
    assert files.name_for("::") == "test"
    long = files.name_for("test_a.py::" + "x" * 300)
    assert len(long) <= 60


def test_write_scales_down_wide_images_only(tmp_path):
    files = CaptureFiles(tmp_path)
    small = files.write(_Image(), "small.webp")
    wide = files.write(_Image(3840, 2160), "test", "wide.webp")
    assert small == tmp_path / "report-files" / "captures" / "small.webp"
    assert small.read_text(encoding="utf-8") == "WEBP 80 1280x720"
    assert wide.read_text(encoding="utf-8") == "WEBP 80 1920x1080"
    assert files.written == [small, wide]


def test_write_replaces_a_file_of_an_earlier_run(tmp_path):
    old = tmp_path / "report-files" / "captures" / "a.webp"
    old.parent.mkdir(parents=True)
    old.write_text("old", encoding="utf-8")
    files = CaptureFiles(tmp_path)
    files.write(_Image(), "a.webp")
    files.write(_Image(), "a.webp")
    assert old.read_text(encoding="utf-8").startswith("WEBP")
    assert files.written == [old]


def test_failed_write_leaves_nothing(tmp_path):
    files = CaptureFiles(tmp_path)
    with pytest.raises(RuntimeError):
        files.write(_Image(error=RuntimeError("encoder")), "a.webp")
    assert files.written == []
    assert list((tmp_path / "report-files" / "captures").iterdir()) == []


def test_links_are_not_followed(tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    target = elsewhere / "mine.webp"
    target.write_text("mine", encoding="utf-8")
    output = tmp_path / "out"
    captures = output / "report-files" / "captures"
    captures.mkdir(parents=True)
    try:
        os.symlink(elsewhere, captures / "test", target_is_directory=True)
        os.symlink(target, captures / "a.webp")
    except OSError:
        pytest.skip("symbolic links are not allowed on this machine")
    files = CaptureFiles(output)
    with pytest.raises(OSError, match="is a link"):
        files.write(_Image(), "test", "mine.webp")
    files.write(_Image(), "a.webp")
    assert target.read_text(encoding="utf-8") == "mine"
    assert not (captures / "a.webp").is_symlink()


def test_real_webp_file(tmp_path):
    image_module = pytest.importorskip("PIL.Image")
    image = image_module.new("RGB", (2560, 1440), (122, 20, 36))
    path = CaptureFiles(tmp_path).write(image, "a.webp")
    with image_module.open(path) as saved:
        assert saved.format == "WEBP"
        assert saved.size == (1920, 1080)


def test_delete_only_what_this_run_wrote(tmp_path):
    files = CaptureFiles(tmp_path)
    alone = files.write(_Image(), "a", "1.webp")
    shared = files.write(_Image(), "b", "1.webp")
    mine = shared.with_name("mine.webp")
    mine.write_text("mine", encoding="utf-8")
    already_gone = files.write(_Image(), "b", "2.webp")
    already_gone.unlink()
    files.delete([alone, shared, already_gone, mine])
    assert files.written == []
    assert not alone.parent.exists()
    assert list(mine.parent.iterdir()) == [mine]


def test_delete_does_not_go_through_a_link(tmp_path):
    output = tmp_path / "out"
    files = CaptureFiles(output)
    path = files.write(_Image(), "test", "1.webp")
    elsewhere = tmp_path / "elsewhere"
    path.parent.rename(elsewhere)
    try:
        os.symlink(elsewhere, path.parent, target_is_directory=True)
    except OSError:
        pytest.skip("symbolic links are not allowed on this machine")
    files.delete([path])
    assert (elsewhere / "1.webp").exists()
    assert files.written == [path]
