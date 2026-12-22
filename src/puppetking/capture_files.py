"""Image files of the report: names, safe writing and deletion.

Images go to ``report-files/captures/`` in the output folder. Only files written by
this run are ever deleted, one by one, and a link found on the way (symbolic link or
junction) is refused rather than followed. Pure Python: no pytest, Pillow or Windows
import (images are received ready to save).
"""

from __future__ import annotations

import os
import re
import stat
from collections.abc import Iterable
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PIL import Image

FOLDER = ("report-files", "captures")
MAX_WIDTH = 1920
WEBP_QUALITY = 80
_MAX_NAME = 60


def _is_link(path: Path) -> bool:
    """True for a symbolic link or a Windows junction (not for a OneDrive folder)."""
    try:
        info = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(info.st_mode):
        return True
    junction = getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", None)
    return junction is not None and getattr(info, "st_reparse_tag", 0) == junction


def _clean_name(nodeid: str) -> str:
    """Short file name for a test: its file name without folder, then its own name."""
    file, _, rest = nodeid.partition("::")
    stem = re.split(r"[\\/]", file)[-1].removesuffix(".py")
    cleaned = re.sub(r"[^A-Za-z0-9-]+", "_", f"{stem}_{rest}").strip("_")
    return cleaned[:_MAX_NAME].rstrip("_") or "test"


class CaptureFiles:
    """Image files written by one run under ``output_dir``."""

    def __init__(self, output_dir: Path) -> None:
        self.output_dir = Path(output_dir)
        self.written: list[Path] = []
        self._names: dict[str, str] = {}
        self._used: set[str] = set()

    def name_for(self, nodeid: str) -> str:
        """Name of a test, unique in this run even when two node ids look alike."""
        name = self._names.get(nodeid)
        if name is None:
            base = name = _clean_name(nodeid)
            index = 2
            while name.casefold() in self._used:  # Windows ignores case
                name = f"{base}_{index}"
                index += 1
            self._used.add(name.casefold())
            self._names[nodeid] = name
        return name

    def write(self, image: Image.Image, *parts: str) -> Path:
        """Save ``image`` as WebP at ``parts`` under the captures folder.

        A file left there by an earlier run is replaced, as ``report.md`` is.
        Raises ``OSError`` when the file cannot be written or a folder is a link.
        """
        folder = self.output_dir
        for part in (*FOLDER, *parts[:-1]):
            folder = folder / part
            if _is_link(folder):
                raise OSError(f"{part} is a link: captures are not written through links")
        folder.mkdir(parents=True, exist_ok=True)
        if image.width > MAX_WIDTH:
            height = max(1, round(image.height * MAX_WIDTH / image.width))
            image = image.resize((MAX_WIDTH, height))
        target = folder / parts[-1]
        partial = target.with_name(target.name + ".part")
        try:
            partial.unlink(missing_ok=True)  # never write through a link
            image.save(partial, format="WEBP", quality=WEBP_QUALITY)
            os.replace(partial, target)
        except BaseException:
            partial.unlink(missing_ok=True)
            raise
        if target not in self.written:
            self.written.append(target)
        return target

    def delete(self, paths: Iterable[Path]) -> None:
        """Delete files written by this run, then their folder if nothing is left in it.

        Other files are never touched, and nothing is deleted through a link. A file that
        cannot be deleted stays in :attr:`written`.
        """
        folders: list[Path] = []
        for path in paths:
            if path not in self.written or self._through_link(path):
                continue
            with suppress(OSError):
                path.unlink(missing_ok=True)
                self.written.remove(path)
                if path.parent not in folders:
                    folders.append(path.parent)
        for folder in folders:
            with suppress(OSError):  # not empty: it holds files of the user
                folder.rmdir()

    def _through_link(self, path: Path) -> bool:
        folder = path.parent
        while folder != self.output_dir and folder != folder.parent:
            if _is_link(folder):
                return True
            folder = folder.parent
        return False
