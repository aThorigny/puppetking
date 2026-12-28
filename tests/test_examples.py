"""Offline checks for shipped example files."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from puppetking.mod_events import read_events, read_titles

UTF8_BOM = b"\xef\xbb\xbf"
REPO_ROOT = Path(__file__).resolve().parent.parent
RUN_EXAMPLES_DIR = REPO_ROOT / "examples" / "run"
ASSERT_ON_SAVE_SCRIPT = REPO_ROOT / "examples" / "assert_on_save.py"
SAVE_FIXTURES = Path(__file__).resolve().parent / "fixtures" / "saves"


def _load_fixture_lf(name: str) -> bytes:
    return (SAVE_FIXTURES / name).read_bytes().replace(b"\r\n", b"\n")


def _make_save(tmp_path: Path, state_bytes: bytes, *, name: str) -> Path:
    meta_bytes = _load_fixture_lf("plain_1066_meta.txt")
    header = f"SAV01005d8326f0{len(meta_bytes):08x}\n".encode("ascii")
    path = tmp_path / name
    path.write_bytes(header + meta_bytes + state_bytes)
    return path


def _run_assert_on_save(save_path: Path) -> subprocess.CompletedProcess[str]:
    src_dir = REPO_ROOT / "src"
    env = os.environ.copy()
    existing = env.get("PYTHONPATH")
    env["PYTHONPATH"] = str(src_dir) if not existing else f"{src_dir}{os.pathsep}{existing}"
    return subprocess.run(  # noqa: S603  fixed Python executable and shipped example script
        [sys.executable, str(ASSERT_ON_SAVE_SCRIPT), str(save_path)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_run_examples_start_with_utf8_bom() -> None:
    files = sorted(RUN_EXAMPLES_DIR.glob("*.txt"))
    assert files, f"No .txt files found in {RUN_EXAMPLES_DIR}"
    for path in files:
        header = path.read_bytes()[:3]
        assert header == UTF8_BOM, (
            f"{path.name} must start with UTF-8 BOM ({UTF8_BOM!r}), got {header!r}"
        )


def test_assert_on_save_passing_fixture(tmp_path: Path) -> None:
    save_path = _make_save(
        tmp_path,
        _load_fixture_lf("characters_1066_gamestate.txt"),
        name="passing.ck3",
    )
    result = _run_assert_on_save(save_path)

    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    assert "Save: passing.ck3" in result.stdout
    assert "Date: 1066.9.15" in result.stdout
    assert "Game version: 1.21.1.1" in result.stdout
    assert "Player: Duke Aldric" in result.stdout
    assert "Title: Duchy of Valmont" in result.stdout
    assert "Played character: Berengar (id=50001, alive=True, gold=215.5" in result.stdout
    assert "Traits: brave, compassionate, charming" in result.stdout
    assert "All checks passed." in result.stdout


def test_assert_on_save_failing_checks(tmp_path: Path) -> None:
    low_gold_state = (
        b"date=1066.9.15\n"
        b"played_character={\n"
        b"\tcharacter=50001\n"
        b"}\n"
        b'traits_lookup={ "brave" }\n'
        b"living={\n"
        b"\t50001={\n"
        b'\t\tfirst_name="Berengar"\n'
        b"\t\ttraits={ 0 }\n"
        b"\t\talive_data={\n"
        b"\t\t\tgold={ value=25.0 }\n"
        b"\t\t}\n"
        b"\t}\n"
        b"}\n"
    )
    save_path = _make_save(tmp_path, low_gold_state, name="low_gold.ck3")
    result = _run_assert_on_save(save_path)

    assert result.returncode == 1
    assert "Save: low_gold.ck3" in result.stdout
    assert "Played character: Berengar (id=50001, alive=True, gold=25.0" in result.stdout
    assert "All checks passed." not in result.stdout
    assert "1 of 2 checks failed:" in result.stderr
    assert "played character has at least 100 gold" in result.stderr


def test_assert_on_save_no_played_character() -> None:
    result = _run_assert_on_save(SAVE_FIXTURES / "plain_1066_save.txt")

    assert result.returncode == 1
    assert "Save: plain_1066_save.txt" in result.stdout
    assert "Date: 1066.9.15" in result.stdout
    assert "No played character in this save" in result.stderr


def test_compare_gold_example_reads_and_deletes_its_save(tmp_path: Path, monkeypatch) -> None:
    import runpy
    import types

    import puppetking

    # The example only needs the name of Game, and importing the real one needs Windows.
    monkeypatch.setitem(puppetking.__dict__, "Game", object)
    script = runpy.run_path(str(REPO_ROOT / "examples" / "compare_gold.py"))
    save_path = _make_save(
        tmp_path, _load_fixture_lf("characters_1066_gamestate.txt"), name="experiment_point.ck3"
    )
    game = types.SimpleNamespace(save=lambda name: save_path)
    assert script["read_player"](game)["gold"] == 215.5
    assert not save_path.exists()


def test_sample_mod_can_be_read_to_its_end():
    folder = REPO_ROOT / "examples" / "mod" / "pk_sample"
    found = read_events(folder)
    assert found.problems == [] and found.duplicates() == {}
    assert len(found.events) == 30 and all(event.usable for event in found.events)
    shown = [event for event in found.events if not event.hidden]
    assert set(read_titles(folder, shown)) == {event.id for event in shown}
    # The game ignores a localization file without this mark.
    for path in (*folder.rglob("*.yml"), *folder.rglob("events/*.txt")):
        assert path.read_bytes().startswith(UTF8_BOM), path.name
