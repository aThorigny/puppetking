"""Hide what identifies the user in a text meant to be shared.

Used by ``support-file``. A name can be written in many ways in a log: with other slashes, in
JSON, in a web address, or in another encoding. All of them are looked for, because a log that
is harder to read is better than a name left in it. Pure Python: nothing here needs Windows.
"""

from __future__ import annotations

import html.entities
import json
import os
import platform
import re
import unicodedata
import urllib.parse
from collections.abc import Iterable, Iterator
from contextlib import suppress
from pathlib import Path

from .notify import DISCORD_ENV, WEBHOOK_LABEL, hide_webhooks

USER_LABEL = "<user>"
COMPUTER_LABEL = "<computer>"
USER_FOLDER_LABEL = "<CK3 user folder>"
STEAM_LABEL = "<steam id>"
EMAIL_LABEL = "<email>"
SECRET_LABEL = "<secret removed>"  # noqa: S105 - a label, not a secret
_LABELS = (
    USER_LABEL,
    COMPUTER_LABEL,
    USER_FOLDER_LABEL,
    STEAM_LABEL,
    EMAIL_LABEL,
    SECRET_LABEL,
    WEBHOOK_LABEL,
    "<abs>",
)

# From this length, a name is also hidden inside a longer word ("xjanedoe_mod").
_LONG_NAME = 6

# --- secrets and ids -------------------------------------------------------------
_SECRET_RE = re.compile(
    r"""\bgh[opsur]_\w{20,}|\bgithub_pat_\w{20,}|\bxox[a-z]-[\w-]{10,}|\bsk-[\w-]{20,}"""
    r"""|\bpypi-[\w-]{20,}|\beyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]*"""
    r"""|\b[\w-]{23,28}\.[\w-]{6,7}\.[\w-]{27,}"""
    r"""|(?<=bot)\d{6,}:[\w-]{30,}"""
    r"""|(?<=bearer )[\w.~+/=-]{8,}"""
    r"""|(?<=://)[^\s/:@]{1,100}:[^\s/@]{1,200}(?=@)""",
    re.IGNORECASE,
)
_NAMED_SECRET_RE = re.compile(
    # With a digit: "secret_type = secret_lover_type" is a line of a mod.
    r"""((?:webhook|passw(?:or)?d|api_?key|_secret|token)\w{0,20}["']?\s{0,3}=\s{0,3}["']?)"""
    r"""(?=[a-z_.~+/-]{0,200}\d)[\w.~+/-]{12,}""",
    re.IGNORECASE,
)
_EMAIL_RE = re.compile(r"(?<![\w.+-])[\w.+-]{1,64}@[\w-]{1,63}(?:\.[\w-]{1,63}){1,5}")
_STEAM_ID_RE = re.compile(
    r"(?<!\d)7656119\d{10}(?!\d)|\bSTEAM_\d:\d:\d+|\[U:1:\d+\]|(?<=userdata[\\/])\d+",
    re.IGNORECASE,
)

# --- folders ---------------------------------------------------------------------
_SEP = r"(?:[\\/]|%5C|%2F)+"
_NOT_IN_NAME = r"\\/:*?\"<>|\r\n"
_FILE_END = (
    r"\.(?:ck3|csv|exe|gui|html|json|log|md|mod|png|py|toml|txt|yml|zip)(?=[\s,;:)\]}'\"`])"
)
# Every character that Windows accepts in the name of a folder. A name that ends like a file
# ends the path: what follows is text.
_FOLDER = rf"(?:(?!{_FILE_END}|%5C|%2F)[^{_NOT_IN_NAME}])+"
_LAST = r"(?:(?!%5C|%2F)[^\s'\"`()\[\]{}<>,;:*?|\\/])*"
_START = (
    r"(?:(?<![A-Za-z0-9_])[A-Za-z](?::|%3A)(?=[\\/]|%5C|%2F)"
    r"|(?<![\w\\/:])(?:\\\\+|//)(?=\w)"
    r"|(?P<home>~)(?=[\\/]|%5C|%2F))"
)
_QUOTED_PATH_RE = re.compile(
    rf"""(?<=(["'])){_START}(?:(?!\1)[^:*?<>|\r\n])*(?=\1)""", re.IGNORECASE
)
_PATH_RE = re.compile(rf"{_START}(?:{_SEP})?(?:{_FOLDER}{_SEP})*{_LAST}", re.IGNORECASE)
_ACCOUNT_RE = re.compile(
    rf"((?:[\\/]|%5C|%2F)(?:Users|home){_SEP})"
    rf"(?:{_FOLDER}(?=[\\/]|%5C|%2F)|(?:(?!%5C|%2F)[^\s{_NOT_IN_NAME}])+)",
    re.IGNORECASE,
)


def _short_path(match: re.Match[str]) -> str:
    """Keep only the last name of a path: the folders above it are personal."""
    start = "~" if match.group("home") else "<abs>"
    parts = [part for part in re.split(_SEP, match.group(0), flags=re.IGNORECASE) if part]
    return start if len(parts) < 2 else f"{start}/{parts[-1]}"


# --- names -----------------------------------------------------------------------
def _computer_names() -> list[str]:
    # USERDOMAIN is the computer name on a home computer, and the company on a work one.
    node = platform.node()
    variables = ("COMPUTERNAME", "USERDOMAIN", "USERDOMAIN_ROAMINGPROFILE", "USERDNSDOMAIN")
    return [*(os.environ.get(name, "") for name in variables), node, node.split(".")[0]]


def _full_name(account: str) -> str:
    """The name shown on the sign-in screen, or ``""``: the account can be named otherwise."""
    if not account or os.name != "nt":
        return ""
    import ctypes

    class UserInfo(ctypes.Structure):  # USER_INFO_10
        _fields_ = [
            (name, ctypes.c_wchar_p) for name in ("name", "comment", "usr_comment", "full_name")
        ]

    with suppress(OSError, AttributeError, ValueError):
        netapi = ctypes.WinDLL("netapi32")
        netapi.NetUserGetInfo.argtypes = (
            ctypes.c_wchar_p,
            ctypes.c_wchar_p,
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.POINTER(UserInfo)),
        )
        netapi.NetApiBufferFree.argtypes = (ctypes.c_void_p,)
        info = ctypes.POINTER(UserInfo)()
        if netapi.NetUserGetInfo(None, account, 10, ctypes.byref(info)) == 0 and info:
            try:
                return info.contents.full_name or ""
            finally:
                netapi.NetApiBufferFree(info)
    return ""


def _user_names(user_dir: Path) -> list[str]:
    account = os.environ.get("USERNAME", "")
    names = [account, Path.home().name]
    parts = Path(os.path.abspath(user_dir)).parts
    # The folder of the user can have another name than the account.
    names += [parts[i + 1] for i, part in enumerate(parts[:-1]) if part.casefold() == "users"]
    full = _full_name(account)
    return [*names, full, *(word for word in full.split() if len(word) > 2)]


def _spelled_char(char: str, lossy: bool) -> str:
    """Pattern of one character that is not ASCII, in the encodings that a log can go through."""
    found: set[str] = set()
    for form in {char, char.lower(), char.upper()}:
        found.add(re.escape(form))
        plain = unicodedata.normalize("NFD", form)
        if plain[0].isascii():
            found.add(re.escape(plain[0]))
        data = form.encode("utf-8")
        found.add(re.escape(urllib.parse.quote(data)))
        for wrong in ("cp1252", "latin-1", "cp850", "cp437"):
            with suppress(UnicodeDecodeError):  # UTF-8 read as something else
                found.add(re.escape(unicodedata.normalize("NFC", data.decode(wrong))))
            with suppress(UnicodeEncodeError):
                found.add(re.escape(urllib.parse.quote(form.encode(wrong))))
        for code in map(ord, form):
            found |= {rf"\\+u0*{code:x}", rf"\\+x{code:x}", rf"&\#0*{code};", rf"&\#x0*{code:x};"}
            if code in html.entities.codepoint2name:
                found.add(f"&{html.entities.codepoint2name[code]};")
    if lossy:
        found |= {"\ufffd{1,3}", r"\?{1,2}"}
    return f"(?:{'|'.join(sorted(found, key=len, reverse=True))})"


def _spelled(name: str) -> str:
    """Pattern of ``name`` as written in a text, in JSON, in Markdown or in a web address."""
    name = unicodedata.normalize("NFC", name)
    letters = sum(char.isalnum() for char in name)
    lossy = sum(char.isascii() for char in name) >= 2
    gap = "*" if letters >= 5 else "+"
    pattern = ""
    for piece in re.findall(r"[ _.+-]+|.", name, re.DOTALL):
        if piece[0] in " _.+-":  # "jane_doe" is also "jane\_doe", "jane.doe" and "JaneDoe"
            pattern += rf"(?:\\*[ _.+-]|%(?:20|2[BDE]|5F)){gap}"
        elif piece.isascii():
            code = f"%{ord(piece):02X}"
            pattern += re.escape(piece) if piece.isalnum() else f"(?:{re.escape(piece)}|{code})"
        else:
            pattern += _spelled_char(piece, lossy)
    return pattern


_LETTER = r"[^\W\d_]"
_CAMEL = r"(?-i:(?<=[a-zß-öø-ÿ])(?=[A-ZÀ-ÖØ-Þ]))"
# After "\n" written as two characters or "%2F", a name does start a word. So does "myAlan".
_WORD_START = (
    rf"(?:(?<!{_LETTER})|(?<=\\[nrt])|(?<=%[0-9a-f]{{2}})|(?<=\\u[0-9a-f]{{4}})|{_CAMEL})"
)
_WORD_END = rf"(?:(?!{_LETTER})|{_CAMEL})"


def _word(name: str) -> str:
    """Pattern of a name: a short one only counts as a word of its own ("art", not "party")."""
    whole = _spelled(name)
    if len(name) < _LONG_NAME:
        whole = f"{_WORD_START}{whole}{_WORD_END}"
    # Name of a folder in the old 8.3 form: JANEDO~1.
    bare = re.sub(r"[ .]", "", name)
    short = {re.escape(form[:6]) for form in (bare, re.sub(r"[^\x21-\x7e]", "", bare)) if form}
    return f"{whole}|(?:{'|'.join(sorted(short))})~\\d"


def _folder_pattern(folder: Path) -> str:
    """Pattern of ``folder``, with any slashes and any spelling of its names."""
    found = []
    for path in dict.fromkeys((folder, folder.resolve())):
        parts = path.as_posix().rstrip("/").split("/")
        found.append(_SEP.join(_spelled(part) for part in parts))
    return f"(?<![A-Za-z0-9_])(?:{'|'.join(found)})(?![\\w-]|\\.\\w| [\\w-]+[\\\\/])"


class Cleaner:
    """Replaces what identifies the user in a text.

    A short name is only replaced as a word of its own: a user called Art must not turn "party"
    into something else. It is replaced even where it means something else.
    """

    def __init__(self, output: Path, user_dir: Path) -> None:
        self._folders = [
            (re.compile(_folder_pattern(Path(folder)) + after, re.IGNORECASE), label)
            for folder, after, label in (
                # One can hold the other: the longest first.
                *sorted(
                    ((output, f"(?:{_SEP})?", ""), (user_dir, "", USER_FOLDER_LABEL)),
                    key=lambda item: -len(str(item[0])),
                ),
                (Path.home(), "", "~"),
            )
        ]
        # The labels come first, so that a user called "user" does not change them.
        labels = f"(?P<label>{'|'.join(map(re.escape, _LABELS))})"
        words: dict[str, str] = {}
        for label, names in (
            (COMPUTER_LABEL, _computer_names()),
            (USER_LABEL, _user_names(user_dir)),
        ):
            for name in names:
                if len(name.strip()) > 1:
                    words[name.strip().casefold()] = label
        ordered = sorted(words, key=len, reverse=True)
        groups = [
            "|".join(_word(name) for name in ordered if words[name] == label)
            for label in (USER_LABEL, COMPUTER_LABEL)
        ]
        pattern = labels
        for group, alternatives in zip(("user", "computer"), groups, strict=True):
            if alternatives:
                pattern += f"|(?P<{group}>{alternatives})"
        self._words = re.compile(pattern, re.IGNORECASE)
        webhook = os.environ.get(DISCORD_ENV, "").strip().rstrip("/").rsplit("/", 1)[-1]
        self._webhook = webhook if len(webhook) > 7 else ""

    @staticmethod
    def _label(match: re.Match[str]) -> str:
        if match.lastgroup == "label":
            return match.group(0)
        return USER_LABEL if match.lastgroup == "user" else COMPUTER_LABEL

    def __call__(self, text: str) -> str:
        text = hide_webhooks(unicodedata.normalize("NFC", text.replace("\0", "")))
        if self._webhook:  # even cut from its address
            text = text.replace(self._webhook, WEBHOOK_LABEL)
        text = _SECRET_RE.sub(SECRET_LABEL, text)
        text = _NAMED_SECRET_RE.sub(rf"\1{SECRET_LABEL}", text)
        text = _EMAIL_RE.sub(EMAIL_LABEL, text)
        text = _STEAM_ID_RE.sub(STEAM_LABEL, text)
        for pattern, label in self._folders:
            text = pattern.sub(label, text)
        text = _QUOTED_PATH_RE.sub(_short_path, text)
        text = _PATH_RE.sub(_short_path, text)
        text = _ACCOUNT_RE.sub(rf"\1{USER_LABEL}", text)
        return self._words.sub(self._label, text)

    def json(self, text: str) -> str:
        """Clean each text of a JSON file, or the file as it is when it is damaged."""

        def clean(value: object) -> object:
            if isinstance(value, str):
                return self(value)
            if isinstance(value, int) and _STEAM_ID_RE.fullmatch(str(value)):
                return STEAM_LABEL
            if isinstance(value, list):
                return [clean(item) for item in value]
            if isinstance(value, dict):
                cleaned: dict[str, object] = {}
                for key, item in value.items():
                    name = shown = self(key)
                    number = 1
                    while shown in cleaned:
                        number += 1
                        shown = f"{name} ({number})"
                    cleaned[shown] = clean(item)
                return cleaned
            return value

        try:
            return json.dumps(clean(json.loads(text)), indent=1, ensure_ascii=False) + "\n"
        except (ValueError, RecursionError):
            return self(text)


# --- reading ---------------------------------------------------------------------
def _decoded(lines: Iterable[bytes]) -> Iterator[str]:
    for number, raw in enumerate(lines):
        if number == 0:
            raw = raw.removeprefix(b"\xef\xbb\xbf")
        try:
            line = raw.decode("utf-8")
        except UnicodeDecodeError:  # written with the code page of Windows
            line = raw.decode("cp1252", "replace")
        yield line.rstrip("\r\n")


def read_lines(path: Path) -> Iterator[str]:
    """Yield the lines of a text file, without line ends, whatever its encoding.

    A file read with the wrong encoding would show a name with an accent in a form that nobody
    looks for. PowerShell writes UTF-16 when the output of a command is sent to a file.
    """
    with path.open("rb") as f:
        start = f.read(4096)
        f.seek(0)
        if start.startswith((b"\xff\xfe", b"\xfe\xff")) or start.count(0) > len(start) // 4:
            if start.startswith((b"\xff\xfe", b"\xfe\xff")):
                encoding = "utf-16"
            else:
                encoding = "utf-16-le" if start[1:2] == b"\0" else "utf-16-be"
            for line in f.read().decode(encoding, "replace").splitlines():
                yield line
            return
        yield from _decoded(f)


__all__ = ["Cleaner", "read_lines"]
