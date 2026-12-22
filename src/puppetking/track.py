"""Follow values over time by reading one save per step.

Puppet King has no other way to read exact values than a save, so following a value
costs one save per point: writing it, reading it, then deleting it. Keep the number
of points small::

    from puppetking import Game, track_values

    with Game.launch("MySave", output="results") as game:
        track = track_values(
            game,
            {"stress": ("character", "player", "stress")},
            days=360,
            every=30,
            csv="results/stress.csv",
        )
    track.to_svg("results/stress.svg")

:func:`track_saves` builds the same table from saves that already exist, without the
game. This module imports no Windows-only module.
"""

from __future__ import annotations

import csv as csv_module
import math
import os
import re
import shutil
import time
from collections.abc import Callable, Iterable, Mapping
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, TextIO

from . import dates
from .estimate import _csv_cell, format_duration
from .save import Save
from .save_errors import SavePathError
from .save_values import ValueSource, _compile, _Reader, _ValueReader
from .status import print_line

if TYPE_CHECKING:
    from .game import Game

__all__ = ["Track", "TrackError", "TrackPoint", "track_saves", "track_values"]

TrackedValue = int | float | bool | str | None

MAX_POINTS = 100
"""Default limit on the number of saves written by one :func:`track_values` call."""

_CSV_FIXED = ("date", "day")
_DISK_MARGIN = 1.2


class TrackError(RuntimeError):
    """Raised when values cannot be followed: no date in a save, or not enough disk space."""


@dataclass(frozen=True, slots=True)
class TrackPoint:
    """Values read on one in-game date; ``day`` counts from the first point."""

    date: str
    day: int
    values: Mapping[str, TrackedValue]


class Track:
    """Values followed over time, in date order."""

    def __init__(self, names: Iterable[str], points: Iterable[TrackPoint] = ()) -> None:
        self.names: tuple[str, ...] = tuple(names)
        self.points: list[TrackPoint] = list(points)

    @property
    def dates(self) -> list[str]:
        """In-game date of each point."""
        return [point.date for point in self.points]

    def __getitem__(self, name: str) -> list[TrackedValue]:
        """Values of ``name`` at each point, ``None`` where the save had no value."""
        if name not in self.names:
            raise KeyError(f"{name!r} is not followed; names: {', '.join(self.names)}")
        return [point.values[name] for point in self.points]

    def __len__(self) -> int:
        return len(self.points)

    def __repr__(self) -> str:
        span = f", {self.points[0].date} to {self.points[-1].date}" if self.points else ""
        return f"Track({', '.join(self.names)}; {len(self.points)} points{span})"

    def to_csv(self, path: str | os.PathLike[str]) -> Path:
        """Write a UTF-8 CSV file with the columns ``date``, ``day``, then one per value."""
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = _CsvRows(stream, self.names)
            for point in self.points:
                writer.add(point)
        return target

    def to_svg(
        self,
        path: str | os.PathLike[str],
        names: Iterable[str] | None = None,
        *,
        title: str | None = None,
    ) -> Path:
        """Write an SVG line chart with one panel per value and return its path.

        ``names`` selects and orders the panels (default: every value holding numbers).
        See :func:`puppetking.track_chart.render_svg`.
        """
        from .track_chart import render_svg

        text = render_svg(self, names, title)
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="\n")
        return target


class _CsvRows:
    """Write points as CSV rows, each one flushed so that a stopped run keeps them."""

    def __init__(self, stream: TextIO, names: tuple[str, ...]) -> None:
        self._stream = stream
        self._names = names
        self._writer = csv_module.writer(stream, lineterminator="\n")
        self._writer.writerow((*_CSV_FIXED, *names))
        stream.flush()

    def add(self, point: TrackPoint) -> None:
        cells = [_csv_cell(point.values[name]) for name in self._names]
        self._writer.writerow((point.date, point.day, *cells))
        self._stream.flush()


class _Follower:
    """Read the points of one track, from its first save to its last."""

    def __init__(
        self, values: Mapping[str, ValueSource], printer: Callable[[str], None] = print_line
    ) -> None:
        self._readers = _compile(values)
        for reader in self._readers:
            if reader.name.lower() in _CSV_FIXED:
                raise ValueError(f"{reader.name!r} is the name of a CSV column: choose another")
        self._printer = printer
        self._player_id: int | None = None
        self._first_day: int | None = None
        self._lost: set[str] = set()
        self.track = Track(reader.name for reader in self._readers)

    def read(self, path: Path) -> TrackPoint:
        """Read one save and add its point to the track."""
        with Save.open(path) as save:
            date = save.meta.date
            if date is None:
                raise TrackError(f"{path.name} has no date in its metadata")
            day = dates.to_days(date)
            first = self._first_day is None
            if first:
                if any(reader.uses_player for reader in self._readers):
                    self._player_id = save.player_id
            elif day <= dates.to_days(self.track.points[-1].date):
                raise TrackError(
                    f"{path.name} is dated {date}, not after {self.track.points[-1].date}"
                )
            source = _ValueReader(save, self._player_id)
            values = {
                reader.name: self._read_value(source, reader, date, first=first)
                for reader in self._readers
            }
        if self._first_day is None:
            self._first_day = day
        point = TrackPoint(date, day - self._first_day, values)
        self.track.points.append(point)
        return point

    def _read_value(
        self, source: _ValueReader, reader: _Reader, date: str, *, first: bool
    ) -> TrackedValue:
        try:
            value = source.read(reader)
        except SavePathError as exc:
            if first:
                # A wrong path must stop the run now, not after a long empty series.
                exc.add_note(
                    "if the game leaves this key out at its default value, use a function: "
                    "lambda save: save.get(<path>, default=0)"
                )
                raise
            value = None
        if value is None and not first and reader.name not in self._lost:
            self._lost.add(reader.name)
            self._printer(f"track: no value for {reader.name} on {date}")
        if value is not None and not isinstance(value, (bool, int, float, str)):
            raise TypeError(
                f"value {reader.name!r} must be a single number, text or boolean to be "
                f"followed, got {type(value).__name__}"
            )
        return value


def track_saves(
    saves: Iterable[str | os.PathLike[str]], values: Mapping[str, ValueSource]
) -> Track:
    """Build a :class:`Track` from existing saves, sorted by their in-game date.

    ``values`` is written as for :func:`~puppetking.save_values.read_values`, and each
    value must be a single number, text, boolean, or ``None``. ``"player"`` means the
    character played in the earliest save, followed in all the others. A value missing
    from the earliest save raises :class:`SavePathError`; missing later, it is ``None``.
    Raises :class:`TrackError` when a save has no date or two saves have the same one.
    """
    follower = _Follower(values)
    if isinstance(saves, (str, os.PathLike)):
        raise TypeError("saves must be a list of paths, not a single path")
    dated: list[tuple[int, Path]] = []
    for item in saves:
        path = Path(item)
        with Save.open(path) as save:
            if save.meta.date is None:
                raise TrackError(f"{path.name} has no date in its metadata")
            dated.append((dates.to_days(save.meta.date), path))
    if not dated:
        raise ValueError("no save to read")
    for _, path in sorted(dated, key=lambda entry: entry[0]):
        follower.read(path)
    return follower.track


def _check_days(name: str, value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be a whole number of days, got {type(value).__name__}")
    if value < 1:
        raise ValueError(f"{name} must be at least 1")
    return value


def _free_save_name(game: Game, base: str) -> str:
    """A save name that no file in the output folder or the game's folder already has."""
    folders = [Path(game.output)]
    saves_dir = getattr(getattr(game, "guardian", None), "saves_dir", None)
    if saves_dir is not None:
        folders.append(Path(saves_dir))
    name, attempt = base, 1
    while any((folder / f"{name}.ck3").exists() for folder in folders):
        attempt += 1
        name = f"{base}_{attempt}"
    return name


def _delete(path: Path, printer: Callable[[str], None]) -> None:
    for attempt in range(5):
        try:
            path.unlink(missing_ok=True)
            return
        except OSError as exc:  # an antivirus can hold the file for a moment
            if attempt == 4:
                printer(f"track: could not delete {path.name} ({exc.strerror or exc})")
            else:
                time.sleep(0.5)


def _megabytes(size: float) -> str:
    return f"{size / 1e9:.1f} GB" if size >= 1e9 else f"{size / 1e6:.0f} MB"


def _announce_cost(
    game: Game, remaining: int, size: int, seconds: float, *, keep_saves: bool
) -> str:
    """Say what the remaining points cost, from the first one; refuse a disk too small."""
    message = (
        f"track: the first point took {format_duration(seconds)} ({_megabytes(size)} save); "
        f"{remaining} more: about {format_duration(remaining * seconds)}, "
        "plus the time to advance the game"
    )
    if keep_saves:
        needed = remaining * size
        free = shutil.disk_usage(game.output).free
        if free < needed * _DISK_MARGIN:
            raise TrackError(
                f"keep_saves needs about {_megabytes(needed)} more in {game.output}, and only "
                f"{_megabytes(free)} is free: use a larger 'every', or keep_saves=False"
            )
        message += f"; the saves kept will use about {_megabytes(needed + size)}"
    return message


def track_values(
    game: Game,
    values: Mapping[str, ValueSource],
    *,
    days: int,
    every: int = 30,
    csv: str | os.PathLike[str] | None = None,
    keep_saves: bool = False,
    name: str = "track",
    max_points: int = MAX_POINTS,
    printer: Callable[[str], None] | None = None,
) -> Track:
    """Advance the game ``days`` days and read ``values`` every ``every`` days.

    The first point is read before any advance and the last one after exactly ``days``
    days. **Each point writes a full save** (167 to 336 MB measured on CK3 1.21.1.1),
    reads it, and deletes it, so that at most one is on disk at a time;
    ``keep_saves=True`` leaves them in ``game.output``. The number of saves is printed
    before the first one; the time and size of the first point, and an estimate for the
    others, once it is read. Later saves are larger, so the estimate is a lower bound.

    ``values`` is written as for :func:`~puppetking.save_values.read_values`, and each
    value must be a single number, text, boolean, or ``None``. ``"player"`` means the
    character played at the first point and stays the same one afterwards, even if that
    character dies. A value missing at the first point raises :class:`SavePathError`
    before any advance; missing later, it is recorded as ``None``.

    With ``csv``, every point is written to that file (replaced if it exists) as soon as
    it is read, so a run that stops half-way keeps its points. A save that the game was
    still writing when the run stopped is not deleted: the error says its name.

    More than ``max_points`` points raises ``ValueError`` before anything is sent to the
    game. ``printer`` receives the messages (default: print them).
    """
    days = _check_days("days", days)
    every = _check_days("every", every)
    if not re.fullmatch(r"[A-Za-z0-9_\-]+", name):
        raise ValueError("name must contain only letters, digits, _ and -")
    say = printer if printer is not None else print_line
    follower = _Follower(values, say)
    count = 1 + math.ceil(days / every)
    if count > max_points:
        raise ValueError(
            f"{count} points means writing and reading {count} full saves, more than "
            f"max_points={max_points}: use a larger 'every' (at least "
            f"{math.ceil(days / max(1, max_points - 1))} days), or raise max_points"
        )

    track = follower.track
    say(
        f"track: {count} points over {days} days, one full save each "
        f"({'kept' if keep_saves else 'deleted once read'})"
    )
    with ExitStack() as stack:
        rows: _CsvRows | None = None
        if csv is not None:
            target = Path(csv)
            target.parent.mkdir(parents=True, exist_ok=True)
            stream = stack.enter_context(target.open("w", encoding="utf-8-sig", newline=""))
            rows = _CsvRows(stream, track.names)
        writing: str | None = None
        try:
            for index in range(count):
                if index:
                    game.advance(min(every, days - (index - 1) * every))
                started = time.monotonic()
                writing = _point_name(game, f"{name}_{index + 1:03d}")
                saved = Path(game.save(writing))
                writing = None
                try:
                    size = saved.stat().st_size
                    point = follower.read(saved)
                finally:
                    if not keep_saves:
                        _delete(saved, say)
                if rows is not None:
                    rows.add(point)
                if index == 0 and count > 1:
                    seconds = time.monotonic() - started
                    say(_announce_cost(game, count - 1, size, seconds, keep_saves=keep_saves))
        except BaseException as exc:
            if track.points:
                where = f"they are in {csv}" if csv is not None else "pass csv=<file> to keep them"
                exc.add_note(f"track: {len(track)} of {count} points were read ({where})")
            if writing is not None:
                # Game.save stopped before handing the file over: it is not deleted here.
                exc.add_note(
                    f"track: the save {writing}.ck3 may be left in the game's save folder "
                    f"(moved to {game.output} when the game closes): delete it by hand"
                )
            raise
    return track


def _point_name(game: Game, base: str) -> str:
    if game.date:
        base = f"{base}_{game.date.replace('.', '_')}"
    return _free_save_name(game, base)
