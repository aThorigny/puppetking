"""Line numbers of TOML keys."""

from __future__ import annotations

import tomllib

import pytest

from puppetking.toml_lines import key_lines, nearest_line


def _paths(value: object, path: tuple = ()) -> set[tuple]:
    found: set[tuple] = set()
    if isinstance(value, dict):
        children = value.items()
    elif isinstance(value, list):
        children = enumerate(value)
    else:
        return found
    for key, child in children:
        found.add((*path, key))
        found |= _paths(child, (*path, key))
    return found


SAMPLE = '''\
# a comment with [brackets] and = signs
name = "a # not a comment"
save = 'C:\\path'
"quoted key" = 1
"tab\\tkey" = 2
a.b.c = 3

list = [ 1, # one ]
  2, [3,
    4], "]", { x = 1, y = "}" },
]
when = 1979-05-27 07:32:00
text = """
[[step]]
run = "not a key"
quote at the end """"
raw = \'\'\'
x = 1
\'\'\'

[[step]] # first
run = "one"
expect = [
  { reply_contains = "x" },

  { character = "player", path = ["a", 1], equals = 2 },
]

  [[step]]
[[step.expect]]
field = "gold"
[[step.expect]]
field = "stress"
[step.more]
deep = true
[other."dotted.name"]
z = -1.5e3'''


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_every_key_has_its_line(newline):
    text = SAMPLE.replace("\n", newline)
    lines = key_lines(text)
    assert _paths(tomllib.loads(text)) <= set(lines)
    source = SAMPLE.split("\n")
    for path, start in {
        ("name",): "name",
        ("quoted key",): '"quoted key"',
        ("tab\tkey",): '"tab',
        ("a", "b", "c"): "a.b.c",
        ("list", 0): "list",
        ("list", 1): "  2,",
        ("list", 2, 1): "    4]",
        ("list", 4, "y"): "    4]",
        ("raw",): "raw",
        ("step", 0): "[[step]] # first",
        ("step", 0, "run"): 'run = "one"',
        ("step", 0, "expect", 1, "path", 1): "  { character",
        ("step", 1): "  [[step]]",
        ("other", "dotted.name", "z"): "z =",
    }.items():
        assert source[lines[path] - 1].startswith(start), path
    assert lines[("step", 1, "expect", 1, "field")] == lines[("step", 1, "expect", 0, "field")] + 2


def test_empty_text():
    assert key_lines("") == {}
    assert key_lines("# only a comment") == {}


def test_nearest_line_falls_back_to_the_parent():
    lines = key_lines("a = 1\n[b]\nc = 2\n")
    assert nearest_line(lines, ("b", "c", "missing")) == 3
    assert nearest_line(lines, ("b", "missing")) == 2
    assert nearest_line(lines, ("missing",)) == 1
