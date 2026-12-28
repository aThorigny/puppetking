"""Read which save is selected in the load menu, before ``Game.reload`` clicks ``Load``.

The right-hand panel shows ``Filename: <save>``. On a small window, OCR may put the label
and the name in two separate boxes, miss the colon, or misread a letter of the label. The
label is therefore recognised loosely, but the name is not: it must be the expected one,
letter for letter, or differ only by characters that look the same.

OCR can also turn the name of another save into the expected one. So nothing is accepted
if another save of the user folder looks the same (``PK_1`` and ``PK_l``), and one reading
is not enough if the expected name is a part of another one (``PK`` and ``PK 2``).

The panel is in italics, and OCR reads some letters wrong each time it is asked: ``pk_lab``
gives ``pk_/ab`` and ``pk_/Gb``. Such a sign says that a character is there, not which one.
It is accepted only where the expected name has the letter measured to give it, if no other
save fits the reading with anything at that place or is one character away from the expected
name, and if two readings agree.

The whole window is read first. If that does not settle it, only the line of the panel is
read again, larger. The name is accepted if the readings that agree with it outnumber the
readings that do not, and if none of them looks like another save or is a longer name.

The panel lets the map show through, and what is behind the name changes the larger
readings: the ``Filename:`` label or a thin letter may be lost. When this is all that is
missing, the block of text around the name is read twice more in black and white, with its
contrast stretched. Both readings must then agree with the expected name.
"""

from __future__ import annotations

import difflib
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

# The module, not its names: ``screen`` is still loading when it is the first import.
from . import screen as _screen

if TYPE_CHECKING:
    from PIL import Image

    from .screen import Screen

Box = tuple[int, int, int, int]
Item = tuple[str, Box]

_LABEL = "filename"  # English UI [T]
_LABEL_RATIO = 0.75
_LOAD = "Load"  # button of the load menu, English UI [T]
# Screen.positions already doubles the image: 3 and 4 times the size on screen.
_ZOOMS = (1.5, 2.0)
_LOOK_ALIKE = ("0o", "1il|")  # accepted for each other in the expected name
# Never accepted, but enough to refuse when they are all that separates two saves.
_SHAPES = (("rn", "m"), ("vv", "w"), ("5", "s"), ("8", "b"), ("2", "z"), ("g", "a"))
# Signs read in place of a letter on the panel, with what they stand for. [T] CK3 1.21.2,
# 1366x768 window: "pk_/ab" for "pk_lab" at the size on screen, "pk_/Gb" enlarged.
_UNSURE = {"/": "1il|", "G": "a"}
# Seen in place of the same letters on another part of the map, the thin one also lost: "pk_Gb"
# and "pk_/cb" for "pk_lab" [T]. Never counts for a name, nor as the sign of another save.
_FAINT = {"1il|": "/?", "a": "[Ggco]"}
# Zoom, then what is read above, below and right of the top left corner of the label, in
# heights of the label. [T] Among the most reliable of the settings tried on images of the menu.
_CONTRAST_BLOCKS = ((2, 3.0, 3.0, 17.5), (3, 5.0, 4.5, 21.8))
_CONTRAST_CUTOFF = (5, 0)  # percent of the darkest and lightest pixels ignored


def _is_label(text: str) -> bool:
    letters = "".join(ch for ch in text.casefold() if ch.isalnum())
    if abs(len(letters) - len(_LABEL)) > 1:
        return False
    return difflib.SequenceMatcher(None, letters, _LABEL).ratio() >= _LABEL_RATIO


def split_label(line: str) -> str | None:
    """Return what follows the ``Filename:`` label in ``line``, or None without the label.

    The result is empty when the line holds only the label.
    """
    label, separator, rest = line.replace(";", ":", 1).partition(":")
    if separator and _is_label(label):
        return rest.strip()
    words = line.split()
    for count in (1, 2):  # "Filename", "File name"
        if len(words) >= count and _is_label("".join(words[:count])):
            return " ".join(words[count:])
    return None


def _same_row(box: Box, other: Box) -> bool:
    centers = abs((box[1] + box[3] / 2) - (other[1] + other[3] / 2))
    return centers < max(box[3], other[3]) / 2


def panel_names(items: list[Item]) -> list[str]:
    """Return the name shown after each ``Filename:`` label (one label is expected).

    A name in its own box is found on the same row, right of the label. Boxes that follow
    closely are added, so that the start of a longer name is never taken for a whole name.
    """
    names = []
    for index, (line, box) in enumerate(items):
        name = split_label(line)
        if name is None:
            continue
        end = box[0] + box[2]
        row = sorted(
            (other[0], other, text)
            for position, (text, other) in enumerate(items)
            if position != index and other[0] >= end - box[3] // 2 and _same_row(box, other)
        )
        parts = [name] if name else []
        for left, other, text in row:
            if parts and left - end > max(box[3], other[3]):
                break
            parts.append(text.strip())
            end = left + other[2]
        if parts:
            names.append(" ".join(parts))
    return names


def _pattern(name: str) -> re.Pattern[str]:
    """Match ``name`` as OCR may read it: ``_`` lost, ``0``/``O`` and ``1``/``l``/``I`` mixed."""
    parts = []
    for piece in re.findall(r"_+|[^_]", name.casefold()):
        group = next((chars for chars in _LOOK_ALIKE if piece in chars), None)
        if piece.startswith("_"):
            parts.append("[_ ]+")
        elif group is not None:
            parts.append(f"[{re.escape(group)}]")
        else:
            parts.append(re.escape(piece))
    return re.compile("".join(parts))


def _shape(name: str, *, pairs: bool = True) -> str:
    """Reduce ``name`` to what OCR tells apart for sure: two saves of one shape may be mixed.

    With ``pairs`` false, two letters that look like one (``rn`` and ``m``) stay as they are.
    """
    name = name.casefold()
    for chars in _LOOK_ALIKE:
        name = re.sub(f"[{re.escape(chars)}]", chars[0], name)
    # No accents, and any punctuation is a space.
    name = "/".join(_screen._normalize(part) for part in name.split("/"))
    for seen, same in _SHAPES:
        if pairs or len(seen) == 1:
            name = name.replace(seen, same)
    return name


def _shapes(name: str, *, pairs: bool = True) -> set[str]:
    """Shapes of ``name`` with ``/`` as the end of a folder name, and as an ``l`` misread."""
    return {_shape(name, pairs=pairs), _shape(name.replace("/", "l"), pairs=pairs)}


def look_alikes(expected: str, known: Iterable[str]) -> list[str]:
    """Names of ``known`` that OCR could confuse with ``expected``, without ``expected``."""
    shapes = _shapes(expected)
    return sorted(
        name
        for name in known
        if name.casefold() != expected.casefold() and shapes & _shapes(name)
    )


def is_name(read: str, expected: str, known: Iterable[str]) -> bool:
    """Return True if ``read`` can only be ``expected``.

    ``known`` is the names of the saves in the user folder. Nothing is accepted if one of
    them looks like ``expected``. A name read with look-alike characters is also refused if
    ``expected`` itself is not in ``known`` (the folder then says nothing about the others).
    """
    known = list(known)
    if look_alikes(expected, known):
        return False
    read, expected = read.casefold(), expected.casefold()
    if read == expected:
        return True
    return (
        expected in {name.casefold() for name in known}
        and _pattern(expected).fullmatch(read) is not None
    )


def _loosely(expected: str) -> str:
    """Pattern of ``expected`` with an unsure sign accepted for each letter it stands for.

    To be matched against a reading in its own case: ``G`` is unsure, ``g`` is not.
    """
    parts = []
    for piece in re.findall(r"_+|[^_]", expected.casefold()):
        signs = "".join(sign for sign, letters in _UNSURE.items() if piece in letters)
        exact = f"(?i:{_pattern(piece).pattern})"
        parts.append(f"(?:{exact}|[{re.escape(signs)}])" if signs else exact)
    return "".join(parts)


def may_be(read: str, expected: str) -> bool:
    """Return True if ``read`` is ``expected``, or could be with unsure signs in it."""
    return re.fullmatch(_loosely(expected), read) is not None


def _is_faint(read: str, expected: str) -> bool:
    """Return True if ``read`` is ``expected`` but for the letters the map can blur."""
    parts = []
    for piece in re.findall(r"_+|[^_]", expected.casefold()):
        blurred = next((signs for letters, signs in _FAINT.items() if piece in letters), None)
        exact = f"(?i:{_pattern(piece).pattern})"
        parts.append(exact if blurred is None else f"(?:{exact}|{blurred})")
    return re.fullmatch("".join(parts), read) is not None


def fits_another(read: str, expected: str, known: Iterable[str]) -> bool:
    """Return True if a save of ``known`` other than ``expected`` can give ``read``.

    An unsure sign may be any character of that save, or up to three.
    """
    parts = re.split(f"[{re.escape(''.join(_UNSURE))}]", read)
    others = [name for name in known if name.casefold() != expected.casefold()]
    return any(
        re.fullmatch(anything, shape)
        for pairs in (True, False)
        for anything in [".{1,3}".join(re.escape(_shape(part, pairs=pairs)) for part in parts)]
        for name in others
        for shape in _shapes(name, pairs=pairs)
    )


def _one_apart(name: str, other: str) -> bool:
    """Return True if at most one character is changed, added or removed between them."""
    if abs(len(name) - len(other)) > 1:
        return False
    same = 0
    while same < min(len(name), len(other)) and name[same] == other[same]:
        same += 1
    return (
        name[same + 1 :] == other[same + 1 :]
        or name[same:] == other[same + 1 :]
        or name[same + 1 :] == other[same:]
    )


def has_neighbour(expected: str, known: Iterable[str]) -> bool:
    """Return True if a save of ``known`` is one character away from ``expected``.

    One more misread letter would then turn its name into the expected one.
    """
    return any(
        _one_apart(shape, other)
        for name in known
        if name.casefold() != expected.casefold()
        for shape in _shapes(expected, pairs=False)
        for other in _shapes(name, pairs=False)
    )


def is_unsure_name(read: str, expected: str, known: Iterable[str]) -> bool:
    """Return True if ``read``, with its unsure signs, can only be ``expected``.

    Weaker than ``is_name``: two such readings are needed. ``save_/`` is refused for
    ``save_1`` as soon as ``save_2`` exists.
    """
    known = list(known)
    return (
        may_be(read, expected)
        and expected.casefold() in {name.casefold() for name in known}
        and not look_alikes(expected, known)
        and not has_neighbour(expected, known)
        and not fits_another(read, expected, known)
    )


def advice(expected: str, known: Iterable[str]) -> str:
    """What to say of the name when it was not read clearly: the end of the error, or nothing."""
    known = list(known)
    if has_neighbour(expected, known) or any(_is_longer(name, expected) for name in known):
        return "; another save has a very close name: give the starting save a name of its own"
    if any(letter in _LOOK_ALIKE[1] for letter in expected.casefold()):
        return "; a save name without l, i or 1, such as 'demo', is easier to read"
    return ""


def _is_longer(read: str, expected: str) -> bool:
    """Return True if ``read`` is ``expected`` with something before or after it."""
    if re.fullmatch(f"(?s:.+){_loosely(expected)}|{_loosely(expected)}(?s:.+)", read):
        return True
    name = _pattern(expected).pattern
    return re.fullmatch(f".+{name}|{name}.+", read.casefold()) is not None


def save_names(folder: Path) -> list[str]:
    """Names of the saves under ``folder``, as ``Game.launch`` takes them."""
    try:
        return [
            path.relative_to(folder).with_suffix("").as_posix() for path in folder.rglob("*.ck3")
        ]
    except OSError:
        return []


@dataclass
class Selection:
    """What was read on one image of the load menu."""

    accepted: bool = False
    load: tuple[int, int] | None = None  # centre of the ``Load`` button
    names: list[str] = field(default_factory=list)
    readings: list[tuple[str, list[str]]] = field(default_factory=list)  # zoom, lines

    @property
    def label_read(self) -> bool:
        """True if a ``Filename:`` label was read, with or without a name after it."""
        return any(split_label(line) is not None for _, lines in self.readings for line in lines)


def _confirmed(
    screen: Screen,
    image: Image.Image,
    items: list[Item],
    expected: str,
    known: list[str],
    result: Selection,
) -> bool:
    """Read the name twice more, with more contrast, and return True if this settles it.

    Only if the whole window gave the expected name, and if the other readings differ from it
    by nothing more than the letters the map can blur: another letter is a refusal.
    """

    def agrees(name: str) -> bool:
        return is_name(name, expected, known) or is_unsure_name(name, expected, known)

    first, zones = panel_names(items), _contrast_zones(items, image.size)
    if (
        not zones
        or len(first) != 1
        or not agrees(first[0])
        or has_neighbour(expected, known)
        or not all(agrees(name) or _is_faint(name, expected) for name in result.names)
        or any(
            fits_another(name, expected, known)
            for name in result.names
            if not is_name(name, expected, known)
        )
    ):
        return False
    settled = True
    for zoom, zone in zones:
        larger = screen._ocr_boxes(_contrasted(image, zone, zoom))
        lines = [line for line, _ in larger]
        result.readings.append((f"{zone} x{zoom}, more contrast", lines))
        names = panel_names(larger)
        result.names += names
        settled = settled and len(names) == 1 and agrees(names[0])
    return settled and 2 * sum(map(agrees, result.names)) > len(result.names)


def _zoomed(screen: Screen, image: Image.Image, zone: Box, factor: float) -> list[Item]:
    """Read ``zone`` (left, top, right, bottom) enlarged, with positions in ``image``."""
    part = image.crop(zone)
    part = part.resize((round(part.width * factor), round(part.height * factor)))
    return [
        (
            text,
            (
                round(x / factor) + zone[0],
                round(y / factor) + zone[1],
                round(w / factor),
                round(h / factor),
            ),
        )
        for text, (x, y, w, h) in screen.positions(image=part)
    ]


def _panel_zone(items: list[Item], size: tuple[int, int]) -> Box:
    """The row of the label up to the right edge, or the right half if no label was read."""
    width, height = size
    for line, (x, y, _w, h) in items:
        if split_label(line) is not None and h > 0:
            return max(0, x - h // 2), max(0, y - h), width, min(height, y + 2 * h)
    return width // 2, 0, width, height


def _contrast_zones(items: list[Item], size: tuple[int, int]) -> list[tuple[int, Box]]:
    """Blocks of text around the label, with their zoom, without the portrait on the right."""
    for line, box in items:
        x, y, _w, h = box
        if split_label(line) is None or h <= 0:
            continue
        # A long name is never cut: nothing is read on the row beyond these zones.
        end = max(o[0] + o[2] for _, o in items if o[0] >= x and _same_row(box, o)) + 8 * h
        return [
            (
                zoom,
                (
                    max(0, x - h // 2),
                    max(0, y - round(above * h)),
                    min(size[0], max(x + round(right * h), end)),
                    min(size[1], y + round(below * h)),
                ),
            )
            for zoom, above, below, right in _CONTRAST_BLOCKS
        ]
    return []


def _contrasted(image: Image.Image, zone: Box, zoom: int) -> Image.Image:
    """The ``zone`` of ``image`` enlarged, in black and white, with its contrast stretched."""
    from PIL import Image, ImageOps  # optional dependency, already needed to get an image

    grey = ImageOps.autocontrast(image.crop(zone).convert("L"), cutoff=_CONTRAST_CUTOFF)
    size = grey.width * zoom, grey.height * zoom
    return grey.convert("RGB").resize(size, Image.Resampling.LANCZOS)


def read_selection(
    screen: Screen, image: Image.Image, expected: str, known: Iterable[str]
) -> Selection:
    """Read ``image`` and tell whether ``expected`` is the save selected in the load menu."""
    known = list(known)
    others = {
        shape for name in known if name.casefold() != expected.casefold() for shape in _shapes(name)
    }
    # OCR may miss the end or the start of a longer name: one reading proves nothing then.
    part_of_another = any(_is_longer(name, expected) for name in known)
    result = Selection()

    items = screen.positions(image=image)
    result.readings.append(("whole window", [line for line, _ in items]))
    result.names = panel_names(items)
    result.load = _screen._find_in_positions(items, _LOAD)
    result.accepted = (
        {name.casefold() for name in result.names} == {expected.casefold()}
        and not part_of_another
        and is_name(expected, expected, known)
    )
    if not result.accepted:
        zone = _panel_zone(items, image.size)
        for factor in _ZOOMS:
            larger = _zoomed(screen, image, zone, factor)
            result.readings.append((f"{zone} x{factor * 2:g}", [line for line, _ in larger]))
            result.names += panel_names(larger)
        total = len(result.names)
        sure = [name for name in result.names if is_name(name, expected, known)]
        rest = [name for name in result.names if name not in sure]
        doubt = any(_shapes(name) & others or _is_longer(name, expected) for name in result.names)
        accepted = 2 * len(sure) > total and len(sure) >= (2 if part_of_another else 1)
        if not accepted and not any(fits_another(name, expected, known) for name in rest):
            agree = len(sure) + sum(is_unsure_name(name, expected, known) for name in rest)
            clear = 1 if part_of_another else 0
            accepted = 2 * agree > total and agree >= 2 and len(sure) >= clear
        result.accepted = accepted and not doubt
        if not (result.accepted or doubt or part_of_another):
            result.accepted = _confirmed(screen, image, items, expected, known, result)
    if result.accepted and result.load is None:
        zone = (image.size[0] // 2, 0, *image.size)
        larger = _zoomed(screen, image, zone, _ZOOMS[0])
        result.readings.append((f"{zone} x{_ZOOMS[0] * 2:g}", [line for line, _ in larger]))
        result.load = _screen._find_in_positions(larger, _LOAD)
    return result
