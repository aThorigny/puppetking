"""Open Crusader Kings III save files and read their metadata or raw values.

This module uses only the Python standard library and :mod:`puppetking.paradox_text`,
so it can be imported on any platform without loading Windows-only modules.

Example::

    from puppetking import Save

    with Save.open("pk_test.ck3") as save:
        save.meta.date                          # "1066.9.15"
        save.meta.version                       # "1.21.1.1"
        save.raw("living", "36884", "gold")     # value at path
"""

from __future__ import annotations

import difflib
import os
import re
import zipfile
import zlib
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO

from . import save_index
from .paradox_text import Block, parse, parse_value
from .save_diff import SaveDiff, _diff_saves
from .save_errors import SaveFormatError, SavePathError
from .save_views import Character, _read_character
from .soft_check import SoftCheck

__all__ = [
    "Save",
    "SaveMeta",
]

_HEADER_PREFIX_LEN = 23
_HEADER_RE = re.compile(
    rb"^SAV([0-9a-fA-F]{2})([0-9a-fA-F]{2})([0-9a-fA-F]{8})([0-9a-fA-F]{8})$"
)
_ZIP_MAGIC = b"PK\x03\x04"
_UTF8_BOM = b"\xef\xbb\xbf"
_STREAM_CHUNK_SIZE = 65536
# Real zip saves unpack to about 10 times their size (see docs/measured-facts.md). Far above
# that, the file is not a save, and reading it could take all the memory. Small ones are
# always read.
_MAX_ZIP_RATIO = 100
_ALWAYS_READ_SIZE = 16_000_000
_META_START_RE = re.compile(
    rb"^(?:\xef\xbb\xbf)?"
    rb"(?:\s|#[^\r\n]*\r?\n)*"
    rb"meta_data(?:\s|#[^\r\n]*\r?\n)*="
    rb"(?:\s|#[^\r\n]*\r?\n)*\{"
)
_UNSUPPORTED_NOTE = (
    "Ironman and binary saves cannot be read; only plain-text CK3 saves are supported"
)
# Save header kinds storing Paradox binary format: 01 and 03 measured [T] CK3 1.21.1.1,
# 05 from ck3save (see docs/measured-facts.md).
_BINARY_KINDS = frozenset({"01", "03", "05"})
_WHICH_SAVES_URL = (
    "https://github.com/aThorigny/puppetking/blob/main/docs/getting-started.md#which-saves-work"
)
# Sentinel written to played_character.character in observe mode
# ([T] CK3 1.21.1.1, 19-20 December 2026; see docs/measured-facts.md).
_NO_CHARACTER_ID = 0xFFFFFFFF


@dataclass(frozen=True, slots=True)
class SaveMeta:
    """Header metadata extracted from a save's ``meta_data`` block."""

    date: str | None
    version: str | None
    save_game_version: int | None
    player_name: str | None
    title_name: str | None
    raw: Block


def _format_error(detail: str, *, offset: int | None = None) -> SaveFormatError:
    return SaveFormatError(f"{detail} ({_UNSUPPORTED_NOTE})", offset=offset)


def _looks_binary(data: bytes, *, sample_size: int = 4096) -> bool:
    if not data:
        return False
    sample = data[:sample_size]
    if b"\x00" in sample:
        return True
    if sample.startswith(_UTF8_BOM):
        sample = sample[len(_UTF8_BOM) :]
        if not sample:
            return False
    text = sample.decode("utf-8", errors="replace")
    non_printable = sum(
        1 for ch in text if ch == "\ufffd" or (ch not in "\t\n\r" and not ch.isprintable())
    )
    return non_printable * 2 > len(text)


def _strip_offset_suffix(exc: SaveFormatError) -> str:
    msg = str(exc)
    if exc.offset is not None:
        suffix = f" (at byte offset {exc.offset})"
        if msg.endswith(suffix):
            return msg[: -len(suffix)]
    return msg


def _opt_str(block: Block, key: str) -> str | None:
    val = block.get(key)
    if val is None:
        return None
    if isinstance(val, str):
        return val
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return str(val)
    return None


def _opt_int(block: Block, key: str) -> int | None:
    val = block.get(key)
    if val is None:
        return None
    if isinstance(val, int) and not isinstance(val, bool):
        return val
    if isinstance(val, str):
        try:
            return int(val)
        except ValueError:
            return None
    return None


def _parse_meta_bytes(meta_bytes: bytes, *, base_offset: int | None = None) -> SaveMeta:
    if not meta_bytes:
        raise _format_error("empty 'meta_data' section", offset=base_offset)
    if b"\x00" in meta_bytes or _looks_binary(meta_bytes):
        raise _format_error("binary content in save 'meta_data'", offset=base_offset)
    if len(meta_bytes) > _ALWAYS_READ_SIZE:
        raise SaveFormatError("'meta_data' is too large for a save", offset=base_offset)
    try:
        parsed = parse(meta_bytes)
    except SaveFormatError as exc:
        abs_offset = (
            base_offset + exc.offset
            if base_offset is not None and exc.offset is not None
            else exc.offset
        )
        raise _format_error(
            f"malformed 'meta_data': {_strip_offset_suffix(exc)}",
            offset=abs_offset,
        ) from exc

    if "meta_data" not in parsed:
        raise _format_error("missing 'meta_data' block in save header", offset=base_offset)
    try:
        meta_block = parsed["meta_data"]
    except SavePathError as exc:
        raise _format_error(f"invalid 'meta_data' block: {exc}", offset=base_offset) from exc
    if not isinstance(meta_block, Block):
        raise _format_error("'meta_data' entry is not a block", offset=base_offset)

    try:
        return SaveMeta(
            date=_opt_str(meta_block, "meta_date"),
            version=_opt_str(meta_block, "version"),
            save_game_version=_opt_int(meta_block, "save_game_version"),
            player_name=_opt_str(meta_block, "meta_player_name"),
            title_name=_opt_str(meta_block, "meta_title_name"),
            raw=meta_block,
        )
    except SavePathError as exc:
        raise _format_error(f"invalid field in 'meta_data': {exc}", offset=base_offset) from exc


def _read_header(stream: BinaryIO) -> tuple[int, int, str]:
    """Read and validate the ``SAV`` header line; return ``(header_end, meta_length, kind)``."""
    raw = stream.read(_HEADER_PREFIX_LEN + 1)
    if len(raw) < _HEADER_PREFIX_LEN + 1:
        raise _format_error("truncated save file: incomplete 'SAV' header", offset=0)

    term = raw[_HEADER_PREFIX_LEN : _HEADER_PREFIX_LEN + 1]
    if term == b"\n":
        header_end = _HEADER_PREFIX_LEN + 1
    elif term == b"\r":
        lf = stream.read(1)
        if lf != b"\n":
            raise _format_error("invalid 'SAV' header line ending", offset=_HEADER_PREFIX_LEN)
        header_end = _HEADER_PREFIX_LEN + 2
    else:
        raise _format_error("missing or malformed 'SAV' header", offset=0)

    match = _HEADER_RE.match(raw[:_HEADER_PREFIX_LEN])
    if match is None:
        raise _format_error("missing or malformed 'SAV' header", offset=0)

    kind = match.group(2).decode("ascii").lower()
    meta_length = int(match.group(4), 16)
    return header_end, meta_length, kind


def _read_meta_block_from_stream(stream: BinaryIO) -> bytes:
    """Read only the leading ``meta_data={ ... }`` block from a gamestate stream."""
    first = stream.read(_STREAM_CHUNK_SIZE)
    if not first:
        raise _format_error("truncated save: empty 'gamestate' member")
    if _looks_binary(first):
        raise _format_error("binary content in 'gamestate' member")

    buf = bytearray(first)
    match = _META_START_RE.match(buf)
    if match is None:
        raise _format_error("missing 'meta_data' block at start of 'gamestate'")

    pos = match.end()
    depth = 1
    in_string = False
    escape = False
    in_comment = False

    while True:
        buf_len = len(buf)
        while pos < buf_len:
            b = buf[pos]
            pos += 1
            if in_comment:
                if b == 10:  # '\n'
                    in_comment = False
            elif in_string:
                if escape:
                    escape = False
                elif b == 92:  # '\\'
                    escape = True
                elif b == 34:  # '"'
                    in_string = False
            else:
                if b == 34:  # '"'
                    in_string = True
                elif b == 35:  # '#'
                    in_comment = True
                elif b == 123:  # '{'
                    depth += 1
                elif b == 125:  # '}'
                    depth -= 1
                    if depth == 0:
                        return bytes(buf[:pos])
        more = stream.read(_STREAM_CHUNK_SIZE)
        if not more:
            raise _format_error("truncated 'meta_data' block in 'gamestate'")
        if b"\x00" in more:
            raise _format_error("binary content in 'gamestate' member")
        buf.extend(more)


def _check_unpacked_size(info: zipfile.ZipInfo, packed: int) -> None:
    """Refuse a member that unpacks to far more than a save file of ``packed`` bytes can."""
    # The packed size written in the archive is not used: it can be wrong.
    if info.file_size > max(_ALWAYS_READ_SIZE, _MAX_ZIP_RATIO * packed):
        raise SaveFormatError(
            f"'{info.filename}' unpacks to {info.file_size} bytes, too many for a save file "
            f"of {packed} bytes"
        )


def _open_zip_info(stream: BinaryIO, *, read_meta: bool) -> tuple[int, SaveMeta | None]:
    """Read zip central directory for ``gamestate`` size and optional metadata."""
    packed = stream.seek(0, os.SEEK_END)
    try:
        with zipfile.ZipFile(stream, "r") as zf:
            try:
                gamestate_info = zf.getinfo("gamestate")
            except KeyError as exc:
                raise _format_error("compressed save has no 'gamestate' member") from exc
            _check_unpacked_size(gamestate_info, packed)
            size = gamestate_info.file_size
            meta: SaveMeta | None = None
            if read_meta:
                if "meta" in zf.namelist():
                    _check_unpacked_size(zf.getinfo("meta"), packed)
                    meta_bytes = zf.read("meta")
                else:
                    with zf.open("gamestate", "r") as gs_stream:
                        meta_bytes = _read_meta_block_from_stream(gs_stream)
                meta = _parse_meta_bytes(meta_bytes)
            return size, meta
    except SaveFormatError:
        raise
    except (
        zipfile.BadZipFile,
        zlib.error,
        EOFError,
        RuntimeError,
        NotImplementedError,
    ) as exc:
        raise _format_error(f"corrupted or truncated compressed save: {exc}") from exc


def _validate_path(path: tuple[str | int, ...]) -> None:
    if not path:
        raise TypeError("path must contain at least one segment")
    for part in path:
        if isinstance(part, bool) or not isinstance(part, (str, int)):
            raise TypeError(
                f"path segments must be str or int, got {type(part).__name__}"
            )


def _format_path(path: tuple[str | int, ...]) -> str:
    return " > ".join(str(part) for part in path)


def _suggest_keys(
    key: str, available_keys: Iterable[str], limit: int = 10
) -> list[str]:
    unique_keys = list(dict.fromkeys(available_keys))
    if not unique_keys:
        return []
    matches = difflib.get_close_matches(key, unique_keys, n=limit, cutoff=0)
    if len(matches) < limit:
        seen = set(matches)
        for candidate in unique_keys:
            if candidate not in seen:
                matches.append(candidate)
                seen.add(candidate)
                if len(matches) == limit:
                    break
    return matches


def _missing_key_error(
    path: tuple[str | int, ...],
    idx: int,
    available_keys: Iterable[str],
) -> SavePathError:
    key = str(path[idx])
    location = "top level" if idx == 0 else str(path[idx - 1])
    full_path = _format_path(path)
    suggestions = _suggest_keys(key, available_keys)
    if suggestions:
        joined = ", ".join(suggestions)
        return SavePathError(
            f"no key {key!r} at {location} (path: {full_path}); closest keys: {joined}"
        )
    return SavePathError(
        f"no key {key!r} at {location} (path: {full_path}); no keys at this level"
    )


def _repeated_key_error(
    path: tuple[str | int, ...], idx: int, count: int
) -> SavePathError:
    key = str(path[idx])
    location = "top level" if idx == 0 else str(path[idx - 1])
    full_path = _format_path(path)
    return SavePathError(
        f"repeated key {key!r} at {location} ({count} occurrences; "
        f"path: {full_path}); use raw_all() instead"
    )


def _not_descendable_error(path: tuple[str | int, ...], idx: int) -> SavePathError:
    key = str(path[idx])
    full_path = _format_path(path)
    return SavePathError(
        f"cannot descend into {key!r} (path: {full_path}): value is not a block"
    )


def _list_key_error(path: tuple[str | int, ...], idx: int) -> SavePathError:
    key = str(path[idx])
    location = "top level" if idx == 0 else str(path[idx - 1])
    full_path = _format_path(path)
    return SavePathError(
        f"cannot look up key {key!r} in list at {location} (path: {full_path}); "
        "use an integer index"
    )


def _index_out_of_range_error(
    path: tuple[str | int, ...], idx: int, length: int
) -> SavePathError:
    index = path[idx]
    location = "top level" if idx == 0 else str(path[idx - 1])
    full_path = _format_path(path)
    return SavePathError(
        f"index {index} out of range for list of length {length} at {location} "
        f"(path: {full_path})"
    )


def _is_brace_block(data: bytes, entry: save_index.Entry) -> bool:
    return (
        entry.end - entry.start >= 2
        and data[entry.start] == 123
        and data[entry.end - 1] == 125
    )


def _walk_parsed(
    current: Any,
    path: tuple[str | int, ...],
    start_idx: int,
) -> list[Any]:
    """Continue walking ``path[start_idx:]`` inside parsed Python values."""
    last_idx = len(path) - 1
    for idx in range(start_idx, len(path)):
        part = path[idx]
        if isinstance(current, list):
            if not isinstance(part, int):
                raise _list_key_error(path, idx)
            try:
                value = current[part]
            except IndexError as exc:
                raise _index_out_of_range_error(path, idx, len(current)) from exc
            if idx == last_idx:
                return [value]
            current = value
        elif isinstance(current, Block):
            key = str(part)
            matches = current.get_all(key)
            if not matches:
                raise _missing_key_error(path, idx, current.keys())
            if idx == last_idx:
                return matches
            if len(matches) > 1:
                raise _repeated_key_error(path, idx, len(matches))
            current = matches[0]
        else:
            raise _not_descendable_error(path, idx - 1)
    raise SavePathError(f"lookup failed for path {_format_path(path)!r}")  # pragma: no cover


class Save:
    """Opened Crusader Kings III save file.

    :meth:`open` reads only the ``SAV`` header and ``meta_data`` block, keeping no
    file handle open. The full game state is loaded into memory on first demand
    and released when leaving a ``with`` block.
    """

    def __init__(
        self,
        *,
        path: Path,
        meta: SaveMeta,
        size: int,
        compressed: bool,
        state_offset: int,
    ) -> None:
        self.path: Path = path
        self.meta: SaveMeta = meta
        self.size: int = size
        self.compressed: bool = compressed
        self._state_offset: int = state_offset
        self._state: bytes | None = None
        self._index_cache: dict[tuple[int, int], list[save_index.Entry]] = {}

    @classmethod
    def open(cls, path: str | os.PathLike[str]) -> Save:
        """Open a CK3 save file and parse its header and ``meta_data`` block.

        Binary save kinds (``01``, ``03``, ``05``) are rejected directly from
        the ``SAV`` header before reading ``meta_data`` or the game state.

        Raises :class:`FileNotFoundError` if ``path`` does not exist, or
        :class:`SaveFormatError` if the file is truncated, binary/Ironman, or
        otherwise not a supported plain-text or zip save.
        """
        save_path = Path(path)
        with open(save_path, "rb") as f:
            file_size = save_path.stat().st_size
            header_end, meta_length, kind = _read_header(f)
            if kind in _BINARY_KINDS:
                raise SaveFormatError(
                    f"binary save (kind {kind}) cannot be read: "
                    "only plain-text saves (kinds 00 and 02) are supported; "
                    f"see {_WHICH_SAVES_URL}"
                )

            head4 = f.read(4)
            if head4 == _ZIP_MAGIC:
                size, zip_meta = _open_zip_info(f, read_meta=True)
                if zip_meta is None:
                    raise _format_error("missing 'meta_data' block in compressed save")
                return cls(
                    path=save_path,
                    meta=zip_meta,
                    size=size,
                    compressed=True,
                    state_offset=header_end,
                )

            if meta_length == 0:
                raise _format_error(
                    "empty 'meta_data' length in save header",
                    offset=header_end,
                )
            if header_end + meta_length > file_size:
                raise _format_error(
                    "save header 'meta_data' length exceeds file size",
                    offset=header_end,
                )

            if meta_length <= len(head4):
                meta_bytes = head4[:meta_length]
                already_after = head4[meta_length:]
                need = 4 - len(already_after)
                after_meta = already_after + (f.read(need) if need > 0 else b"")
            else:
                rest = f.read(meta_length - len(head4))
                if len(head4) + len(rest) < meta_length:
                    raise _format_error(
                        "truncated save file while reading 'meta_data'",
                        offset=header_end,
                    )
                meta_bytes = head4 + rest
                after_meta = f.read(4)

            meta = _parse_meta_bytes(meta_bytes, base_offset=header_end)
            state_offset = header_end + meta_length

            if after_meta == _ZIP_MAGIC:
                size, _ = _open_zip_info(f, read_meta=False)
                return cls(
                    path=save_path,
                    meta=meta,
                    size=size,
                    compressed=True,
                    state_offset=state_offset,
                )

            if after_meta and _looks_binary(after_meta):
                raise _format_error(
                    "binary content detected in game state",
                    offset=state_offset,
                )

            size = file_size - state_offset
            return cls(
                path=save_path,
                meta=meta,
                size=size,
                compressed=False,
                state_offset=state_offset,
            )

    def _gamestate(self) -> bytes:
        """Load and cache the uncompressed game state bytes on first need."""
        if self._state is not None:
            return self._state
        if self.compressed:
            try:
                with zipfile.ZipFile(self.path, "r") as zf:
                    data = zf.read("gamestate")
            except (
                zipfile.BadZipFile,
                zlib.error,
                KeyError,
                EOFError,
                RuntimeError,
                NotImplementedError,
            ) as exc:
                raise _format_error(
                    f"failed to read 'gamestate' from compressed save: {exc}"
                ) from exc
        else:
            with open(self.path, "rb") as f:
                f.seek(self._state_offset)
                data = f.read()
        if _looks_binary(data):
            raise _format_error("binary content detected in game state")
        self._state = data
        return data

    def _get_block_index(
        self, data: bytes, start: int, end: int
    ) -> list[save_index.Entry]:
        """Return cached direct entries for ``data[start:end]``, scanning once if needed."""
        cache_key = (start, end)
        entries = self._index_cache.get(cache_key)
        if entries is None:
            entries = save_index.index_block(data, start, end)
            self._index_cache[cache_key] = entries
        return entries

    def _walk_index(
        self,
        data: bytes,
        path: tuple[str | int, ...],
        *,
        allow_list_fallback: bool,
    ) -> tuple[list[save_index.Entry] | None, save_index.Entry | None, int]:
        block_start = 0
        block_end = len(data)
        parent_entry: save_index.Entry | None = None
        last_idx = len(path) - 1

        for idx, part in enumerate(path):
            entries = self._get_block_index(data, block_start, block_end)
            if (
                allow_list_fallback
                and not entries
                and isinstance(part, int)
                and parent_entry is not None
            ):
                return None, parent_entry, idx

            key = str(part)
            matches = [entry for entry in entries if entry.key == key]
            if not matches:
                raise _missing_key_error(path, idx, (entry.key for entry in entries))
            if idx == last_idx:
                return matches, None, len(path)
            if len(matches) > 1:
                raise _repeated_key_error(path, idx, len(matches))

            entry = matches[0]
            if not _is_brace_block(data, entry):
                raise _not_descendable_error(path, idx)
            parent_entry = entry
            block_start = entry.start + 1
            block_end = entry.end - 1

        raise SavePathError(f"lookup failed for path {_format_path(path)!r}")  # pragma: no cover

    def _lookup(self, path: tuple[str, ...]) -> list[save_index.Entry]:
        """Locate entries for ``path`` inside the game state, caching each scanned block."""
        if not path:
            raise SavePathError("lookup path must not be empty")
        data = self._gamestate()
        matches, _, _ = self._walk_index(data, path, allow_list_fallback=False)
        if matches is None:  # pragma: no cover
            raise SavePathError(f"lookup failed for path {_format_path(path)!r}")
        return matches

    def _walk(self, path: tuple[str | int, ...]) -> list[Any]:
        """Walk ``path`` and return all parsed values for the final segment."""
        _validate_path(path)
        data = self._gamestate()
        matches, fallback_entry, fallback_idx = self._walk_index(
            data, path, allow_list_fallback=True
        )
        if matches is not None:
            return [parse_value(data, entry.start, entry.end) for entry in matches]
        if fallback_entry is None:  # pragma: no cover
            raise SavePathError(f"lookup failed for path {_format_path(path)!r}")
        parsed = parse_value(data, fallback_entry.start, fallback_entry.end)
        return _walk_parsed(parsed, path, fallback_idx)

    def raw(self, *path: str | int) -> Any:
        """Read the single value at ``path`` using the lazy block index.

        Each segment is a ``str`` key or an ``int`` index into a list; an ``int``
        given where a block is found is looked up as ``str(n)``. Only the target
        value (or the first list encountered on the path) is parsed with
        :func:`puppetking.paradox_text.parse_value`, and parsed objects are not
        cached beyond the block index.

        Raises :class:`TypeError` if ``path`` is empty or contains an unsupported
        segment type, :class:`SavePathError` if any segment is missing, ambiguous
        (repeated key — use :meth:`raw_all`), out of range, or non-descendable,
        or :class:`SaveFormatError` if the save content is malformed.
        """
        values = self._walk(path)
        if len(values) > 1:
            raise _repeated_key_error(path, len(path) - 1, len(values))
        return values[0]

    def raw_all(self, *path: str | int) -> list[Any]:
        """Read all values matching the final segment of ``path`` in order.

        Returns a one-element list when the final key appears once or when the
        final segment indexes a list. Raises :class:`SavePathError` if an
        intermediate key is repeated or if any segment cannot be resolved,
        :class:`TypeError` for an empty or invalid path, and
        :class:`SaveFormatError` on malformed save content.
        """
        return self._walk(path)

    def has(self, *path: str | int) -> bool:
        """Return ``True`` if ``path`` resolves in the save, ``False`` otherwise.

        Only catches :class:`SavePathError`; :class:`SaveFormatError` and
        :class:`TypeError` propagate so corrupted saves and bad calls are not
        hidden.
        """
        _validate_path(path)
        data = self._gamestate()
        try:
            matches, _, _ = self._walk_index(data, path, allow_list_fallback=True)
            if matches is not None:
                return True
            self._walk(path)
        except SavePathError:
            return False
        return True

    def get(self, *path: str | int, default: Any = None) -> Any:
        """Return the single value at ``path``, or ``default`` if not found.

        Only catches :class:`SavePathError` while locating ``path``; raises
        :class:`SavePathError` if the final key appears more than once (matching
        :meth:`puppetking.paradox_text.Block.get`), and propagates
        :class:`SaveFormatError` and :class:`TypeError`.
        """
        try:
            values = self._walk(path)
        except SavePathError:
            return default
        if len(values) > 1:
            raise _repeated_key_error(path, len(path) - 1, len(values))
        return values[0]

    @property
    def player_id(self) -> int | None:
        """Return the played character's id (``played_character.character``), or ``None``.

        Returns ``None`` when ``played_character`` or its ``character`` key is
        absent, or when the game wrote ``4294967295`` (observe mode). Raises
        :class:`SaveFormatError` if the value is present but not an integer or
        if the save is malformed.
        """
        value = self.get("played_character", "character")
        if value is None:
            return None
        if isinstance(value, int) and not isinstance(value, bool):
            if value == _NO_CHARACTER_ID:
                return None
            return value
        raise SaveFormatError(
            f"'played_character.character' must be an integer, got {type(value).__name__}"
        )

    def character(self, char_id: int | str) -> Character:
        """Return a :class:`~puppetking.save_views.Character` view for ``char_id``.

        Looks up ``char_id`` under ``living`` first, then ``dead_unprunable``,
        lazily reading only the top-level index, the matching section index,
        ``traits_lookup`` (when needed), and the character's block.

        Raises :class:`SavePathError` if ``char_id`` is absent from both
        sections, or :class:`SaveFormatError` if the character data or
        ``traits_lookup`` is malformed.
        """
        return _read_character(self, char_id)

    def check(self) -> SoftCheck:
        """Return a new :class:`~puppetking.soft_check.SoftCheck` collector."""
        return SoftCheck()

    @staticmethod
    def diff(
        a: Save | str | os.PathLike[str],
        b: Save | str | os.PathLike[str],
        *,
        scope: Sequence[str | int],
        max_changes: int = 200,
    ) -> SaveDiff:
        """Compare ``scope`` across two saves and return a :class:`SaveDiff`.

        ``a`` and ``b`` may be file paths or open :class:`Save` instances; any
        path is opened with :meth:`Save.open` and closed before returning.
        ``scope`` is a non-empty path tuple; ``("character", char_id)`` is a
        shortcut that finds the character in ``living`` or ``dead_unprunable``,
        reports a change in alive state as ``character.<id>.alive``, and
        resolves trait indexes through each save's ``traits_lookup``.
        """
        return _diff_saves(a, b, scope=scope, max_changes=max_changes)

    def __enter__(self) -> Save:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: object,
    ) -> None:
        self._state = None
        self._index_cache.clear()

    def __repr__(self) -> str:
        return (
            f"Save({self.path.name!r}, "
            f"date={self.meta.date!r}, "
            f"version={self.meta.version!r})"
        )
