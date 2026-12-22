"""Offline tests for the SVG chart of a track."""

from __future__ import annotations

import math
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from puppetking import dates
from puppetking.track import Track, TrackPoint
from puppetking.track_chart import _date_ticks, _value_ticks, render_svg

NS = "{http://www.w3.org/2000/svg}"


def _track(columns: dict[str, list], every: int = 30, start: str = "1066.9.15") -> Track:
    count = len(next(iter(columns.values())))
    return Track(
        columns,
        [
            TrackPoint(
                dates.add_days(start, i * every),
                i * every,
                {name: column[i] for name, column in columns.items()},
            )
            for i in range(count)
        ],
    )


def _parse(svg: str) -> ET.Element:
    return ET.fromstring(svg)  # noqa: S314  text produced by the code under test


def _by_class(root: ET.Element, name: str) -> list[ET.Element]:
    return [node for node in root.iter() if node.get("class") == name]


def test_one_panel_per_value_with_its_own_scale():
    root = _parse(render_svg(_track({"stress": [0, 50, 120], "gold": [9000, 9100, 9050.5]})))
    assert [node.text for node in _by_class(root, "name")] == ["stress", "gold"]
    assert [node.text for node in _by_class(root, "last")] == ["120", "9,050.5"]
    assert len(_by_class(root, "line")) == 2
    titles = [node[0].text for node in _by_class(root, "hit")]
    assert titles[1] == "1066.10.15: 50"


def test_points_are_placed_by_date_and_value():
    track = _track({"v": [0, 10]}, every=100)
    track.points.insert(1, TrackPoint(dates.add_days("1066.9.15", 25), 25, {"v": 5}))
    line = _by_class(_parse(render_svg(track)), "line")[0]
    points = [tuple(map(float, pair.split(","))) for pair in line.get("points").split()]
    xs, ys = zip(*points, strict=True)
    assert (xs[1] - xs[0]) / (xs[2] - xs[0]) == pytest.approx(0.25, abs=0.01)
    assert ys[0] > ys[1] > ys[2]


def test_a_missing_value_cuts_the_line():
    root = _parse(render_svg(_track({"v": [1, 2, None, 4, math.nan, 6, 7]})))
    assert [len(n.get("points").split()) for n in _by_class(root, "line")] == [2, 2]
    assert len(_by_class(root, "dot")) == 5


def test_many_points_mark_only_the_last():
    root = _parse(render_svg(_track({"v": list(range(80))}, every=1)))
    assert len(_by_class(root, "dot")) == 1
    assert len(_by_class(root, "hit")) == 80


def test_text_columns_are_left_out_and_refused_by_name():
    track = _track({"v": [1, 2], "name": ["a", "b"], "alive": [True, False]})
    assert [n.text for n in _by_class(_parse(render_svg(track)), "name")] == ["v"]
    with pytest.raises(ValueError, match="'name' has no number"):
        render_svg(track, ["name"])
    with pytest.raises(KeyError):
        render_svg(track, ["w"])
    with pytest.raises(TypeError):
        render_svg(track, "v")


def test_nothing_to_draw():
    with pytest.raises(ValueError, match="no number"):
        render_svg(_track({"v": [None]}))
    with pytest.raises(ValueError, match="no number"):
        render_svg(Track(["v"]))


def test_names_and_title_are_escaped():
    svg = render_svg(_track({"<b> & c": [1]}), title="a < b\x00\n")
    root = _parse(svg)
    assert _by_class(root, "name")[0].text == "<b> & c"
    assert _by_class(root, "title")[0].text == "a < b"


def test_file_has_no_script_and_no_outside_link(tmp_path: Path):
    target = _track({"v": [1, 2]}).to_svg(tmp_path / "new" / "v.svg", title="V")
    text = target.read_text(encoding="utf-8")
    assert "<script" not in text
    assert text.count("http") == 1  # the SVG namespace


@pytest.mark.parametrize(
    ("low", "high", "expected"),
    [
        (0, 0, [-1, 0, 1]),
        (0, 9, [0, 5, 10]),
        (95, 100, [94, 96, 98, 100]),
        (-20, 60, [-50, 0, 50, 100]),
        (100, 100, [90, 100, 110]),
        (0.1, 0.35, [0, 0.2, 0.4]),
    ],
)
def test_value_ticks_are_round_and_cover_the_values(low, high, expected):
    assert _value_ticks(low, high) == pytest.approx(expected)


@pytest.mark.parametrize("span", [0, 1, 6, 20, 45, 69, 70, 100, 200, 364, 400, 1000, 4000, 40000])
def test_date_ticks_are_few_inside_and_in_order(span):
    first = dates.to_days("1066.9.15")
    ticks = _date_ticks(first, first + span)
    days = [day for day, _ in ticks]
    assert 1 <= len(ticks) <= 7
    assert span < 70 or len(ticks) >= 2
    assert days == sorted(set(days))
    assert first <= days[0] and days[-1] <= first + span
