"""Reading of the load menu: which save is selected, and when the name is trusted."""

from __future__ import annotations

import pytest

from puppetking import load_menu
from puppetking.load_menu import (
    is_name,
    is_unsure_name,
    look_alikes,
    may_be,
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
        ("test_a", "test_g"),  # an "a" is read "G" on the panel
        ("old/PK_1", "oldlPK_l"),  # and an "l" is read "/"
        ("old_/PK", "old/PK"),
    ],
)
def test_look_alikes(expected, other):
    assert look_alikes(expected, [expected, other, "unrelated"]) == [other]
    assert look_alikes(other, [expected, other, "unrelated"]) == [expected]


def test_names_that_ocr_tells_apart_are_not_look_alikes():
    known = ["PK_1", "pk_1", "PK_2", "PK_10", "PK", "old/PK_l"]
    assert look_alikes("PK_1", known) == []


@pytest.mark.parametrize(
    ("read", "expected", "others", "accepted"),
    [
        ("pk_/ab", "pk_lab", [], True),
        ("pk_/Gb", "pk_lab", ["demo", "autosave"], True),
        ("PK /AB", "pk_lab", [], True),
        ("save_/", "save_1", ["autosave_1", "save"], True),
        # another save may be the one that is shown
        ("save_/", "save_1", ["save_2"], False),
        ("save_/", "save_1", ["SAVE_10"], False),
        ("pk_/ab", "pk_lab", ["pk_tab"], False),
        ("pk_/Gb", "pk_lab", ["pk_7ob"], False),
        ("pk_/ab", "pk_lab", ["pk_1ab"], False),
        ("5ave_/", "5ave_1", ["save_7"], False),
        # two letters that look like one, one of them unsure
        ("ma/n_1", "main_1", ["marn_1"], False),
        ("bu/n", "buin", ["burn"], False),
        ("ma/n_/", "main_1", ["marn_7"], False),
        ("ker/", "kerl", ["kern"], False),
        ("/", "l", ["rn"], False),
        # another save that differs by one letter, itself misread
        ("pk_/ab", "pk_lab", ["pk_lob"], False),
        ("run_/", "run_l", ["rnn_l"], False),
        ("save_/", "save_1", ["savve_1"], False),
        ("Ga/", "gal", ["ga_rn"], False),
        ("bem/", "bemi", ["berni"], False),
        # only the measured sign, at the place of a letter known to give it
        ("pk_lgb", "pk_lab", [], False),
        ("p/_lab", "pk_lab", [], False),
        ("Gk_lab", "pk_lab", [], False),
        ("pk_/ab", "pk_tab", [], False),
        ("pk_lGb", "pk_lob", [], False),
        ("pk_/tb", "pk_lab", [], False),
        ("pk_/", "pk_lab", [], False),
        ("pk_//ab", "pk_lab", [], False),
    ],
)
def test_is_unsure_name(read, expected, others, accepted):
    assert is_unsure_name(read, expected, [expected, *others]) is accepted
    assert not is_name(read, expected, [expected, *others])
    # the folder does not hold the expected save: it proves nothing
    assert not is_unsure_name(read, expected, others)


def test_may_be():
    assert may_be("pk_lab", "pk_lab")
    assert may_be("save_/", "save_1")
    assert not may_be("pk_tab", "pk_lab")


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

    def __init__(self, whole, x3=(), x4=(), contrast=((), ())):
        self.texts = {1.0: list(whole), 1.5: list(x3), 2.0: list(x4)}
        self.contrast = dict(zip((2, 3), contrast, strict=True))
        self.zones = []
        self.contrast_zones = []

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

    def _ocr_boxes(self, image):
        zone, zoom = image
        self.contrast_zones.append((zone, zoom))
        return self.contrast[zoom]


_REAL_CONTRASTED = load_menu._contrasted


@pytest.fixture(autouse=True)
def _no_pixels(monkeypatch):
    monkeypatch.setattr(load_menu, "_contrasted", lambda _image, zone, zoom: (zone, zoom))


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


# [T] Read on the load menu in a 1366x768 window, CK3 1.21.2, for a save named pk_lab.
_ITALICS = ("Fi/ename: pk_/ab", "Filename: pk_/Gb", "Fi/cnoyr,e.• pk_/Gb")


def test_italic_name_is_read_from_two_unsure_readings():
    screen = _Screen(*map(_panel, _ITALICS))
    assert read_selection(screen, _Image(), "pk_lab", ["pk_lab", "demo"]).accepted


@pytest.mark.parametrize(
    "known",
    [
        [],  # the folder could not be read
        ["pk_lab", "pk_tab"],
        ["pk_lab", "pk_1ab"],
        ["pk_lab", "pk_lgb"],
    ],
)
def test_italic_name_is_refused_when_another_save_may_be_shown(known):
    screen = _Screen(*map(_panel, _ITALICS))
    assert not read_selection(screen, _Image(), "pk_lab", known).accepted


@pytest.mark.parametrize(
    ("whole", "x3", "x4", "accepted"),
    [
        ("Filename: pk_/ab", "nothing", "nothing", False),  # one unsure reading
        ("Filename: pk_/ab", "Filename: pk_lab", "nothing", True),
        ("Filename: pk_/ab", "Filename: pk_/Gb", "Filename: pk_tab", True),
        ("Filename: pk_/ab", "Filename: pk_/Gb", "Filename: other", False),
        ("Filename: pk_/ab", "Filename: pk_/Gb", "Filename: pk_/ab 2", False),
        ("Filename: pk_/ab", "Filename: pk_tab", "Filename: pk_tab", False),
        ("Filename: pk_/ab", "Filename: pk_/ab", "Filename: pk_/Gb", True),
    ],
)
def test_unsure_readings_are_counted(whole, x3, x4, accepted):
    screen = _Screen(*map(_panel, (whole, x3, x4)))
    assert read_selection(screen, _Image(), "pk_lab", _KNOWN).accepted is accepted


def test_unsure_reading_that_fits_another_save_is_a_veto():
    # "l/" alone would be "li" twice, but "/i" may be "ti"
    known = ["li", "ti"]
    screen = _Screen(*map(_panel, ("Filename: /i", "Filename: l/", "Filename: l/")))
    assert not read_selection(screen, _Image(), "li", known).accepted
    # not needed when the clear readings are enough
    screen = _Screen(*map(_panel, ("Filename: /i", "Filename: li", "Filename: li")))
    assert read_selection(screen, _Image(), "li", known).accepted


def test_one_reading_that_fits_another_save_is_enough_to_refuse():
    screen = _Screen(*map(_panel, ("Filename: pk_/ab", "Filename: pk_/ab", "Filename: pk_/Gb")))
    known = ["pk_lab", "pk_tob"]  # two letters apart: only "pk_/Gb" fits both
    assert not read_selection(screen, _Image(), "pk_lab", known).accepted


@pytest.mark.parametrize(
    ("x3", "accepted"), [("Filename: pk_/Gb", False), ("Filename: pk_lab", True)]
)
def test_part_of_another_name_needs_a_clear_reading(x3, accepted):
    screen = _Screen(*map(_panel, ("Filename: pk_/ab", x3, "nothing")))
    known = ["pk_lab", "pk_lab_second"]
    assert read_selection(screen, _Image(), "pk_lab", known).accepted is accepted


# [T] Same window and same save, with a dark part of the map behind the panel.
_DARK = (
    ("Fi/ename: pk_/ab", "pk_/Gb", "nothing"),  # label lost
    ("Fi/ename: pk_/ab", "Fi/cname: pk_Gb", "nothing"),  # "l" lost
)
_CLEAR = ("Fi/ename: pk_/ab", "Filename: pk_/ab")  # read with more contrast


def test_blurred_reading_that_fits_another_save_is_still_a_veto():
    selection, screen = _read_dark(
        ("Filename: pk_/ab", "Filename: pk_/Gb", "Filename: pk_Gb"), known=("pk_lab", "pk_tob")
    )
    assert not selection.accepted
    assert not screen.contrast_zones


def _read_dark(texts, contrast=_CLEAR, expected="pk_lab", known=("pk_lab", "demo")):
    screen = _Screen(*map(_panel, texts), contrast=tuple(map(_panel, contrast)))
    return read_selection(screen, _Image(), expected, known), screen


@pytest.mark.parametrize("texts", _DARK)
def test_name_blurred_by_the_map_is_read_with_more_contrast(texts):
    selection, screen = _read_dark(texts)
    assert selection.accepted
    assert [zoom for _, zoom in screen.contrast_zones] == [2, 3]
    assert [zone.endswith("more contrast") for zone, _ in selection.readings] == [
        *[False] * 3,
        *[True] * 2,
    ]


@pytest.mark.parametrize("texts", _DARK)
@pytest.mark.parametrize(
    "contrast",
    [
        ("nothing", "nothing"),
        ("Filename: pk_/ab", "nothing"),
        ("Filename: pk_/ab", "Filename:"),
        ("Filename: pk_/ab", "Filename: pk_tab"),
        ("Filename: pk_/ab", "Filename: pk_/ab 2"),
        ("Filename: pk_lab", "Filename: pk_Gb"),
        ("Filename: demo", "Filename: demo"),
    ],
)
def test_both_readings_with_more_contrast_must_agree(texts, contrast):
    assert not _read_dark(texts, contrast)[0].accepted


@pytest.mark.parametrize("texts", _DARK)
@pytest.mark.parametrize(
    "known",
    [
        (),
        ("demo",),
        ("pk_lab", "pk_ab"),
        ("pk_lab", "pk_tab"),
        ("pk_lab", "pk_1ab"),
        ("pk_lab", "pk_lab 2"),
        ("pk_lab", "my_pk_lab"),
    ],
)
def test_more_contrast_never_settles_between_two_close_saves(texts, known):
    assert not _read_dark(texts, known=known)[0].accepted


@pytest.mark.parametrize(
    "texts",
    [
        # the whole window does not give the name
        ("Filename:", "Filename: pk_/ab", "nothing"),
        ("Filename: pk_Gb", "Filename: pk_/Gb", "nothing"),
        ("Filename: pk_tab", "Filename: pk_lab", "nothing"),
        # another letter was read, not a blurred one
        ("Filename: pk_/ab", "Filename: pk_tab", "nothing"),
        ("Filename: pk_/ab", "Filename: pk_Gb", "Filename: nk_/Gb"),
        ("Filename: pk_/ab", "Filename: pk_/ab 2", "nothing"),
        ("Filename: pk_/ab", "Filename: demo", "nothing"),
    ],
)
def test_contradicted_name_is_not_read_with_more_contrast(texts):
    selection, screen = _read_dark(texts)
    assert not selection.accepted
    assert not screen.contrast_zones


def test_blurred_readings_must_stay_a_minority():
    selection, _ = _read_dark(("Filename: pk_/ab", "Filename: pk_/cb", "Filename: pk_Gb"))
    assert selection.accepted  # three readings out of five
    items = [*_panel("Filename: pk_/cb"), ("Filename: pk_/ob", (760, 230, 160, 14))]
    screen = _Screen(_panel("Filename: pk_/ab"), items, items, tuple(map(_panel, _CLEAR)))
    assert not read_selection(screen, _Image(), "pk_lab", ["pk_lab"]).accepted


@pytest.mark.parametrize(
    ("expected", "known", "said"),
    [
        ("pk_lab", ("pk_lab", "demo"), "without l, i or 1"),
        ("save_1", ("save_1",), "without l, i or 1"),
        ("pk_lab", ("pk_lab", "pk_tab"), "a name of its own"),
        ("pk_lab", ("pk_lab", "pk_lab 2"), "a name of its own"),
        ("demo", ("demo", "demo 2"), "a name of its own"),
        ("demo", ("demo", "other"), ""),
    ],
)
def test_advice_fits_the_reason_of_the_refusal(expected, known, said):
    advice = load_menu.advice(expected, known)
    assert said in advice
    assert bool(advice) is bool(said)


def test_contrast_is_stretched_in_the_zone_only():
    image_module = pytest.importorskip("PIL.Image")
    image = image_module.new("RGB", (40, 20), (255, 0, 0))
    image.paste((20, 24, 30), (0, 0, 20, 20))
    image.paste((90, 88, 80), (5, 5, 15, 15))
    block = _REAL_CONTRASTED(image, (0, 0, 20, 20), 3)
    assert (block.mode, block.size) == ("RGB", (60, 60))
    assert block.getpixel((3, 3)) == (0, 0, 0)
    assert block.getpixel((30, 30)) == (255, 255, 255)


def test_contrast_zone_leaves_the_portrait_out_but_never_cuts_the_row():
    label = ("Fi/ename: pk_/ab", (690, 252, 70, 11))
    size = (1366, 768)
    # [T] zones measured on real images
    zones = [(2, (685, 219, 882, 285)), (3, (685, 197, 930, 302))]
    assert load_menu._contrast_zones([label], size) == zones
    row = [("Filename:", (690, 252, 44, 11)), ("a long name", (740, 252, 200, 11))]
    assert [zone[2] for _, zone in load_menu._contrast_zones(row, size)] == [1028, 1028]
    assert load_menu._contrast_zones([("pk_lab", (690, 252, 70, 11))], size) == []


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
