"""Draw a :class:`~puppetking.track.Track` as an SVG line chart, without any dependency.

Each value has its own panel and its own scale; all panels share the date axis. The
file opens in any browser, follows its light or dark mode, and shows the date and the
value of a point when the mouse rests on it.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Iterator
from typing import TYPE_CHECKING
from xml.sax.saxutils import escape

from . import dates

if TYPE_CHECKING:
    from .track import Track, TrackPoint

__all__ = ["render_svg"]

_WIDTH = 760
_LEFT = 72
_RIGHT = 88
_PLOT_HEIGHT = 110
_PANEL_HEIGHT = 162
_AXIS_HEIGHT = 34
_MAX_DATE_TICKS = 7
_MAX_MARKED_POINTS = 40

_STYLE = """\
text { font: 12px system-ui, "Segoe UI", sans-serif; fill: #68575c; }
.title { font-size: 16px; font-weight: 600; fill: #22161a; }
.name { font-size: 13px; font-weight: 600; fill: #22161a; }
.last { font-weight: 600; fill: #22161a; }
.back { fill: #ffffff; }
.grid { stroke: #ddd2d5; stroke-width: 1; }
.line { fill: none; stroke: #7a1424; stroke-width: 2; stroke-linejoin: round;
  stroke-linecap: round; }
.dot { fill: #7a1424; stroke: #ffffff; stroke-width: 2; }
.hit { fill: transparent; }
@media (prefers-color-scheme: dark) {
  text { fill: #bba9ae; }
  .title, .name, .last { fill: #f3eaec; }
  .back { fill: #1b1215; }
  .grid { stroke: #44333a; }
  .line { stroke: #e3b53b; }
  .dot { fill: #e3b53b; stroke: #1b1215; }
}
"""


def _number(value: object) -> float | None:
    """The value as a drawable number, or ``None``."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _text(value: float) -> str:
    text = f"{value:,.2f}".rstrip("0").rstrip(".")
    return "0" if text == "-0" else text


def _value_ticks(low: float, high: float) -> list[float]:
    """Two to five round values covering ``low`` to ``high``."""
    if low >= 0 and low <= high / 2:
        low = 0.0  # the usual case for amounts: show the distance to zero
    if low == high:
        margin = max(1.0, abs(low) * 0.1)
        low, high = low - margin, high + margin
    rough = (high - low) / 3
    unit = 10.0 ** math.floor(math.log10(rough))
    step = next(unit * factor for factor in (1, 2, 5, 10) if unit * factor >= rough)
    first, last = math.floor(low / step), math.ceil(high / step)
    return [index * step for index in range(first, last + 1)]


def _month_starts(first: int, last: int, step: int) -> Iterator[tuple[int, str]]:
    """First day of every ``step``-th month from ``first`` to ``last``."""
    year, month, _ = dates.parse(dates.from_days(first))
    index = year * 12 + month - 1
    index += -index % step
    while True:
        year, month0 = divmod(index, 12)
        day = dates.to_days(f"{year}.{month0 + 1}.1")
        if day > last:
            return
        if day >= first:
            yield day, str(year) if step >= 12 else f"{year}.{month0 + 1}"
        index += step


def _date_ticks(first: int, last: int) -> list[tuple[int, str]]:
    """At most seven dates, on round months or years when the period is long enough."""
    for step in (1, 2, 5, 10):
        if (last - first) // step < _MAX_DATE_TICKS:
            return [(day, dates.from_days(day)) for day in range(first, last + 1, step)]
    for step in (1, 2, 3, 6, 12, 24, 60, 120, 240, 600, 1200):
        if (last - first) // (step * 30) <= 2 * _MAX_DATE_TICKS:
            ticks = list(_month_starts(first, last, step))
            if len(ticks) <= _MAX_DATE_TICKS:
                return ticks
    return [(first, dates.from_days(first)), (last, dates.from_days(last))]


def _chart_names(track: Track, names: Iterable[str] | None) -> list[str]:
    """Names to draw: those asked for, or every one holding numbers."""
    if isinstance(names, str):
        raise TypeError("names must be a list of names, not a single text")
    wanted = list(track.names if names is None else names)
    drawable = []
    for name in wanted:
        column = track[name]
        if any(_number(value) is not None for value in column):
            drawable.append(name)
        elif names is not None:
            raise ValueError(f"{name!r} has no number to draw")
    if not drawable:
        raise ValueError("no number to draw in this track")
    return drawable


def _panel(name: str, points: list[TrackPoint], top: float, first: int, last: int) -> list[str]:
    numbers = [_number(point.values[name]) for point in points]
    known = [number for number in numbers if number is not None]
    ticks = _value_ticks(min(known), max(known))
    low, high = ticks[0], ticks[-1]
    right = _WIDTH - _RIGHT
    plot_top = top + 28

    def x_of(point: TrackPoint) -> float:
        if first == last:
            return (_LEFT + right) / 2
        return _LEFT + (dates.to_days(point.date) - first) / (last - first) * (right - _LEFT)

    def y_of(number: float) -> float:
        return plot_top + (high - number) / (high - low) * _PLOT_HEIGHT

    out = [f'<text class="name" x="{_LEFT}" y="{top + 14:g}">{escape(name)}</text>']
    for tick in ticks:
        y = y_of(tick)
        out.append(f'<line class="grid" x1="{_LEFT}" x2="{right}" y1="{y:.1f}" y2="{y:.1f}"/>')
        out.append(
            f'<text x="{_LEFT - 10}" y="{y + 4:.1f}" text-anchor="end">{_text(tick)}</text>'
        )

    # A missing value cuts the line instead of being drawn as zero.
    runs: list[list[tuple[TrackPoint, float]]] = [[]]
    for point, number in zip(points, numbers, strict=True):
        if number is None:
            runs.append([])
        else:
            runs[-1].append((point, number))
    runs = [run for run in runs if run]
    for run in runs:
        if len(run) > 1:
            path = " ".join(f"{x_of(point):.1f},{y_of(number):.1f}" for point, number in run)
            out.append(f'<polyline class="line" points="{path}"/>')

    drawn = [entry for run in runs for entry in run]
    alone = {run[0][0].day for run in runs if len(run) == 1}
    for point, number in drawn:
        x, y = x_of(point), y_of(number)
        at_end = point is drawn[-1][0]
        if len(points) <= _MAX_MARKED_POINTS or at_end or point.day in alone:
            out.append(f'<circle class="dot" cx="{x:.1f}" cy="{y:.1f}" r="4"/>')
        out.append(
            f'<circle class="hit" cx="{x:.1f}" cy="{y:.1f}" r="10">'
            f"<title>{point.date}: {_text(number)}</title></circle>"
        )
    end_point, end_number = drawn[-1]
    out.append(
        f'<text class="last" x="{x_of(end_point) + 10:.1f}" y="{y_of(end_number) + 4:.1f}">'
        f"{_text(end_number)}</text>"
    )
    return out


def render_svg(track: Track, names: Iterable[str] | None = None, title: str | None = None) -> str:
    """Return ``track`` as the text of an SVG file, one panel per value.

    ``names`` selects and orders the panels (default: every value holding numbers).
    Raises ``ValueError`` when there is no number to draw, and ``KeyError`` for a name
    that is not followed.
    """
    wanted = _chart_names(track, names)
    points = track.points
    first, last = dates.to_days(points[0].date), dates.to_days(points[-1].date)
    if title is not None:
        title = "".join(char for char in title if char.isprintable()).strip()
    top = 48 if title else 16
    height = top + _PANEL_HEIGHT * len(wanted) + _AXIS_HEIGHT
    label = title or ", ".join(wanted)
    description = f"{label}, from {points[0].date} to {points[-1].date}"

    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {_WIDTH} {height}" '
        f'width="{_WIDTH}" height="{height}" role="img">',
        f"<title>{escape(description)}</title>",
        f"<style>\n{_STYLE}</style>",
        f'<rect class="back" width="{_WIDTH}" height="{height}"/>',
    ]
    if title:
        out.append(f'<text class="title" x="16" y="30">{escape(title)}</text>')
    for index, name in enumerate(wanted):
        out += _panel(name, points, top + index * _PANEL_HEIGHT, first, last)
    axis_y = top + _PANEL_HEIGHT * len(wanted) + 8
    right = _WIDTH - _RIGHT
    for day, text in _date_ticks(first, last):
        ratio = 0.5 if first == last else (day - first) / (last - first)
        x = _LEFT + ratio * (right - _LEFT)
        out.append(f'<text x="{x:.1f}" y="{axis_y}" text-anchor="middle">{text}</text>')
    out.append("</svg>")
    return "\n".join(out) + "\n"
