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

from puppetking import save_index
from puppetking.paradox_text import Block, parse
from puppetking.save import Save, SaveMeta
from puppetking.save_errors import SaveError, SaveFormatError, SavePathError

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "saves"
_WHICH_SAVES_URL = (
    "https://github.com/aThorigny/puppetking/blob/main/docs/getting-started.md#which-saves-work"
)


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


@pytest.mark.parametrize("member", ["gamestate", "meta"])
@pytest.mark.parametrize("filler", [b" ", b"a=1\n"], ids=["blanks", "pairs"])
def test_a_small_zip_that_unpacks_to_a_huge_save_is_refused(tmp_path, member, filler):
    members = {"meta": b'meta_data={ meta_date="1066.9.15" }\n', "gamestate": b"a=1\n"}
    members[member] += filler * (17_000_000 // len(filler))
    path = tmp_path / "huge.ck3"
    path.write_bytes(_make_header(0, kind="02") + _build_zip(members))
    with pytest.raises(SaveFormatError, match=f"'{member}' unpacks to"):
        Save.open(path)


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


@pytest.mark.parametrize("kind", ["01", "03", "05"])
def test_binary_header_kind_rejected(tmp_path: Path, kind: str):
    meta_bytes = b"meta_data={\n\tmeta_date=1066.9.15\n}\n"
    state_bytes = b"date=1066.9.15\n"
    header = f"SAV01{kind}12345678{len(meta_bytes):08x}\n".encode("ascii")
    path = tmp_path / f"binary_kind_{kind}.ck3"
    path.write_bytes(header + meta_bytes + state_bytes)

    with pytest.raises(SaveFormatError) as exc_info:
        Save.open(path)

    msg = str(exc_info.value)
    assert f"kind {kind}" in msg
    assert _WHICH_SAVES_URL in msg
    assert exc_info.value.offset is None


def test_text_header_kind_00_with_same_content_opens(tmp_path: Path):
    meta_bytes = b"meta_data={\n\tmeta_date=1066.9.15\n}\n"
    state_bytes = b"date=1066.9.15\n"
    header = f"SAV010012345678{len(meta_bytes):08x}\n".encode("ascii")
    path = tmp_path / "text_kind_00.ck3"
    path.write_bytes(header + meta_bytes + state_bytes)

    save = Save.open(path)
    assert save.meta.date == "1066.9.15"


def test_binary_content_rejected(tmp_path: Path):
    # NUL bytes inside meta_data (typical of Clausewitz binary Ironman tokens).
    nul_meta = _make_save(
        tmp_path,
        b"\x01\x00\x03\x00\x2e\x28\x00\x00\x04\x00",
        b"date=1066.9.15\n",
        name="nul_meta.ck3",
        kind="00",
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
        kind="00",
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
        kind="00",
    )
    with pytest.raises(SaveFormatError) as exc3:
        Save.open(bin_state)
    _assert_ironman_binary_error(exc3.value)

    # Zip with binary 'meta' member.
    zip_bin_meta = tmp_path / "zip_bin_meta.ck3"
    zip_bin_meta.write_bytes(
        _make_header(0, kind="02")
        + _build_zip({"meta": b"\x01\x00\x02\x00\x03\x00", "gamestate": b"date=1066.9.15\n"})
    )
    with pytest.raises(SaveFormatError) as exc4:
        Save.open(zip_bin_meta)
    _assert_ironman_binary_error(exc4.value)

    # Zip with plain-text meta_data and binary 'gamestate' member (caught on _gamestate).
    zip_bin_gs = tmp_path / "zip_bin_gs.ck3"
    zip_bin_gs.write_bytes(
        _make_header(len(meta_bytes), kind="02")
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
        _make_header(0, kind="02")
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


def test_raw_depths_and_parser_types():
    with Save.open(FIXTURES / "plain_1066_save.txt") as save:
        # Depth 1
        assert save.raw("date") == "1066.9.15"
        assert save.raw("playthrough_timer") == 120
        assert type(save.raw("playthrough_timer")) is int

        # Depth 2 (returns a Block, not cached across calls)
        char = save.raw("living", "90001")
        assert isinstance(char, Block)
        assert char["first_name"] == "Aldric"
        char_again = save.raw("living", "90001")
        assert char_again == char
        assert char_again is not char

        # Depth 3
        assert save.raw("living", "90001", "first_name") == "Aldric"
        assert save.raw("living", "90002", "female") is True
        assert save.raw("living", "90001", "traits") == [12, 45, 88]

        # Depth 4
        assert save.raw("landed_titles", "landed_titles", "5001", "key") == "d_valmont"
        assert save.raw("dynasties", "dynasty_house", "7001", "name") == "House Valmont"

        # Depth 5
        gold = save.raw("living", "90001", "alive_data", "gold", "value")
        assert gold == 142.5
        assert type(gold) is float


def test_raw_int_keys_and_list_indexes(tmp_path: Path):
    with Save.open(FIXTURES / "plain_1066_save.txt") as save:
        # int given where a block is found becomes str(n).
        assert save.raw("living", 90001, "first_name") == "Aldric"
        assert save.raw("living", 90001)["culture"] == 101
        assert save.raw("landed_titles", "landed_titles", 5001, "holder") == 90001

        # int given where a list is found indexes the list.
        assert save.raw("living", "90001", "skill", 0) == 9
        assert save.raw("living", "90001", "skill", 3) == 7
        assert save.raw("living", "90001", "skill", -1) == 12

        for bad_idx in (99, -99):
            with pytest.raises(SavePathError) as exc_info:
                save.raw("living", "90001", "skill", bad_idx)
            assert isinstance(exc_info.value, LookupError)
            msg = str(exc_info.value)
            assert "skill" in msg
            assert f"living > 90001 > skill > {bad_idx}" in msg

    meta_bytes = _load_fixture_lf("plain_1066_meta.txt")
    state_bytes = (
        b"items={\n"
        b'\t{ id=10 name="Sword" tags={ "iron" "sharp" } 100={ label="rune" } }\n'
        b'\t{ id=20 name="Shield" }\n'
        b"}\n"
        b"matrix={ { 1 2 } { 3 4 } }\n"
        b"empty={ }\n"
    )
    save_path = _make_save(tmp_path, meta_bytes, state_bytes, name="lists.ck3")
    with Save.open(save_path) as save:
        assert save.raw("items", 0, "name") == "Sword"
        assert save.raw("items", 1, "id") == 20
        assert save.raw("items", 0, "tags", 1) == "sharp"
        assert save.raw("items", 0, 100, "label") == "rune"
        assert save.raw("items", 1) == Block([("id", 20), ("name", "Shield")])
        assert save.raw("matrix", 1, 0) == 3

        with pytest.raises(SavePathError) as oob:
            save.raw("items", 5, "name")
        assert "items" in str(oob.value)
        assert "items > 5 > name" in str(oob.value)

        with pytest.raises(SavePathError) as list_key:
            save.raw("items", 0, "tags", "bad")
        assert "tags" in str(list_key.value)

        with pytest.raises(SavePathError) as scalar_desc:
            save.raw("items", 0, "id", "sub")
        assert "id" in str(scalar_desc.value)

        with pytest.raises(SavePathError) as empty_int:
            save.raw("empty", 0)
        assert "empty" in str(empty_int.value)
        assert "'0'" in str(empty_int.value)


def test_raw_repeated_keys_and_raw_all(tmp_path: Path):
    meta_bytes = _load_fixture_lf("plain_1066_meta.txt")
    state_bytes = (
        b"claim=100\n"
        b"single=42\n"
        b"claim=200\n"
        b"section={ id=1 }\n"
        b"claim=300\n"
        b"section={ id=2 }\n"
        b'events={ { tag="a" tag="b" sub={ x=1 } sub={ x=2 } } }\n'
    )
    save_path = _make_save(tmp_path, meta_bytes, state_bytes, name="repeated_raw.ck3")

    with Save.open(save_path) as save:
        with pytest.raises(SavePathError) as exc_leaf:
            save.raw("claim")
        assert isinstance(exc_leaf.value, LookupError)
        leaf_msg = str(exc_leaf.value)
        assert "claim" in leaf_msg
        assert "3" in leaf_msg
        assert "raw_all()" in leaf_msg

        assert save.raw_all("claim") == [100, 200, 300]
        assert save.raw_all("single") == [42]
        assert save.raw_all("section") == [Block([("id", 1)]), Block([("id", 2)])]

        for fn in (save.raw, save.raw_all):
            with pytest.raises(SavePathError) as exc_mid:
                fn("section", "id")
            mid_msg = str(exc_mid.value)
            assert "section" in mid_msg
            assert "2" in mid_msg
            assert "raw_all()" in mid_msg

        assert save.raw_all("events", 0, "tag") == ["a", "b"]
        with pytest.raises(SavePathError) as exc_parsed_leaf:
            save.raw("events", 0, "tag")
        assert "2" in str(exc_parsed_leaf.value)
        assert "raw_all()" in str(exc_parsed_leaf.value)

        with pytest.raises(SavePathError) as exc_parsed_mid:
            save.raw("events", 0, "sub", "x")
        assert "2" in str(exc_parsed_mid.value)
        assert "raw_all()" in str(exc_parsed_mid.value)


def test_raw_missing_key_messages_and_suggestions(tmp_path: Path):
    meta_bytes = _load_fixture_lf("plain_1066_meta.txt")
    living_entries = [
        b"\t10001={ v=1 }\n",
        b"\t10002={ v=2 }\n",
        b"\t10003={ v=3 }\n",
        b"\t10004={ v=4 }\n",
        b"\t10005={ v=5 }\n",
        b"\t10006={ v=6 }\n",
        b"\t10007={ v=7 }\n",
        b"\t10008={ v=8 }\n",
        b"\t10009={ v=9 }\n",
        b"\t10010={ v=10 }\n",
        b"\t36884={ v=11 }\n",
        b"\t36886={ v=12 }\n",
    ]
    state_bytes = (
        b"playthrough_id=\"abc\"\n"
        b"date=1066.9.15\n"
        b"living={\n"
        + b"".join(living_entries)
        + b"}\n"
        b"dups={ alpha=1 alpha=2 alpha=3 beta=4 }\n"
        b"items={ { alpha=1 beta=2 } }\n"
        b"empty={ }\n"
    )
    save_path = _make_save(tmp_path, meta_bytes, state_bytes, name="suggestions.ck3")

    with Save.open(save_path) as save:
        # Missing intermediate key: exact single-line format, max 10 closest keys first.
        with pytest.raises(SavePathError) as exc_info:
            save.raw("living", "36885", "alive_data")
        assert isinstance(exc_info.value, LookupError)
        msg = str(exc_info.value)
        assert "\n" not in msg
        prefix = "no key '36885' at living (path: living > 36885 > alive_data); closest keys: "
        assert msg.startswith(prefix)
        suggested = msg[len(prefix) :].split(", ")
        assert len(suggested) == 10
        assert set(suggested[:2]) == {"36884", "36886"}

        # Missing top-level key mentions 'top level' and closest key first.
        with pytest.raises(SavePathError) as top_exc:
            save.raw("playthrough_idx", "sub")
        top_msg = str(top_exc.value)
        assert "\n" not in top_msg
        top_prefix = (
            "no key 'playthrough_idx' at top level "
            "(path: playthrough_idx > sub); closest keys: "
        )
        assert top_msg.startswith(top_prefix)
        top_suggested = top_msg[len(top_prefix) :].split(", ")
        assert top_suggested[0] == "playthrough_id"

        # Repeated keys at the level are deduplicated in suggestions.
        with pytest.raises(SavePathError) as dup_exc:
            save.raw("dups", "alph")
        dup_msg = str(dup_exc.value)
        dup_suggested = dup_msg.split("closest keys: ")[1].split(", ")
        assert dup_suggested == ["alpha", "beta"]

        # Missing key inside a parsed block (reached through a list).
        with pytest.raises(SavePathError) as parsed_exc:
            save.raw("items", 0, "alph")
        parsed_msg = str(parsed_exc.value)
        assert parsed_msg.startswith(
            "no key 'alph' at 0 (path: items > 0 > alph); closest keys: alpha"
        )

        # Missing key inside an empty block.
        with pytest.raises(SavePathError) as empty_exc:
            save.raw("empty", "missing")
        empty_msg = str(empty_exc.value)
        assert "\n" not in empty_msg
        assert "no key 'missing' at empty (path: empty > missing)" in empty_msg


def test_raw_empty_and_invalid_path_raise_type_error():
    with Save.open(FIXTURES / "plain_1066_save.txt") as save:
        for fn in (save.raw, save.raw_all, save.has, save.get):
            with pytest.raises(TypeError):
                fn()
            for bad_segment in (True, None, 1.5):
                with pytest.raises(TypeError):
                    fn(bad_segment)  # type: ignore[arg-type]


def test_has_and_get_behavior_and_format_error_propagation(tmp_path: Path):
    with Save.open(FIXTURES / "plain_1066_save.txt") as save:
        assert save.has("date") is True
        assert save.has("living", 90001, "alive_data", "gold", "value") is True
        assert save.has("living", "90001", "skill", 3) is True
        assert save.has("living", "90001", "skill", 99) is False
        assert save.has("living", "99999", "first_name") is False
        assert save.has("living", "90001", "first_name", "sub") is False

        assert save.get("living", 90001, "first_name") == "Aldric"
        assert save.get("living", "99999") is None
        assert save.get("living", "99999", default="unknown") == "unknown"
        assert save.get("living", "90001", "skill", 99, default=-1) == -1

    meta_bytes = _load_fixture_lf("plain_1066_meta.txt")
    dup_path = _make_save(
        tmp_path,
        meta_bytes,
        b"claim=1\nclaim=2\nsection={ id=1 }\nsection={ id=2 }\n",
        name="dup_get.ck3",
    )
    with Save.open(dup_path) as save:
        assert save.has("claim") is True
        with pytest.raises(SavePathError) as dup_get:
            save.get("claim", default="fallback")
        assert "raw_all()" in str(dup_get.value)
        assert save.has("section", "id") is False
        assert save.get("section", "id", default="fallback") == "fallback"

    corrupt_path = _make_save(
        tmp_path,
        meta_bytes,
        b"ok=1\nbroken={ a=1\n",
        name="corrupt_raw.ck3",
    )
    with Save.open(corrupt_path) as save:
        with pytest.raises(SaveFormatError):
            save.has("ok")
        with pytest.raises(SaveFormatError):
            save.get("ok", default=0)
        with pytest.raises(SaveFormatError):
            save.has("missing")
        with pytest.raises(SaveFormatError):
            save.get("missing", default=0)


def test_raw_on_zip_save(tmp_path: Path):
    meta_bytes = _load_fixture_lf("plain_1066_meta.txt")
    state_bytes = _load_fixture_lf("plain_1066_gamestate.txt")
    zip_path = tmp_path / "zip_raw.ck3"
    zip_path.write_bytes(
        _make_header(len(meta_bytes), kind="02")
        + meta_bytes
        + _build_zip({"gamestate": state_bytes})
    )

    with Save.open(zip_path) as save:
        assert save.compressed is True
        assert save.raw("date") == "1066.9.15"
        assert save.raw("speed") == 2
        assert save.raw("living", 90001, "alive_data", "gold", "value") == 142.5
        assert save.raw("living", "90001", "skill", 3) == 7
        assert save.raw("provinces", 3002, "holding", "type") == "city_holding"
        assert save.has("landed_titles", "landed_titles", "5001", "key") is True
        assert save.get("provinces", 9999, default="none") == "none"

    assert save._state is None
    assert save._index_cache == {}


def test_raw_indexes_only_blocks_on_path_spy(monkeypatch: pytest.MonkeyPatch):
    calls: list[tuple[int, int]] = []
    real_index_block = save_index.index_block

    def _spy(
        data: bytes, start: int = 0, end: int | None = None
    ) -> list[save_index.Entry]:
        resolved_end = len(data) if end is None else end
        calls.append((start, resolved_end))
        return real_index_block(data, start, end)

    monkeypatch.setattr(save_index, "index_block", _spy)

    with Save.open(FIXTURES / "plain_1066_save.txt") as save:
        assert save.raw("living", "90001", "alive_data", "gold", "value") == 142.5

        data = save._gamestate()
        top_span = (0, len(data))
        (living_entry,) = [e for e in save._index_cache[top_span] if e.key == "living"]
        living_span = (living_entry.start + 1, living_entry.end - 1)
        (c90001_entry,) = [e for e in save._index_cache[living_span] if e.key == "90001"]
        c90001_span = (c90001_entry.start + 1, c90001_entry.end - 1)
        (alive_entry,) = [e for e in save._index_cache[c90001_span] if e.key == "alive_data"]
        alive_span = (alive_entry.start + 1, alive_entry.end - 1)
        (gold_entry,) = [e for e in save._index_cache[alive_span] if e.key == "gold"]
        gold_span = (gold_entry.start + 1, gold_entry.end - 1)

        assert calls == [top_span, living_span, c90001_span, alive_span, gold_span]

        # Sibling blocks off the path were never indexed.
        for key in ("landed_titles", "dynasties"):
            (sibling,) = [e for e in save._index_cache[top_span] if e.key == key]
            assert (sibling.start + 1, sibling.end - 1) not in save._index_cache
        (c90002_entry,) = [e for e in save._index_cache[living_span] if e.key == "90002"]
        assert (c90002_entry.start + 1, c90002_entry.end - 1) not in save._index_cache

        # Repeated lookup uses the cache without indexing again.
        assert save.raw("living", 90001, "alive_data", "gold", "value") == 142.5
        assert len(calls) == 5

        # Reading a sibling block as the leaf parses it directly without indexing it.
        char_90002 = save.raw("living", "90002")
        assert isinstance(char_90002, Block)
        assert char_90002["first_name"] == "Solene"
        assert len(calls) == 5


def test_has_does_not_parse_values(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    meta_bytes = _load_fixture_lf("plain_1066_meta.txt")
    state_bytes = (
        b"living={\n"
        b'\t90001={ first_name="Aldric" }\n'
        b'\t90002={ first_name="Solene" }\n'
        b"}\n"
    )
    save_path = _make_save(tmp_path, meta_bytes, state_bytes, name="has_no_parse.ck3")

    def _fail_parse_value(*args: object, **kwargs: object) -> object:
        raise AssertionError("parse_value must not be called by Save.has()")

    monkeypatch.setattr("puppetking.save.parse_value", _fail_parse_value)

    with Save.open(save_path) as save:
        assert save.has("living") is True
        assert save.has("living", "90001") is True
        assert save.has("living", "99999") is False
        assert save.has("missing") is False
