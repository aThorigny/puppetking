"""What identifies the user is hidden in a text, in each way it can be written."""

from __future__ import annotations

import json
import time
import unicodedata
import urllib.parse
from pathlib import Path

import pytest

from puppetking import personal_data
from puppetking.notify import DISCORD_ENV
from puppetking.personal_data import Cleaner

SECRET = "SECRET-token_x1"  # noqa: S105 - made up


def _cleaner(monkeypatch, user: str, home: str = "C:/Users/someone", computer: str = "") -> Cleaner:
    monkeypatch.setenv("USERNAME", user)
    monkeypatch.setattr(personal_data, "_computer_names", lambda: [computer])
    monkeypatch.setattr(personal_data, "_full_name", lambda _account: "")
    monkeypatch.setattr(Path, "home", classmethod(lambda _cls: Path(home)))
    monkeypatch.setattr(Path, "resolve", lambda self, strict=False: self)
    return Cleaner(Path("D:/tests/out"), Path("D:/ck3"))


@pytest.mark.parametrize(
    ("user", "text", "expected"),
    [
        ("art", "Art started a party", "<user> started a party"),
        ("art", "art_backup art2 martial", "<user>_backup <user>2 martial"),
        ("max", "max = 3 maximum", "<user> = 3 maximum"),
        ("user", "user <user> C:\\x\\y.txt", "<user> <user> <abs>/y.txt"),
        ("x", "x = 1", "x = 1"),
        ("janedoe99", "myjanedoe99mod", "my<user>mod"),
        ("José", "jos\u00e9 Jos\\u00e9 Jos%C3%A9 Josée", "<user> <user> <user> Josée"),
        ("a.b", "a.b axb", "<user> axb"),
        ("art", r"['one\nart', 'two\tart']", r"['one\n<user>', 'two\t<user>']"),
    ],
)
def test_user_names(tmp_path, monkeypatch, user, text, expected):
    monkeypatch.setenv("USERNAME", user)
    monkeypatch.setattr(personal_data, "_computer_names", list)
    monkeypatch.setattr(Path, "home", classmethod(lambda _cls: tmp_path / user))
    assert Cleaner(tmp_path / "out", tmp_path / "ck3")(text) == expected


def test_user_folder_named_in_the_text(tmp_path):
    user_dir = tmp_path / "ck3"
    clean = Cleaner(tmp_path / "out", user_dir)
    assert clean(f"{user_dir}/logs") == "<CK3 user folder>/logs"
    assert clean(f"{user_dir}2") != "<CK3 user folder>2"


@pytest.mark.parametrize(
    "written",
    [
        "Zoé",
        "ZOÉ",
        unicodedata.normalize("NFD", "Zoé"),
        "Zoé".encode().decode("cp1252"),
        "Zoé".encode().decode("cp850"),
        "ZOÉ".encode().decode("latin-1"),
        "Zoé".encode("cp1252").decode("utf-8", "replace"),
        "Zo?",
        "Zoe",
        r"Zo\u00e9",
        r"Zo\\u00E9",
        r"Zo\xe9",
        "Zo&eacute;",
        "Zo&#233;",
        "Zo%C3%A9",
        "Zo%e9",
        "Z\0o\0é\0",
        "ZO~1",
    ],
)
def test_a_name_with_an_accent_in_every_spelling(monkeypatch, written):
    clean = _cleaner(monkeypatch, "Zoé")
    assert clean(f"by {written}!") == "by <user>!"
    assert clean(f"a%2F{written}/b") == "a%2F<user>/b"


@pytest.mark.parametrize(
    ("user", "text", "expected"),
    [
        ("jane_doe", r"jane\_doe jane-doe JaneDoe Jane%20Doe jane.doe", " ".join(["<user>"] * 5)),
        ("alan", "AlanMod myAlanMod alan's", "<user>Mod my<user>Mod <user>'s"),
        ("alan", "galant Alana", "galant Alana"),
        ("jane doe", "JANEDO~1 JANEDO~x", "<user> JANEDO~x"),
        ("Иван", "Иван Ивана ????", "<user> Ивана ????"),
    ],
)
def test_names_written_another_way(monkeypatch, user, text, expected):
    assert _cleaner(monkeypatch, user)(text) == expected


@pytest.mark.parametrize(
    "path",
    [
        r"D:\Smith, Family\private\x.txt",
        r"D:\Mods [Smith]\a\x.txt",
        r"D:\Mods (Smith, Paris)\x.txt",
        r"D:\a & b's; Smith\c\x.txt",
        r"\\?\D:\Smith\x.txt",
        r"\\SMITH-NAS\Smith\x.txt",
        "//SMITH-NAS/Smith/x.txt",
        "D:/Smith/x.txt",
        r"D:\\Smith\\x.txt",
        r"D:\\\\Smith\\\\x.txt",
        "file:///D:/Mr%20Smith/x.txt",
        "D%3A%5CSmith%5Cx.txt",
        r"C:\Users\someone\OneDrive - Smith Ltd\Therapy\x.txt",
        r"C:\USERS\SOMEONE\Therapy\x.txt",
        "c:/users/someone/Therapy/x.txt",
        r"C:\Users\smith\x.txt",
    ],
)
def test_no_folder_is_left_of_a_path(monkeypatch, path):
    clean = _cleaner(monkeypatch, "someone")
    for text in (path, f'"{path}"', f"cannot read {path}, then events/a.txt", f"[{path}]"):
        cleaned = clean(text).casefold()
        assert "smith" not in cleaned and "therapy" not in cleaned and "someone" not in cleaned
        assert "x.txt" in cleaned
    assert clean(f"cannot read {path}, then events/a.txt").endswith("x.txt, then events/a.txt")


def test_known_folders(monkeypatch):
    clean = _cleaner(monkeypatch, "someone")
    assert clean(r"kept as D:\tests\out\saves\a.ck3") == r"kept as saves\a.ck3"
    assert clean("d:/TESTS/out") == ""
    assert clean(r"D:\ck3\logs\error.log") == r"<CK3 user folder>\logs\error.log"
    assert clean(r"D:\ck3 old\logs\error.log") == "<abs>/error.log"
    assert clean(r"C:\Users\someone\a\b.txt") == "~/b.txt"
    assert clean(r"..\Users\smith\b.txt") == r"..\Users\<user>\b.txt"


@pytest.mark.parametrize(
    "text",
    [
        f"https://discord.com/api/webhooks/1/{SECRET}",
        f"HTTPS://PTB.DISCORD.COM/API/v10/WEBHOOKS/1/{SECRET}",
        f"discord.com/api/webhooks/1/{SECRET}",
        f"POST /api/webhooks/1/{SECRET} HTTP/1.1",
        f"https:\\/\\/discord.com\\/api\\/webhooks\\/1\\/{SECRET}",
        urllib.parse.quote(f"https://discord.com/api/webhooks/1/{SECRET}", safe=""),
        f"hooks.slack.com/services/T0/B0/{SECRET}",
        f"DISCORD_WEBHOOK={SECRET}",
        f"api_key = '{SECRET}'",
        f"Authorization: Bearer {SECRET}",
        f"https://jane:{SECRET}@example.org/x",
        "ghp_" + "SECRET12" * 4,
        "https://api.telegram.org/bot123456:" + "SECRET12" * 5 + "/sendMessage",
        "SECRET.person+ck3@mail.example.org",
    ],
)
def test_secrets_are_removed(monkeypatch, text):
    assert "secret1" not in _cleaner(monkeypatch, "someone")(text).casefold()
    assert "secret-" not in _cleaner(monkeypatch, "someone")(text).casefold()
    assert "secret." not in _cleaner(monkeypatch, "someone")(text).casefold()


def test_the_webhook_in_use_is_removed_even_when_it_is_cut(monkeypatch):
    monkeypatch.setenv(DISCORD_ENV, f"https://discord.com/api/webhooks/1/{SECRET}")
    assert SECRET not in _cleaner(monkeypatch, "someone")(f"webhooks/1/\n{SECRET}")


@pytest.mark.parametrize(
    "line",
    [
        'Error: "Unknown effect: x, near line: 2" in file: "common/scripted_effects/a b.txt"',
        "  Script location: file: events/my.txt line: 12 (my.1:option)",
        "Unexpected token: has_trait_xp_2, near line: 14",
        "secret_type = secret_lover_2_type",
        "[03:56:42][E][jomini_script_system.cpp:307]: Script system error!",
        "My Mod|mod/my_mod.mod|Enabled",
        "See https://github.com/aThorigny/puppetking/blob/main/docs/faq.md",
        "CK3 version: 1.21.1.1",
    ],
)
def test_what_explains_the_problem_is_kept(monkeypatch, line):
    assert _cleaner(monkeypatch, "someone")(line) == line


def test_steam_ids(monkeypatch):
    clean = _cleaner(monkeypatch, "someone")
    text = "76561198000000001 STEAM_0:1:12345 [U:1:12345] userdata/12345/1158310"
    assert clean(text) == "<steam id> <steam id> <steam id> userdata/<steam id>/1158310"
    assert json.loads(clean.json('{"id": 76561198000000001, "n": 3, "ok": true}')) == {
        "id": "<steam id>",
        "n": 3,
        "ok": True,
    }


def test_two_keys_of_a_json_file_can_become_the_same(monkeypatch):
    cleaned = _cleaner(monkeypatch, "zoe").json('{"zoe": 1, "ZOE": 2}')
    assert json.loads(cleaned) == {"<user>": 1, "<user> (2)": 2}


def test_the_name_of_the_sign_in_screen_is_hidden_too(monkeypatch, tmp_path):
    monkeypatch.setenv("USERNAME", "janed")
    monkeypatch.setattr(personal_data, "_full_name", lambda _account: "Jane van Doering")
    clean = Cleaner(tmp_path / "out", tmp_path / "ck3")
    assert clean("Jane van Doering, Doering's mod") == "<user>, <user>'s mod"


def test_long_lines_are_cleaned_quickly(monkeypatch):
    clean = _cleaner(monkeypatch, "Zoé Müller", computer="ZOE-PC")
    started = time.monotonic()
    for text in ("a " * 50_000, "C:/a b" * 20_000, "~/" * 50_000, "x@" * 50_000, "\\" * 50_000):
        clean(text)
    assert time.monotonic() - started < 20
