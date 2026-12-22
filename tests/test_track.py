"""Offline tests for values followed over time, with a fake game writing small saves."""

from __future__ import annotations

import csv
import types
from pathlib import Path

import pytest
from save_files import write_save

from puppetking import dates, track
from puppetking.save_errors import SaveFormatError, SavePathError
from puppetking.track import TrackError, track_saves, track_values

STRESS = {"stress": ("character", "player", "stress")}
LIVING = """played_character={{ character={player} }}
living={{
	7={{ first_name="Odo" alive_data={{ gold={{ value={gold} }} stress={stress} }} }}
	8={{ first_name="Maud" alive_data={{ stress=99 }} }}
}}
"""
DEAD = """played_character={ character=8 }
living={ 8={ first_name="Maud" alive_data={ stress=99 } } }
dead_unprunable={ 7={ first_name="Odo" dead_data={ date=1066.10.1 } } }
"""


class FakeGame:
    """Writes a small save on the current date; stress grows by one a day."""

    def __init__(self, output: Path, date: str = "1066.9.15") -> None:
        self.output = output
        self.date = date
        self.start = date
        self.dies_after: int | None = None
        self.fail_at: int | None = None
        self.save_fails_at: int | None = None
        self.advances: list[int] = []
        self.saves: list[str] = []
        self.on_disk: list[int] = []
        self.guardian = types.SimpleNamespace(saves_dir=output / "save games")

    def advance(self, days: int) -> None:
        if self.fail_at is not None and len(self.advances) == self.fail_at:
            raise RuntimeError("the game stopped")
        self.advances.append(days)
        self.date = dates.add_days(self.date, days)

    def save(self, name: str) -> Path:
        self.saves.append(name)
        if self.save_fails_at is not None and len(self.saves) > self.save_fails_at:
            raise RuntimeError("save not written")
        self.output.mkdir(parents=True, exist_ok=True)
        day = dates.days_between(self.start, self.date)
        dead = self.dies_after is not None and day > self.dies_after
        state = DEAD if dead else LIVING.format(player=7, gold=100 + day / 2, stress=day)
        path = write_save(self.output / f"{name}.ck3", state, date=self.date)
        self.on_disk.append(len(list(self.output.glob("*.ck3"))))
        return path


@pytest.fixture
def game(tmp_path: Path) -> FakeGame:
    return FakeGame(tmp_path / "out")


def _follow(game: FakeGame, values=STRESS, **kwargs):
    said: list[str] = []
    result = track_values(game, values, printer=said.append, **kwargs)
    return result, said


def test_reads_the_start_each_step_and_the_exact_end(game: FakeGame):
    result, _ = _follow(game, days=75, every=30)
    assert game.advances == [30, 30, 15]
    assert result.dates == ["1066.9.15", "1066.10.15", "1066.11.14", "1066.11.29"]
    assert [p.day for p in result.points] == [0, 30, 60, 75]
    assert result["stress"] == [0, 30, 60, 75]
    assert len(result) == 4
    assert repr(result) == "Track(stress; 4 points, 1066.9.15 to 1066.11.29)"
    with pytest.raises(KeyError, match="names: stress"):
        result["gold"]


def test_saves_are_deleted_one_by_one(game: FakeGame):
    _follow(game, days=90, every=30)
    assert game.on_disk == [1, 1, 1, 1]
    assert list(game.output.glob("*.ck3")) == []


def test_keep_saves_leaves_them_with_their_date(game: FakeGame):
    _, said = _follow(game, days=30, every=30, keep_saves=True)
    assert sorted(p.name for p in game.output.glob("*.ck3")) == [
        "track_001_1066_9_15.ck3",
        "track_002_1066_10_15.ck3",
    ]
    assert "(kept)" in said[0]
    assert "the saves kept will use about" in said[1]


def test_existing_files_are_never_overwritten_or_deleted(game: FakeGame):
    game.output.mkdir()
    game.guardian.saves_dir.mkdir()
    mine = game.output / "track_001_1066_9_15.ck3"
    mine.write_bytes(b"mine")
    (game.guardian.saves_dir / "track_001_1066_9_15_2.ck3").write_bytes(b"x")
    _follow(game, days=1, every=1)
    assert game.saves[0] == "track_001_1066_9_15_3"
    assert mine.read_bytes() == b"mine"


def test_cost_is_said_before_the_first_save_and_measured_after(game: FakeGame, monkeypatch):
    clock = iter([0.0, 20.0, *range(100, 200)])
    monkeypatch.setattr(track.time, "monotonic", lambda: next(clock))
    _, said = _follow(game, days=360, every=30)
    assert said[0] == "track: 13 points over 360 days, one full save each (deleted once read)"
    assert said[1].startswith("track: the first point took 20 s (")
    assert "12 more: about 4 min, plus the time to advance the game" in said[1]


def test_too_many_points_is_refused_before_any_command(game: FakeGame):
    with pytest.raises(ValueError, match=r"366 full saves.*at least 4 days"):
        _follow(game, days=365, every=1)
    assert game.saves == []
    assert game.advances == []


def test_keep_saves_checks_the_disk_before_advancing(game: FakeGame, monkeypatch):
    usage = types.SimpleNamespace(free=10)
    monkeypatch.setattr(track.shutil, "disk_usage", lambda path: usage)
    with pytest.raises(TrackError, match="keep_saves=False"):
        _follow(game, days=60, keep_saves=True)
    assert game.advances == []


def test_player_is_the_character_of_the_first_point(game: FakeGame):
    game.dies_after = 40
    result, said = _follow(game, days=90, every=30)
    # The player is now Maud, whose stress is 99: Odo is still the one followed.
    assert result["stress"] == [0, 30, None, None]
    assert said[2:] == ["track: no value for stress on 1066.11.14"]


def test_a_value_missing_later_is_empty_but_not_at_the_start(game: FakeGame):
    path = ("living", 7, "alive_data", "stress")
    game.dies_after = 10
    result, _ = _follow(game, {"stress": path}, days=30)
    assert result["stress"] == [0, None]

    other = FakeGame(game.output)
    with pytest.raises(SavePathError) as caught:
        _follow(other, {"dread": ("living", 7, "alive_data", "dread")}, days=30)
    assert any("default=0" in note for note in caught.value.__notes__)
    assert other.advances == []
    assert list(other.output.glob("*.ck3")) == []


def test_only_single_values(game: FakeGame):
    with pytest.raises(TypeError, match="'traits' must be a single number"):
        _follow(game, {"traits": ("character", 7, "traits")}, days=30)
    assert game.advances == []


def test_csv_keeps_the_points_of_a_run_that_stops(game: FakeGame, tmp_path: Path):
    game.fail_at = 1
    target = tmp_path / "sub" / "stress.csv"
    values = {**STRESS, "gold": ("character", 7, "gold"), "alive": ("character", 7, "alive")}
    with pytest.raises(RuntimeError, match="stopped") as caught:
        _follow(game, values, days=90, csv=target)
    assert caught.value.__notes__ == [f"track: 2 of 4 points were read (they are in {target})"]
    assert target.read_bytes().startswith(b"\xef\xbb\xbf")
    with target.open(encoding="utf-8-sig", newline="") as stream:
        assert list(csv.reader(stream)) == [
            ["date", "day", "stress", "gold", "alive"],
            ["1066.9.15", "0", "0", "100.0", "true"],
            ["1066.10.15", "30", "30", "115.0", "true"],
        ]


def test_stopped_run_without_csv_says_how_to_keep_points(game: FakeGame):
    game.fail_at = 0
    with pytest.raises(RuntimeError) as caught:
        _follow(game, days=30)
    assert "pass csv=<file>" in caught.value.__notes__[0]


def test_unreadable_save_is_deleted_too(game: FakeGame, monkeypatch):
    def broken(name: str) -> Path:
        game.output.mkdir(exist_ok=True)
        path = game.output / f"{name}.ck3"
        path.write_bytes(b"not a save")
        return path

    monkeypatch.setattr(game, "save", broken)
    with pytest.raises(SaveFormatError):
        _follow(game, days=30)
    assert list(game.output.glob("*.ck3")) == []


def test_a_save_that_cannot_be_deleted_is_only_a_message(game: FakeGame, monkeypatch):
    def locked(self, missing_ok=False):
        raise PermissionError(13, "in use")

    monkeypatch.setattr(track.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(Path, "unlink", locked)
    result, said = _follow(game, days=1, every=1)
    assert len(result) == 2
    assert said[1] == "track: could not delete track_001_1066_9_15.ck3 (in use)"


@pytest.mark.parametrize(
    ("kwargs", "error"),
    [
        ({"days": 0}, ValueError),
        ({"days": 1.5}, TypeError),
        ({"days": True}, TypeError),
        ({"days": 10, "every": 0}, ValueError),
        ({"days": 10, "name": "a b"}, ValueError),
        ({"days": 10, "values": {"Date": ("x",)}}, ValueError),
        ({"days": 10, "values": {}}, ValueError),
    ],
)
def test_bad_arguments_send_nothing(game: FakeGame, kwargs, error):
    with pytest.raises(error):
        _follow(game, **kwargs)
    assert game.saves == []


def test_track_saves_sorts_by_date_and_exports(tmp_path: Path):
    paths = [
        write_save(tmp_path / "a.ck3", LIVING.format(player=8, gold=1, stress=5), date="1067.1.1"),
        write_save(tmp_path / "b.ck3", LIVING.format(player=7, gold=2, stress=3), date="1066.9.15"),
    ]
    result = track_saves(paths, STRESS)
    assert result.dates == ["1066.9.15", "1067.1.1"]
    assert result["stress"] == [3, 5]
    out = result.to_csv(tmp_path / "new" / "t.csv")
    assert out.read_text(encoding="utf-8-sig") == (
        "date,day,stress\n1066.9.15,0,3\n1067.1.1,108,5\n"
    )


def test_track_saves_refuses_one_path_no_save_and_equal_dates(tmp_path: Path):
    save = write_save(tmp_path / "a.ck3", LIVING.format(player=7, gold=1, stress=5))
    with pytest.raises(TypeError, match="list of paths"):
        track_saves(save, STRESS)
    with pytest.raises(ValueError, match="no save"):
        track_saves([], STRESS)
    with pytest.raises(TrackError, match="not after"):
        track_saves([save, save], STRESS)


def test_a_save_that_fails_says_which_file_may_be_left(game: FakeGame):
    game.save_fails_at = 1
    with pytest.raises(RuntimeError, match="save not written") as caught:
        _follow(game, days=60, every=30)
    notes = "\n".join(caught.value.__notes__)
    assert "1 of 3 points were read" in notes
    assert "track_002_1066_10_15.ck3 may be left" in notes
    assert list(game.output.glob("*.ck3")) == []


def test_a_stopped_advance_leaves_no_note_about_a_save(game: FakeGame):
    game.fail_at = 1
    with pytest.raises(RuntimeError, match="stopped") as caught:
        _follow(game, days=60, every=30)
    assert not any("may be left" in note for note in caught.value.__notes__)
