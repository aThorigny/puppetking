"""Offline unit tests for opening CK3 saves and reading their header metadata."""

from __future__ import annotations

import builtins
import dataclasses
import io
import os
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from puppetking.paradox_text import Block, parse
from puppetking.save import Save, SaveMeta
from puppetking.save_errors import SaveError, SaveFormatError, SavePathError

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "saves"


def _load_fixture_lf(name: str) -> bytes:
    return (FIXTURES / name).read_bytes().replace(b"\r\n", b"\n")


def _make_header(
    meta_length: int,
    *,
    version: str = "01",
    kind: str = "00",
    seed: str = "5d8326f0",
    line_ending: bytes = b"\n",
) -> bytes:
    return f"SAV{version}{kind}{seed}{meta_length:08x}".encode("ascii") + line_ending


def _make_save(
    tmp_path: Path,
    meta_text: str | bytes,
    state_text: str | bytes,
    *,
    name: str = "pk_test.ck3",
    version: str = "01",
    kind: str = "00",
    seed: str = "5d8326f0",
    meta_length: int | None = None,
    line_ending: bytes = b"\n",
) -> Path:
    meta_bytes = meta_text.encode("utf-8") if isinstance(meta_text, str) else meta_text
    state_bytes = state_text.encode("utf-8") if isinstance(state_text, str) else state_text
    length = len(meta_bytes) if meta_length is None else meta_length
    header = _make_header(length, version=version, kind=kind, seed=seed, line_ending=line_ending)
    path = tmp_path / name
    path.write_bytes(header + meta_bytes + state_bytes)
    return path


def _build_zip(members: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for member_name, payload in members.items():
            zf.writestr(member_name, payload)
    return buf.getvalue()


def _assert_ironman_binary_error(exc: SaveFormatError) -> None:
    msg = str(exc).lower()
    assert "ironman" in msg
    assert "binary" in msg


def test_open_plain_fixture_file():
    fixture_path = FIXTURES / "plain_1066_save.txt"
    save = Save.open(fixture_path)

    assert save.path == fixture_path
    assert save.compressed is False
    assert save.size > 0
    assert save._state is None
    assert isinstance(save.meta, SaveMeta)
    assert save.meta.date == "1066.9.15"
    assert save.meta.version == "1.21.1.1"
    assert save.meta.save_game_version == 21
    assert save.meta.player_name == "Duke Aldric"
    assert save.meta.title_name == "Duchy of Valmont"
    assert isinstance(save.meta.raw, Block)
    assert save.meta.raw["ironman"] is False
    assert repr(save) == "Save('plain_1066_save.txt', date='1066.9.15', version='1.21.1.1')"

    state = parse(save._gamestate())
    assert state["living"]["90001"]["first_name"] == "Aldric"
    assert state["landed_titles"]["landed_titles"]["5001"]["key"] == "d_valmont"


def test_open_plain_multiline_save_and_str_path(tmp_path: Path):
    meta_bytes = _load_fixture_lf("plain_1066_meta.txt")
    state_bytes = _load_fixture_lf("plain_1066_gamestate.txt")
    save_path = _make_save(tmp_path, meta_bytes, state_bytes, name="pk_test.ck3")

    save = Save.open(str(save_path))
    assert save.path == save_path
    assert save.compressed is False
    assert save.size == len(state_bytes)
    assert save.meta.date == "1066.9.15"
    assert save.meta.version == "1.21.1.1"
    assert save.meta.save_game_version == 21
    assert save.meta.player_name == "Duke Aldric"
    assert save.meta.title_name == "Duchy of Valmont"
    assert save.meta.raw["mods"] == ["mod/valmont_test.mod"]
    assert save.meta.raw["meta_main_portrait"]["id"] == 90001
    assert repr(save) == "Save('pk_test.ck3', date='1066.9.15', version='1.21.1.1')"

    with pytest.raises(dataclasses.FrozenInstanceError):
        save.meta.date = "1067.1.1"  # type: ignore[misc]

    first = save._gamestate()
    second = save._gamestate()
    assert first == state_bytes
    assert first is second


def test_context_manager_releases_gamestate_and_keeps_no_handle(tmp_path: Path):
    meta_bytes = _load_fixture_lf("plain_1066_meta.txt")
    state_bytes = _load_fixture_lf("plain_1066_gamestate.txt")
    save_path = _make_save(tmp_path, meta_bytes, state_bytes)

    with Save.open(save_path) as save:
        assert save._state is None
        data = save._gamestate()
        assert data == state_bytes
        assert save._state is data
    assert save._state is None

    # No file descriptor or mmap is kept open, so the file can be removed right away.
    save2 = Save.open(save_path)
    save_path.unlink()
    assert save2.meta.date == "1066.9.15"


def test_open_crlf_header(tmp_path: Path):
    meta_bytes = _load_fixture_lf("plain_1066_meta.txt")
    state_bytes = _load_fixture_lf("plain_1066_gamestate.txt")
    save_path = _make_save(tmp_path, meta_bytes, state_bytes, line_ending=b"\r\n")

    save = Save.open(save_path)
    assert save.compressed is False
    assert save.size == len(state_bytes)
    assert save.meta.date == "1066.9.15"
    assert save._gamestate() == state_bytes


def test_open_zip_after_plaintext_meta(tmp_path: Path):
    meta_bytes = _load_fixture_lf("plain_1066_meta.txt")
    state_bytes = _load_fixture_lf("plain_1066_gamestate.txt")
    zip_bytes = _build_zip({"gamestate": state_bytes})
    save_path = tmp_path / "zip_with_text_meta.ck3"
    save_path.write_bytes(_make_header(len(meta_bytes), kind="02") + meta_bytes + zip_bytes)

    with Save.open(save_path) as save:
        assert save.compressed is True
        assert save.size == len(state_bytes)
        assert save._state is None
        assert save.meta.date == "1066.9.15"
        assert save.meta.version == "1.21.1.1"
        assert save.meta.save_game_version == 21
        assert save._gamestate() == state_bytes
    assert save._state is None


def test_open_zip_with_meta_member(tmp_path: Path):
    meta_bytes = _load_fixture_lf("plain_1066_meta.txt")
    state_bytes = _load_fixture_lf("plain_1066_gamestate.txt")
    zip_bytes = _build_zip({"meta": meta_bytes, "gamestate": state_bytes})
    save_path = tmp_path / "zip_with_meta_entry.ck3"
    save_path.write_bytes(_make_header(0, kind="02") + zip_bytes)

    save = Save.open(save_path)
    assert save.compressed is True
    assert save.size == len(state_bytes)
    assert save._state is None
    assert save.meta.date == "1066.9.15"
    assert save.meta.player_name == "Duke Aldric"
    assert save._gamestate() == state_bytes


@pytest.mark.parametrize("header_meta_len", [0, 999999])
def test_open_zip_with_meta_inside_gamestate(tmp_path: Path, header_meta_len: int):
    meta_with_tricky_tokens = (
        b"\xef\xbb\xbf"
        b"# leading comment with } brace\n"
        b"meta_data={\n"
        b"\tsave_game_version=21\n"
        b'\tversion="1.21.1.1"\n'
        b"\tmeta_date=1066.9.15\n"
        b'\tmeta_player_name="Duke {Aldric} \\"Bold\\\\\\"" # comment }\n'
        b'\tmeta_title_name="Duchy of Valmont"\n'
        b'\tmods={ "a" }\n'
        b"\tironman=no\n"
        b"}\n"
    )
    state_body = _load_fixture_lf("plain_1066_gamestate.txt")
    full_gamestate = meta_with_tricky_tokens + state_body
    zip_bytes = _build_zip({"gamestate": full_gamestate})
    save_path = tmp_path / f"zip_inline_meta_{header_meta_len}.ck3"
    save_path.write_bytes(_make_header(header_meta_len, kind="02") + zip_bytes)

    save = Save.open(save_path)
    assert save.compressed is True
    assert save.size == len(full_gamestate)
    assert save._state is None
    assert save.meta.date == "1066.9.15"
    assert save.meta.version == "1.21.1.1"
    assert save.meta.save_game_version == 21
    assert save.meta.player_name == 'Duke {Aldric} "Bold\\"'
    assert save._gamestate() == full_gamestate


def test_zip_detected_by_signature_not_extension(tmp_path: Path):
    meta_bytes = _load_fixture_lf("plain_1066_meta.txt")
    state_bytes = _load_fixture_lf("plain_1066_gamestate.txt")

    zip_as_txt = tmp_path / "archived.txt"
    zip_as_txt.write_bytes(
        _make_header(len(meta_bytes), kind="02")
        + meta_bytes
        + _build_zip({"gamestate": state_bytes})
    )
    save_zip = Save.open(zip_as_txt)
    assert save_zip.compressed is True
    assert save_zip._gamestate() == state_bytes

    plain_as_zip = _make_save(tmp_path, meta_bytes, state_bytes, name="plain.zip")
    save_plain = Save.open(plain_as_zip)
    assert save_plain.compressed is False
    assert save_plain._gamestate() == state_bytes


def _patch_counting_open(
    monkeypatch: pytest.MonkeyPatch, target: Path
) -> list[int]:
    counter = [0]
    real_open = builtins.open

    class _CountingReader:
        def __init__(self, inner):
            self._inner = inner

        def read(self, size=-1):
            data = self._inner.read(size)
            counter[0] += len(data)
            return data

        def __enter__(self):
            self._inner.__enter__()
            return self

        def __exit__(self, exc_type, exc, tb):
            return self._inner.__exit__(exc_type, exc, tb)

        def __getattr__(self, name):
            return getattr(self._inner, name)

    def _wrapped_open(file, mode="r", *args, **kwargs):
        handle = real_open(file, mode, *args, **kwargs)
        if isinstance(file, (str, os.PathLike)) and Path(file) == target and "b" in mode:
            return _CountingReader(handle)
        return handle

    monkeypatch.setattr(builtins, "open", _wrapped_open)
    return counter


def test_open_large_plain_file_reads_only_meta(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    meta_bytes = _load_fixture_lf("plain_1066_meta.txt")
    # Invalid Paradox text after meta_data would fail if Save.open() tried to parse the whole file.
    chunk = b'playthrough_id="valmont-big" broken={ { { { # padding line for 20 MB test\n'
    repeat = (20 * 1024 * 1024) // len(chunk) + 1
    big_state = chunk * repeat
    assert len(big_state) >= 20 * 1024 * 1024

    big_path = _make_save(tmp_path, meta_bytes, big_state, name="large_20mb.ck3")
    counter = _patch_counting_open(monkeypatch, big_path)
    save = Save.open(big_path)

    assert save.meta.date == "1066.9.15"
    assert save.compressed is False
    assert save.size == len(big_state)
    assert save._state is None
    assert counter[0] == 24 + len(meta_bytes) + 4


def test_open_large_zip_does_not_decompress_gamestate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    meta_bytes = _load_fixture_lf("plain_1066_meta.txt")
    big_state = b'playthrough_id="zip-big"\n' + (b"padding_key=1234567890\n" * 100_000)
    assert len(big_state) > 2 * 1024 * 1024
    zip_bytes = _build_zip({"gamestate": big_state})

    zip_path = tmp_path / "large_zip.ck3"
    zip_path.write_bytes(_make_header(len(meta_bytes), kind="02") + meta_bytes + zip_bytes)

    counter = _patch_counting_open(monkeypatch, zip_path)
    save = Save.open(zip_path)

    assert save.compressed is True
    assert save.size == len(big_state)
    assert save._state is None
    assert counter[0] < 10_000


def test_missing_fields_in_meta_data(tmp_path: Path):
    empty_meta = _make_save(
        tmp_path,
        "meta_data={\n\tironman=no\n}\n",
        'playthrough_id="min"\n',
        name="minimal.ck3",
    )
    save = Save.open(empty_meta)
    assert save.meta.date is None
    assert save.meta.version is None
    assert save.meta.save_game_version is None
    assert save.meta.player_name is None
    assert save.meta.title_name is None
    assert save.meta.raw["ironman"] is False
    assert repr(save) == "Save('minimal.ck3', date=None, version=None)"

    unusual_types = _make_save(
        tmp_path,
        (
            "meta_data={\n"
            "\tmeta_date={ nested=1 }\n"
            "\tversion=1.21\n"
            '\tsave_game_version="21"\n'
            "\tmeta_player_name=yes\n"
            "\tmeta_title_name=42\n"
            "}\n"
        ),
        "date=1066.9.15\n",
        name="unusual_types.ck3",
    )
    save2 = Save.open(unusual_types)
    assert save2.meta.date is None
    assert save2.meta.version == "1.21"
    assert save2.meta.save_game_version == 21
    assert save2.meta.player_name is None
    assert save2.meta.title_name == "42"

    bad_int = _make_save(
        tmp_path,
        'meta_data={\n\tsave_game_version="not_an_int"\n}\n',
        "date=1066.9.15\n",
        name="bad_int.ck3",
    )
    assert Save.open(bad_int).meta.save_game_version is None


def test_missing_file_raises_file_not_found(tmp_path: Path):
    with pytest.raises(FileNotFoundError):
        Save.open(tmp_path / "nonexistent.ck3")


def test_missing_sav_header_fixture():
    with pytest.raises(SaveFormatError) as exc_info:
        Save.open(FIXTURES / "no_header_save.txt")
    assert isinstance(exc_info.value, SaveError)
    _assert_ironman_binary_error(exc_info.value)


@pytest.mark.parametrize(
    "raw_bytes",
    [
        b"BAD01005d8326f000000010\nmeta_data={}\n",
        b"SAV0100ZZZZZZZZ00000010\nmeta_data={}\n",
        b"SAV01005d8326f00000001G\nmeta_data={}\n",
        b"SAV01005d8326f000000010Xmeta_data={}\n",
        b"SAV01005d8326f000000010\rXmeta_data={}\n",
    ],
)
def test_invalid_headers(tmp_path: Path, raw_bytes: bytes):
    path = tmp_path / "bad_header.ck3"
    path.write_bytes(raw_bytes)
    with pytest.raises(SaveFormatError) as exc_info:
        Save.open(path)
    _assert_ironman_binary_error(exc_info.value)


def test_wrong_meta_length(tmp_path: Path):
    meta_bytes = _load_fixture_lf("plain_1066_meta.txt")
    state_bytes = _load_fixture_lf("plain_1066_gamestate.txt")

    too_large = _make_save(
        tmp_path,
        meta_bytes,
        state_bytes,
        name="too_large.ck3",
        meta_length=len(meta_bytes) + len(state_bytes) + 100,
    )
    with pytest.raises(SaveFormatError) as exc1:
        Save.open(too_large)
    _assert_ironman_binary_error(exc1.value)

    too_short = _make_save(
        tmp_path,
        meta_bytes,
        state_bytes,
        name="too_short.ck3",
        meta_length=len(meta_bytes) // 2,
    )
    with pytest.raises(SaveFormatError) as exc2:
        Save.open(too_short)
    _assert_ironman_binary_error(exc2.value)

    zero_plain = _make_save(
        tmp_path,
        meta_bytes,
        state_bytes,
        name="zero_plain.ck3",
        meta_length=0,
    )
    with pytest.raises(SaveFormatError) as exc3:
        Save.open(zero_plain)
    _assert_ironman_binary_error(exc3.value)

    tiny_len = _make_save(
        tmp_path,
        meta_bytes,
        state_bytes,
        name="tiny_len.ck3",
        meta_length=2,
    )
    with pytest.raises(SaveFormatError) as exc4:
        Save.open(tiny_len)
    _assert_ironman_binary_error(exc4.value)


def test_binary_content_rejected(tmp_path: Path):
    # NUL bytes inside meta_data (typical of Clausewitz binary Ironman tokens).
    nul_meta = _make_save(
        tmp_path,
        b"\x01\x00\x03\x00\x2e\x28\x00\x00\x04\x00",
        b"date=1066.9.15\n",
        name="nul_meta.ck3",
        kind="01",
    )
    with pytest.raises(SaveFormatError) as exc1:
        Save.open(nul_meta)
    _assert_ironman_binary_error(exc1.value)

    # Non-printable control bytes and invalid UTF-8 without NUL bytes.
    ctrl_meta = _make_save(
        tmp_path,
        bytes(range(1, 32)) + b"\x80\x81\xfe\xff" * 8,
        b"date=1066.9.15\n",
        name="ctrl_meta.ck3",
        kind="01",
    )
    with pytest.raises(SaveFormatError) as exc2:
        Save.open(ctrl_meta)
    _assert_ironman_binary_error(exc2.value)

    # Plain-text meta_data followed by binary gamestate.
    meta_bytes = _load_fixture_lf("plain_1066_meta.txt")
    bin_state = _make_save(
        tmp_path,
        meta_bytes,
        b"\x01\x00\x03\x00\x04\x00\xff\xfe",
        name="bin_state.ck3",
        kind="01",
    )
    with pytest.raises(SaveFormatError) as exc3:
        Save.open(bin_state)
    _assert_ironman_binary_error(exc3.value)

    # Zip with binary 'meta' member.
    zip_bin_meta = tmp_path / "zip_bin_meta.ck3"
    zip_bin_meta.write_bytes(
        _make_header(0, kind="03")
        + _build_zip({"meta": b"\x01\x00\x02\x00\x03\x00", "gamestate": b"date=1066.9.15\n"})
    )
    with pytest.raises(SaveFormatError) as exc4:
        Save.open(zip_bin_meta)
    _assert_ironman_binary_error(exc4.value)

    # Zip with plain-text meta_data and binary 'gamestate' member (caught on _gamestate).
    zip_bin_gs = tmp_path / "zip_bin_gs.ck3"
    zip_bin_gs.write_bytes(
        _make_header(len(meta_bytes), kind="03")
        + meta_bytes
        + _build_zip({"gamestate": b"\x01\x00\x02\x00\x03\x00\x04\x00"})
    )
    save = Save.open(zip_bin_gs)
    with pytest.raises(SaveFormatError) as exc5:
        save._gamestate()
    _assert_ironman_binary_error(exc5.value)

    # Zip with no 'meta' member and binary 'gamestate'.
    zip_bin_only = tmp_path / "zip_bin_only.ck3"
    zip_bin_only.write_bytes(
        _make_header(0, kind="03")
        + _build_zip({"gamestate": b"\x01\x00\x02\x00\x03\x00\x04\x00"})
    )
    with pytest.raises(SaveFormatError) as exc6:
        Save.open(zip_bin_only)
    _assert_ironman_binary_error(exc6.value)


def test_truncated_and_corrupted_files(tmp_path: Path):
    meta_bytes = _load_fixture_lf("plain_1066_meta.txt")

    cases = {
        "empty.ck3": b"",
        "short_header.ck3": b"SAV01005d8",
        "truncated_meta.ck3": _make_header(len(meta_bytes)) + meta_bytes[:20],
        "truncated_zip_direct.ck3": _make_header(0, kind="02") + b"PK\x03\x04truncated",
        "truncated_zip_after_meta.ck3": (
            _make_header(len(meta_bytes), kind="02") + meta_bytes + b"PK\x03\x04truncated"
        ),
        "zip_no_gamestate.ck3": (
            _make_header(len(meta_bytes), kind="02")
            + meta_bytes
            + _build_zip({"other": b"a=1\n"})
        ),
        "zip_empty_gamestate.ck3": (
            _make_header(0, kind="02") + _build_zip({"gamestate": b""})
        ),
        "zip_gamestate_no_meta.ck3": (
            _make_header(0, kind="02") + _build_zip({"gamestate": b'playthrough_id="x"\n'})
        ),
        "zip_gamestate_unclosed_meta.ck3": (
            _make_header(0, kind="02")
            + _build_zip({"gamestate": b"meta_data={\n\tmeta_date=1066.9.15\n"})
        ),
    }

    for filename, content in cases.items():
        path = tmp_path / filename
        path.write_bytes(content)
        with pytest.raises(SaveFormatError) as exc_info:
            Save.open(path)
        _assert_ironman_binary_error(exc_info.value)


def test_missing_or_invalid_meta_data_block(tmp_path: Path):
    no_meta_key = _make_save(
        tmp_path,
        "other={\n\ta=1\n}\n",
        "date=1066.9.15\n",
        name="no_meta_key.ck3",
    )
    with pytest.raises(SaveFormatError):
        Save.open(no_meta_key)

    scalar_meta = _make_save(
        tmp_path,
        "meta_data=42\n",
        "date=1066.9.15\n",
        name="scalar_meta.ck3",
    )
    with pytest.raises(SaveFormatError):
        Save.open(scalar_meta)

    dup_meta = _make_save(
        tmp_path,
        "meta_data={ a=1 }\nmeta_data={ b=2 }\n",
        "date=1066.9.15\n",
        name="dup_meta.ck3",
    )
    with pytest.raises(SaveFormatError):
        Save.open(dup_meta)

    dup_field = _make_save(
        tmp_path,
        "meta_data={\n\tmeta_date=1066.9.15\n\tmeta_date=1066.9.16\n}\n",
        "date=1066.9.15\n",
        name="dup_field.ck3",
    )
    with pytest.raises(SaveFormatError):
        Save.open(dup_field)


def test_lazy_exports_and_import_without_winreg():
    src_dir = Path(__file__).resolve().parents[1] / "src"
    fixture = FIXTURES / "plain_1066_save.txt"
    code = (
        "import sys\n"
        "class _BlockWinreg:\n"
        "    def find_spec(self, fullname, path=None, target=None):\n"
        "        if fullname == 'winreg':\n"
        "            raise ImportError('winreg blocked')\n"
        "        return None\n"
        "sys.modules.pop('winreg', None)\n"
        "sys.meta_path.insert(0, _BlockWinreg())\n"
        "from puppetking import Save, SaveError, SaveFormatError, SavePathError\n"
        "assert 'winreg' not in sys.modules\n"
        "assert 'puppetking.game' not in sys.modules\n"
        "assert issubclass(SaveFormatError, SaveError)\n"
        "assert issubclass(SavePathError, SaveError)\n"
        f"save = Save.open({str(fixture)!r})\n"
        "assert save.meta.date == '1066.9.15'\n"
        "assert save.meta.version == '1.21.1.1'\n"
    )
    env = os.environ.copy()
    existing = env.get("PYTHONPATH")
    env["PYTHONPATH"] = str(src_dir) if not existing else f"{src_dir}{os.pathsep}{existing}"
    result = subprocess.run(  # noqa: S603  fixed Python executable and inline test snippet
        [sys.executable, "-c", code],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert issubclass(SavePathError, SaveError)
