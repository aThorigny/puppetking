"""Compress the text saves kept in an output folder, without ever losing one.

An archive is a plain gzip file holding the exact bytes of the save. The original is
deleted only after the archive was written to disk, read back in full, and found
identical. A crash at any point leaves the original, a complete archive, or both.
"""

from __future__ import annotations

import gzip
import hashlib
import os
import tempfile
import zlib
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from typing import BinaryIO

from .output_files import (
    OutputFile,
    append_entry,
    check_file,
    read_record,
    remove_file,
)
from .save import _HEADER_PREFIX_LEN, _HEADER_RE

_CHUNK = 1024 * 1024
_LEVEL = 6
# Uncompressed kinds: text and binary. Kinds 02 and 03 are zip files already.
_COMPRESSIBLE_KINDS = (b"00", b"01")


class ArchiveError(RuntimeError):
    """Raised when a save was left as it is instead of being compressed."""


def is_compressible(path: Path) -> bool:
    """True when the ``SAV`` header says that the save is not compressed yet."""
    try:
        with open(path, "rb") as f:
            match = _HEADER_RE.match(f.read(_HEADER_PREFIX_LEN))
    except OSError:
        return False
    return match is not None and match.group(2) in _COMPRESSIBLE_KINDS


def archive_path(entry: OutputFile) -> str:
    """Name of the archive of ``entry``: the run is part of it, as runs reuse save names."""
    return f"{entry.path.removesuffix('.ck3')}_{entry.run}.ck3.gz"


def _digest(stream: BinaryIO, should_stop: Callable[[], bool]) -> tuple[str, int]:
    digest, size = hashlib.sha256(), 0
    while chunk := stream.read(_CHUNK):
        if should_stop():
            raise ArchiveError("a game session started in this folder")
        digest.update(chunk)
        size += len(chunk)
    return digest.hexdigest(), size


def _digest_archive(path: Path, should_stop: Callable[[], bool]) -> tuple[str, int]:
    try:
        with gzip.open(path, "rb") as f:
            return _digest(f, should_stop)
    except (EOFError, zlib.error, gzip.BadGzipFile) as exc:
        raise ArchiveError(f"the archive cannot be read back: {exc}") from exc


def _write_archive(
    source: Path, entry: OutputFile, out: BinaryIO, should_stop: Callable[[], bool]
) -> tuple[str, int]:
    digest, size = hashlib.sha256(), 0
    with open(source, "rb") as src:
        st = os.fstat(src.fileno())
        if (st.st_size, st.st_mtime_ns) != (entry.size, entry.mtime_ns):
            raise ArchiveError("changed since Puppet King wrote it")
        with gzip.GzipFile(
            filename=entry.name,
            mode="wb",
            compresslevel=_LEVEL,
            fileobj=out,
            mtime=entry.mtime_ns // 1_000_000_000,
        ) as gz:
            while chunk := src.read(_CHUNK):
                if should_stop():
                    raise ArchiveError("a game session started in this folder")
                digest.update(chunk)
                size += len(chunk)
                gz.write(chunk)
    out.flush()
    os.fsync(out.fileno())
    return digest.hexdigest(), size


def _finish_earlier(
    root: Path, entry: OutputFile, target: str, should_stop: Callable[[], bool]
) -> OutputFile:
    """Return the archive left by a cleanup that stopped before deleting the original."""
    known = [e for e in read_record(root) if e.path == target and e.kind == "archive"]
    if not known or check_file(root, known[-1]) is not None:
        raise ArchiveError(f"{target} already exists")
    archive = known[-1]
    with open(root / entry.path, "rb") as f:
        original = _digest(f, should_stop)
    if original != _digest_archive(root / target, should_stop):
        raise ArchiveError(f"{target} already exists with another content")
    return archive


def _create(
    root: Path, entry: OutputFile, target: str, should_stop: Callable[[], bool]
) -> OutputFile:
    fd, tmp_name = tempfile.mkstemp(prefix=f"{target}.", suffix=".part", dir=root)
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as out:
            # Recorded first, so that the next cleanup recognises it after a crash.
            append_entry(root, _derived(entry, tmp, tmp.name, "partial"))
            written = _write_archive(root / entry.path, entry, out, should_stop)
        if _digest_archive(tmp, should_stop) != written:
            raise ArchiveError("the archive read back differs from the save")
        if tmp.stat().st_size >= entry.size:
            raise ArchiveError("the archive is not smaller than the save")
        os.utime(tmp, ns=(entry.mtime_ns, entry.mtime_ns))
        archive = _derived(entry, tmp, target, "archive", original=written)
        append_entry(root, archive)  # a record without its file is harmless
        if os.path.lexists(root / target):
            raise ArchiveError(f"{target} already exists")
        os.rename(tmp, root / target)
        return archive
    finally:
        with suppress(OSError):
            tmp.unlink(missing_ok=True)


def _derived(
    entry: OutputFile,
    file: Path,
    path: str,
    kind: str,
    original: tuple[str, int] | None = None,
) -> OutputFile:
    """Entry for a file made from ``entry``: it keeps the run and date of the save."""
    st = os.lstat(file)
    return OutputFile(
        path=path,
        kind=kind,
        size=st.st_size,
        mtime_ns=st.st_mtime_ns,
        run=entry.run,
        at=entry.at,
        pid=entry.pid,
        pid_started=entry.pid_started,
        host=entry.host,
        original_sha256=original[0] if original else None,
        original_size=original[1] if original else None,
        file_id=st.st_ino or None,
    )


def compress_save(
    root: Path, entry: OutputFile, should_stop: Callable[[], bool] = lambda: False
) -> OutputFile:
    """Replace a recorded save with a verified gzip archive and return its entry.

    ``should_stop`` is polled for every megabyte. Raises :class:`ArchiveError` or
    ``OSError`` when the save was left as it is.
    """
    problem = check_file(root, entry)
    if problem is not None:
        raise ArchiveError(problem)
    target = archive_path(entry)
    if os.path.lexists(root / target):
        archive = _finish_earlier(root, entry, target, should_stop)
    else:
        archive = _create(root, entry, target, should_stop)
    if should_stop():
        raise ArchiveError("a game session started in this folder")
    problem = remove_file(root, entry)
    if problem is not None and problem != "missing":
        # Keep the original only: two copies would take more space than before.
        remove_file(root, archive)
        raise ArchiveError(problem)
    return archive


def unpack_save(archive: str | Path, output: str | Path | None = None) -> Path:
    """Write back the save held in a ``.ck3.gz`` archive and return its path.

    By default it goes next to the archive, without ``.gz``. An existing file is never
    replaced and the archive is kept. The new file is not recorded: it is the user's,
    and no cleanup touches it.
    """
    source = Path(archive)
    if not source.name.casefold().endswith(".ck3.gz"):
        raise ValueError(f"not a .ck3.gz archive: {source.name}")
    target = Path(output) if output is not None else source.with_suffix("")
    with gzip.open(source, "rb") as src:
        out = open(target, "xb")
        try:
            with out:
                while chunk := src.read(_CHUNK):
                    out.write(chunk)
        except BaseException as exc:
            target.unlink(missing_ok=True)
            if isinstance(exc, (EOFError, zlib.error, gzip.BadGzipFile)):
                raise ArchiveError(f"damaged archive: {source.name}") from exc
            raise
    return target


__all__ = ["ArchiveError", "archive_path", "compress_save", "is_compressible", "unpack_save"]
