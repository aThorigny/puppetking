"""The ``clean`` and ``unpack`` commands."""

from __future__ import annotations

import argparse
import io

import pytest

from puppetking import cleanup_cli, output_files
from puppetking.output_files import OutputFile, append_entry


@pytest.fixture
def out(tmp_path, monkeypatch):
    monkeypatch.setattr(output_files.status, "_process_start", lambda pid: None)
    monkeypatch.setattr(output_files, "_access_denied", lambda pid: False)
    folder = tmp_path / "out"
    folder.mkdir()
    for day in (1, 2):
        path = folder / f"s{day}.ck3"
        path.write_bytes(b"SAV0100" + b"0" * 16 + b"\n" + b"text " * 500)
        st = path.lstat()
        append_entry(
            folder,
            OutputFile(
                path=path.name,
                kind="save",
                size=st.st_size,
                mtime_ns=st.st_mtime_ns,
                run=f"2026120{day}-100000-7",
                at=f"2026-12-0{day}T10:00:00+01:00",
                pid=99999999,
                pid_started=1.0,
                host=output_files._host(),
            ),
        )
    return folder


def _cli(*argv) -> tuple[int, str, str]:
    parser = argparse.ArgumentParser()
    cleanup_cli.add_commands(parser.add_subparsers(dest="command"))
    stdout, stderr = io.StringIO(), io.StringIO()
    code = cleanup_cli.run_command(parser.parse_args([str(a) for a in argv]), stdout, stderr)
    return code, stdout.getvalue(), stderr.getvalue()


def test_dry_run_by_default(out):
    code, text, _ = _cli("clean", out, "--max-runs", 1)
    assert code == 0
    assert "would delete: 1 file(s), 2 KB" in text
    assert "s1.ck3 (2 KB): older than the last 1 run(s)" in text
    assert "nothing was changed: add --apply to do it" in text
    assert (out / "s1.ck3").exists()


def test_apply(out):
    code, text, _ = _cli("clean", out, "--max-runs", 1, "--apply")
    assert code == 0
    assert "deleted: 1 file(s)" in text and "freed: 2 KB" in text
    assert not (out / "s1.ck3").exists()


def test_inventory_without_a_limit(out):
    (out / "mine.ck3").write_bytes(b"mine")
    code, text, _ = _cli("clean", out)
    assert code == 0
    assert "not recorded by Puppet King, never touched: 1 file(s)" in text
    assert "no limit given" in text
    code, _, err = _cli("clean", out, "--apply")
    assert code == 1 and "nothing to do" in err


def test_nothing_to_clean(out):
    assert "nothing to clean" in _cli("clean", out, "--max-runs", 5)[1]


def test_size_limit_and_compression(out):
    code, text, _ = _cli("clean", out, "--compress", "--max-size", "1KB")
    assert code == 0
    assert "would compress: 1 file(s)" in text
    assert "would then delete, oldest first, unless compressing frees enough" in text
    assert "over the size limit" in text


def test_blocked(out):
    (out / "_guardian_backup").mkdir()
    (out / "_guardian_backup" / "snapshot.json").write_text("{}", encoding="utf-8")
    code, text, _ = _cli("clean", out, "--max-runs", 1)
    assert code == 1 and "nothing can be cleaned: a game session" in text
    code, text, _ = _cli("clean", out, "--max-runs", 1, "--apply")
    assert code == 1 and "stopped: a game session" in text
    assert (out / "s1.ck3").exists()


@pytest.mark.parametrize("option", [("--max-runs", 0), ("--max-size", "big")])
def test_invalid_limits(out, option):
    code, _, err = _cli("clean", out, *option)
    assert code == 1 and err.startswith("error: ")


def test_missing_folder(tmp_path):
    assert _cli("clean", tmp_path / "absent")[0] == 1


def test_compress_then_unpack(out):
    before = (out / "s1.ck3").read_bytes()
    code, text, _ = _cli("clean", out, "--compress", "--apply")
    assert code == 0 and "compressed: 1 file(s)" in text
    archive = out / "s1_20261201-100000-7.ck3.gz"
    code, text, _ = _cli("unpack", archive, "--output", out / "back.ck3")
    assert code == 0 and "back.ck3" in text
    assert (out / "back.ck3").read_bytes() == before
    code, _, err = _cli("unpack", archive, "--output", out / "back.ck3")
    assert code == 1 and "error: " in err
