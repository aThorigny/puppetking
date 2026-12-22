"""Reading of the load menu: which save is selected, and when the name is trusted."""

from __future__ import annotations

import pytest

from puppetking import load_menu
from puppetking.load_menu import (
    is_name,
    look_alikes,
    panel_names,
    read_selection,
    split_label,
)


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("Filename: pk_lab", "pk_lab"),
        ("  filename :My Save 1066  ", "My Save 1066"),
        ("Filename: a : b", "a : b"),
        ("Filename; pk_lab", "pk_lab"),
        ("Filename pk_lab", "pk_lab"),
        ("File name: pk_lab", "pk_lab"),
        ("Fibname: pk_lab", "pk_lab"),
        ("Filenarne: pk_lab", "pk_lab"),
        ("Filename:", ""),
        ("Filename", ""),
        ("Old Filename: pk_lab", None),
        ("Rename: pk_lab", None),
        ("pk_lab", None),
        ("Show Invalid Savegames", None),
        ("", None),
    ],
)
def test_split_label(line, expected):
    assert split_label(line) == expected


def _row(*texts: tuple[str, int, int], y: int = 200) -> list[load_menu.Item]:
    return [(text, (x, y, width, 14)) for text, x, width in texts]


def test_name_in_its_own_box():
    items = [
        *_row(("pk_lab", 100, 60)),  # left of the label: the list, not the panel
        *_row(("pk_lab", 900, 60), ("Filename:", 760, 80)),
        *_row(("another line", 900, 90), y=230),
    ]
    assert panel_names(items) == ["pk_lab"]


def test_name_cut_in_two_boxes_is_joined():
    items = _row(("10", 968, 14), ("Filename: autosave", 760, 200))
    assert panel_names(items) == ["autosave 10"]


def test_far_text_on_the_same_row_is_not_part_of_the_name():
    assert panel_names(_row(("Filename: pk_lab", 760, 140), ("1066", 1100, 40))) == ["pk_lab"]


def test_label_without_a_name():
    assert panel_names(_row(("Filename:", 760, 80))) == []


@pytest.mark.parametrize(
    ("read", "expected", "known", "accepted"),
    [
        ("pk_lab", "pk_lab", [], True),
        ("PK_LAB", "pk_lab", [], True),
        ("pk lab", "pk_lab", ["pk_lab", "other"], True),
        ("pk_Iab", "pk_lab", ["pk_lab"], True),
        ("save_1O", "save_10", ["save_10", "save_1"], True),
        # another save could be read the same way
        ("pk lab", "pk_lab", ["pk_lab", "pk lab"], False),
        ("pk_1ab", "pk_lab", ["pk_lab", "PK_IAB"], False),
        # even an exact reading: OCR may have turned the name of the other one into it
        ("PK_1", "PK_1", ["PK_1", "PK_l"], False),
        ("pk_lab", "pk_lab", ["pk_lab", "pk lab"], False),
        # the folder does not hold the expected save: it proves nothing
        ("pk lab", "pk_lab", [], False),
        # never tolerated
        ("pklab", "pk_lab", ["pk_lab"], False),
        ("my_save", "my save", ["my save"], False),
        ("save_1", "save_10", ["save_10"], False),
        ("save_2", "save_1", ["save_1"], False),
        ("pk_tab", "pk_lab", ["pk_lab"], False),
        ("pk_lab.", "pk_lab", ["pk_lab"], False),
        ("", "pk_lab", ["pk_lab"], False),
    ],
)
def test_is_name(read, expected, known, accepted):
    assert is_name(read, expected, known) is accepted


@pytest.mark.parametrize(
    ("expected", "other"),
    [
        ("PK_1", "PK_l"),
        ("PK_1", "PK_I"),
        ("save_10", "save_1O"),
        ("pk_lab", "pk lab"),
        ("pk_lab", "pk-lab"),
        ("a_b", "a__b"),
        ("PK_5", "PK_S"),
        ("Bern", "Bem"),
        ("Comté", "Comte"),
    ],
)
def test_look_alikes(expected, other):
    assert look_alikes(expected, [expected, other, "unrelated"]) == [other]
    assert look_alikes(other, [expected, other, "unrelated"]) == [expected]


def test_names_that_ocr_tells_apart_are_not_look_alikes():
    known = ["PK_1", "pk_1", "PK_2", "PK_10", "PK", "old/PK_l"]
    assert look_alikes("PK_1", known) == []


def test_save_names(tmp_path):
    (tmp_path / "old").mkdir()
    for name in ("a.b.ck3", "old/c.ck3", "notes.txt"):
        (tmp_path / name).write_text("x", encoding="utf-8")
    assert sorted(load_menu.save_names(tmp_path)) == ["a.b", "old/c"]
    assert load_menu.save_names(tmp_path / "missing") == []


class _Image:
    """Image that remembers which part of the window it shows, and how much larger."""

    def __init__(self, zone=(0, 0, 1366, 768), factor=1.0):
        self.zone, self.factor = zone, factor

    @property
    def width(self):
        return round((self.zone[2] - self.zone[0]) * self.factor)

    @property
    def height(self):
        return round((self.zone[3] - self.zone[1]) * self.factor)

    @property
    def size(self):
        return self.width, self.height

    def crop(self, zone):
        return _Image(zone)

    def resize(self, size):
        return _Image(self.zone, size[0] / self.width)


class _Screen:
    """OCR that reads other texts at 1, 1.5 and 2 times the size given by the capture."""

    def __init__(self, whole, x3=(), x4=()):
        self.texts = {1.0: list(whole), 1.5: list(x3), 2.0: list(x4)}
        self.zones = []

    def positions(self, zone=None, image=None):
        self.zones.append((image.zone, round(image.factor, 1)))
        left, top = image.zone[:2]
        factor = image.factor
        return [
            (
                text,
                (
                    round((x - left) * factor),
                    round((y - top) * factor),
                    round(w * factor),
                    round(h * factor),
                ),
            )
            for text, (x, y, w, h) in self.texts[round(factor, 1)]
        ]


_LOAD = ("Load", (1000, 700, 60, 14))
_KNOWN = ["pk_lab", "other"]


def _panel(text: str) -> list[load_menu.Item]:
    return [(text, (760, 200, 160, 14)), _LOAD]


def test_exact_name_is_read_once():
    screen = _Screen(_panel("Filename: pk_lab"))
    selection = read_selection(screen, _Image(), "pk_lab", [])
    assert selection.accepted
    assert selection.load == (1030, 707)
    assert len(screen.zones) == 1


def test_no_reading_is_trusted_when_another_save_looks_the_same():
    screen = _Screen(*[_panel("Filename: PK_1")] * 3)
    assert not read_selection(screen, _Image(), "PK_1", ["PK_1", "PK_l"]).accepted


@pytest.mark.parametrize(
    ("x3", "x4", "accepted"),
    [
        ("Filename: pk_lab", "Filename: pk_lab", True),
        ("Filename: pk_lab", "nothing", True),
        ("nothing", "nothing", False),  # read once: the "2" may have been missed
        ("Filename: pk_lab 2", "Filename: pk_lab", False),
        ("Filename: pk_lab", "Filename: pk_lab_2", False),
    ],
)
def test_name_that_is_a_part_of_another_is_read_again(x3, x4, accepted):
    screen = _Screen(_panel("Filename: pk_lab"), _panel(x3), _panel(x4))
    selection = read_selection(screen, _Image(), "pk_lab", ["pk_lab", "pk_lab 2"])
    assert selection.accepted is accepted
    assert len(screen.zones) == 3


def test_reading_that_looks_like_another_save_is_refused():
    screen = _Screen(*map(_panel, ["Filename: PK_O", "Filename: PK_7", "Filename: PK_7"]))
    assert not read_selection(screen, _Image(), "PK_7", ["PK_7", "PK_0"]).accepted


def test_name_misread_then_read_larger():
    screen = _Screen(
        _panel("Filename: pk_tab"), _panel("Filename: pk_lab"), _panel("Filename: pk_lab")
    )
    selection = read_selection(screen, _Image(), "pk_lab", _KNOWN)
    assert selection.accepted
    zone = (753, 186, 1366, 228)
    assert screen.zones == [((0, 0, 1366, 768), 1.0), (zone, 1.5), (zone, 2.0)]


def test_right_half_is_read_when_no_label_is_seen():
    screen = _Screen([_LOAD], _panel("Filename: pk_lab"))
    assert read_selection(screen, _Image(), "pk_lab", _KNOWN).accepted
    assert screen.zones[1] == ((683, 0, 1366, 768), 1.5)


@pytest.mark.parametrize(
    ("whole", "x3", "x4"),
    [
        ("Filename: other", "Filename: pk_lab", "Filename: pk_lab"),  # name of another save
        ("Filename: pk_lab_2", "Filename: pk_lab", "Filename: pk_lab"),  # longer name
        ("Filename: old pk_lab", "Filename: pk_lab", "Filename: pk_lab"),
        ("Filename: pk_tab", "Filename: pk_lab", "nothing"),  # one against one
        ("Filename: pk_tab", "Filename: pk_tab", "Filename: pk_lab"),
        ("Filename:", "nothing", "nothing"),
    ],
)
def test_doubtful_name_is_refused(whole, x3, x4):
    screen = _Screen(_panel(whole), _panel(x3), _panel(x4))
    selection = read_selection(screen, _Image(), "pk_lab", _KNOWN)
    assert not selection.accepted
    assert [lines[0] for _, lines in selection.readings] == [whole, x3, x4]


def test_load_button_read_larger_keeps_its_place():
    screen = _Screen(_panel("Filename: pk_lab")[:1], [_LOAD])
    selection = read_selection(screen, _Image(), "pk_lab", _KNOWN)
    assert selection.accepted
    x, y = selection.load
    assert abs(x - 1030) <= 1 and abs(y - 707) <= 1


def test_missing_load_button():
    screen = _Screen(_panel("Filename: pk_lab")[:1])
    selection = read_selection(screen, _Image(), "pk_lab", _KNOWN)
    assert selection.accepted
    assert selection.load is None
