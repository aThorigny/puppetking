"""End-to-end tests against the real game (issue #29).

Skipped unless ``--run-game`` is passed; never run in CI. Run them on a throwaway,
non-Ironman save only::

    python -m pytest tests/test_game_live.py --run-game --ck3-save NAME -v

They use the ``game`` fixture of the package's pytest plugin, so they check the plugin
in the real game too: the game is launched once and the tests run in file order on the
same session, each one picking up the game where the previous one left it. The last
test closes the game and checks what the session left behind.

Everything lands in the ``--ck3-output`` folder: saves, ``pilot_log.txt``,
``captures/`` and ``live-facts-<timestamp>.json`` (the versions and timings to copy
into ``docs/measured-facts.md``).
"""

from __future__ import annotations

import hashlib
import json
import platform
import re
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from puppetking import Game, Guardian, find_exe, save_date
from puppetking.game import launch_user_dir
from puppetking.dates import add_days, to_days
from puppetking.keys import user32

pytestmark = pytest.mark.game

# Command with a known reply that keeps the game paused and the AI off: CK3 answers
# "console_success: Game ticked 1 days." in debug.log.
TICK = "tick_day 1"
# Sample effect file shipped in examples/run/ (#49): gives 100 gold to the played
# character. Copy it to <CK3 user directory>\run\ before the run.
RUN_FILE = "puppetking_sample.txt"


# --- helpers -------------------------------------------------------------------------


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _fingerprint(path: Path, hashed: bool) -> str | None:
    if not path.exists():
        return None
    if hashed:
        return _sha256(path)
    st = path.stat()
    return f"{st.st_size}:{st.st_mtime_ns}"


def _player_files(user_dir: Path, loaded_save: Path) -> tuple[dict[Path, str | None], set[Path]]:
    """Fingerprint every player file the session could touch.

    Files the guardian backs up (root files, autosaves, the loaded save) get a SHA-256
    of their content: the guardian copies them back, so only the content must match.
    Every other save must not be touched at all, so size and mtime are enough.
    Returns the fingerprints and the set of hashed files.
    """
    hashed = set(Guardian(user_dir, user_dir).files_to_copy(loaded_save=loaded_save))
    paths = set(hashed)
    saves_dir = user_dir / "save games"
    if saves_dir.is_dir():
        paths.update(entry for entry in saves_dir.iterdir() if entry.is_file())
    return {path: _fingerprint(path, path in hashed) for path in paths}, hashed


def _ck3_version() -> str:
    """Version shown by the launcher, read from ``launcher/launcher-settings.json``."""
    settings = find_exe().parent.parent / "launcher" / "launcher-settings.json"
    try:
        data = json.loads(settings.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return "unknown"
    return str(data.get("rawVersion") or data.get("version") or "unknown")


def _console_lines(game: Game, command: str) -> list[int]:
    """Indexes of the ``Running console command: <command>`` lines in ``debug.log``."""
    rx = re.compile(r"Running console command: " + re.escape(command) + r"\s*$")
    game.debug_log.read()
    return [i for i, line in enumerate(game.debug_log.lines) if rx.search(line)]


class Session:
    """The running game plus what the module needs to check after it closes."""

    def __init__(
        self,
        game: Game,
        run_dir: Path,
        user_dir: Path,
        player_files: tuple[dict[Path, str | None], set[Path]],
        foreground: int,
        facts: dict[str, Any],
    ):
        self.game = game
        self.run_dir = run_dir
        self.user_dir = user_dir
        self.before, self.hashed = player_files
        self.foreground = foreground
        self.facts = facts
        self.saves: list[Path] = []

    def timed(self, key: str, start: float) -> None:
        self.facts.setdefault("timings_s", {})[key] = round(time.monotonic() - start, 1)


@pytest.fixture(scope="module")
def session(
    request: pytest.FixtureRequest,
    ck3_save: str,
    ck3_user_dir: Path | None,
    ck3_options: tuple[str, ...],
) -> Iterator[Session]:
    """Fingerprint the player files, then launch the game through the plugin fixture."""
    user_dir, _ = launch_user_dir(ck3_user_dir, ck3_options)
    loaded_save = user_dir / "save games" / f"{ck3_save}.ck3"
    player_files = _player_files(user_dir, loaded_save)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    facts: dict[str, Any] = {
        "ck3_version": _ck3_version(),
        "windows": f"{platform.system()} {platform.release()} (build {platform.version()})",
        "python": platform.python_version(),
        "save": ck3_save,
        "save_date": save_date(loaded_save) if loaded_save.is_file() else None,
        "started": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    foreground = user32.GetForegroundWindow()
    start = time.monotonic()
    game: Game = request.getfixturevalue("game")  # launched once for the whole session
    sess = Session(game, game.output, user_dir, player_files, foreground, facts)
    sess.timed("launch", start)
    try:
        yield sess
    finally:
        game.close()  # idempotent: already done by the last test when it ran
        game.output.mkdir(parents=True, exist_ok=True)
        (game.output / f"live-facts-{stamp}.json").write_text(
            json.dumps(sess.facts, indent=2, default=str), encoding="utf-8"
        )


# --- tests, in the order they run ----------------------------------------------------


def test_launch(session: Session) -> None:
    game = session.game
    assert game.process.poll() is None
    assert game.hwnd
    assert game.screen is not None
    assert game.mouse is not None
    assert game.date == session.facts["save_date"]
    # Focus went back to the window that had it before the launch.
    session.facts["foreground_after_launch"] = user32.GetForegroundWindow() == session.foreground
    assert session.facts["foreground_after_launch"], "the game kept the focus after launch"


def test_run_and_response(session: Session) -> None:
    game = session.game
    assert game.date is not None
    expected = add_days(game.date, 1)
    start = time.monotonic()
    game.advance(1)  # game.run("tick_day 1"), plus date tracking
    session.timed("run_first", start)
    assert game.history[-1][1] == TICK
    assert game.date == expected
    reply = game.response(TICK)
    session.facts["reply_tick_day"] = reply
    assert reply == "Game ticked 1 days."


def test_same_command_twice(session: Session) -> None:
    """A repeated command is confirmed through debug.log and runs again."""
    game = session.game
    assert _console_lines(game, TICK), "the previous test must run first"
    start = time.monotonic()
    game.advance(1)
    session.timed("run_repeated", start)
    sent = [entry[1] for entry in game.history if not entry.probe]  # skip separators and probes
    assert sent[-2:] == [TICK, TICK]
    lines = _console_lines(game, TICK)
    assert len(lines) == 2
    reply = game.response(TICK)
    session.facts["reply_repeated_tick_day"] = reply
    assert reply == "Game ticked 1 days."


def test_advance(session: Session) -> None:
    game = session.game
    assert game.date is not None
    expected = add_days(game.date, 3)
    game.advance(3)
    assert game.date == expected


def test_advance_to(session: Session) -> None:
    game = session.game
    assert game.date is not None
    target = add_days(game.date, 30)
    start = time.monotonic()
    game.advance_to(target)
    session.timed("advance_to_30_days", start)
    assert game.date == target


def test_save_checks_date(session: Session) -> None:
    game = session.game
    expected = game.date
    assert expected is not None
    start = time.monotonic()
    saved = game.save("pk_live_after_advance")
    session.timed("save", start)
    session.saves.append(saved)
    assert saved.is_file()
    assert saved.parent == session.run_dir.resolve()
    written = save_date(saved)
    assert written is not None
    assert to_days(written) == to_days(expected)
    session.facts["save_meta_date"] = written


def test_long_advance_then_save(session: Session) -> None:
    game = session.game
    assert game.date is not None
    expected_long = add_days(game.date, 300)
    start = time.monotonic()
    game.advance(300)
    session.timed("advance_300_days", start)
    assert game.date == expected_long
    saved_long = game.save("pk_live_after_advance_300")
    session.saves.append(saved_long)
    assert saved_long.is_file()
    assert saved_long.parent == session.run_dir.resolve()
    written_long = save_date(saved_long)
    assert written_long is not None
    assert to_days(written_long) == to_days(expected_long)
    assert game.date == written_long

    expected_short = add_days(game.date, 10)
    game.advance(10)
    assert game.date == expected_short
    saved_short = game.save("pk_live_after_advance_10")
    session.saves.append(saved_short)
    assert saved_short.is_file()
    assert saved_short.parent == session.run_dir.resolve()
    written_short = save_date(saved_short)
    assert written_short is not None
    assert to_days(written_short) == to_days(expected_short)
    assert game.date == written_short


def test_shortcut_zoom_out(session: Session) -> None:
    game = session.game
    game.shortcut("zoom_out")
    time.sleep(1)
    assert game.process.poll() is None


def test_capture_and_ocr(session: Session) -> None:
    screen = session.game.screen
    assert screen is not None
    image = screen.capture()
    width, height = image.size
    assert width > 0 and height > 0
    session.facts["capture_size"] = [width, height]
    captures = session.run_dir / "captures"
    captures.mkdir(parents=True, exist_ok=True)
    image.save(captures / "live_capture.png")
    lines = screen.read(image=image)
    session.facts["ocr_lines_read"] = len(lines)
    session.facts["ocr_sample"] = lines[:10]
    assert lines, "OCR read no text on the game window"


def test_run_file_effect(session: Session) -> None:
    """The sample run/ file from #49: its effect is checked by eye on two captures."""
    run_file = session.user_dir / "run" / RUN_FILE
    if not run_file.is_file():
        pytest.skip(f"copy examples/run/{RUN_FILE} to {run_file.parent} first")
    game = session.game
    screen = game.screen
    assert screen is not None
    captures = session.run_dir / "captures"
    captures.mkdir(parents=True, exist_ok=True)
    screen.capture().save(captures / "before_run_file.png")
    session.saves.append(game.save("pk_live_before_run_file"))
    command = f"run {RUN_FILE}"
    game.run(command)
    reply = game.response(command)
    session.facts["reply_run_file"] = reply
    time.sleep(1)
    screen.capture().save(captures / "after_run_file.png")
    session.saves.append(game.save("pk_live_after_run_file"))
    assert game.process.poll() is None


def test_close_and_leave_no_trace(session: Session) -> None:
    game = session.game
    start = time.monotonic()
    report = game.close()
    session.timed("close", start)
    session.facts["report"] = {
        "restored": report.restored,
        "moved": [p.name for p in report.moved],
        "anomalies": report.anomalies,
    }
    assert report.anomalies == []
    # The guardian backup is deleted after a clean restore.
    assert not (session.run_dir / "_guardian_backup").exists()
    # Every save written by the session is in the output folder, none in 'save games'.
    for saved in session.saves:
        assert saved.is_file()
        assert not (session.user_dir / "save games" / saved.name).exists()
    session.facts["foreground_after_close"] = user32.GetForegroundWindow() == session.foreground
    # No player file changed or disappeared.
    changed = sorted(
        path.name
        for path, fingerprint in session.before.items()
        if _fingerprint(path, path in session.hashed) != fingerprint
    )
    assert changed == []
