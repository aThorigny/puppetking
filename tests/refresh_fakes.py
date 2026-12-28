"""A fake game that reads the changed files of a mod again, as CK3 1.21.2 did (measured)."""

from __future__ import annotations

import os
import re
import time
from pathlib import Path

from puppetking import mod_refresh
from puppetking.debug_log import DebugLog
from puppetking.error_log_probe import ErrorLog
from puppetking.game import Game
from puppetking.guardian import Guardian

EVENT = "events/my_events.txt"
EFFECT = "common/scripted_effects/my_effects.txt"
ON_ACTION = "common/on_action/my_on_actions.txt"
TEXT = "localization/english/my_l_english.yml"
WINDOW = "gui/my_window.gui"
FILES = {
    EVENT: "namespace = my\nmy.1 = {\n\timmediate = { add_gold = 1 }\n}\n",
    EFFECT: "my_effect = {\n\tadd_gold = 1\n}\n",
    "common/scripted_triggers/my_triggers.txt": "my_trigger = { gold > 1 }\n",
    "common/decisions/my_decisions.txt": "my_decision = { is_shown = { always = yes } }\n",
    ON_ACTION: "my_action = { effect = { my_effect = yes } }\n",
    TEXT: 'l_english:\n my_title: "Title"\n',
    WINDOW: 'window = {\n\tname = "my_window"\n}\n',
    "common/traits/my_traits.txt": "my_trait = { }\n",
    "descriptor.mod": 'name="My mod"\n',
    "README.md": "My mod\n",
}


def write_file(path: Path, text: str) -> None:
    """Write in the file itself, as most editors do: it keeps its identity."""
    path.parent.mkdir(parents=True, exist_ok=True)
    before = path.stat() if path.exists() else None
    with path.open("r+b" if before else "wb") as file:
        file.write(text.encode("utf-8"))
        file.truncate()
    if before is not None and path.stat().st_mtime_ns == before.st_mtime_ns:
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns + 1000))


def make_mod(user_dir: Path, name: str = "my_mod", files: dict[str, str] | None = None) -> Path:
    folder = user_dir / "mod" / name
    for file, text in (FILES if files is None else files).items():
        write_file(folder / file, text)
    write_file(user_dir / "mod" / f"{name}.mod", f'name="{name}"\npath="mod/{name}"\n')
    return folder


class Process:
    pid = 1234
    returncode: int | None = None

    def poll(self) -> int | None:
        return self.returncode


class ReadingGame(Game):
    """The real ``Game``, with a console that answers and a game that reads the mod again.

    ``deaf`` are files that the game never reads again, and ``silent`` stops ``debug.log``.
    """

    def __init__(self, tmp_path: Path, monkeypatch, mods: tuple[str, ...] = ("mod/my_mod.mod",)):
        self.user = tmp_path / "ck3"
        logs = self.user / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        for name in ("debug.log", "error.log"):
            (logs / name).write_bytes(b"")
        super().__init__(
            Process(),
            DebugLog(logs / "debug.log"),
            Guardian(self.user, tmp_path / "backups"),
            tmp_path / "out",
            "1066.9.15",
            error_log=ErrorLog(logs / "error.log"),
        )
        self._mod_files = mod_refresh.ModFiles(self.user, mods, skip=[self.output])
        self.folder = self.user / "mod" / "my_mod"
        self.deaf: set[str] = set()
        self.silent = False
        self.mistakes: dict[str, str] = {}  # text in a file: line written in error.log
        self.during_wait: list = []  # called one by one, as time passes
        self.typed: list[str] = []
        self.now = 1000.0
        self._read = self._times()
        monkeypatch.setattr(mod_refresh.time, "monotonic", lambda: self.now)
        monkeypatch.setattr(mod_refresh.time, "sleep", self.sleep)

    def _times(self) -> dict[Path, int]:
        return {
            path: path.stat().st_mtime_ns
            for path in (self.user / "mod").rglob("*")
            if path.is_file()
        }

    def sleep(self, seconds: float) -> None:
        self.now += seconds
        if self.during_wait:
            self.during_wait.pop(0)()
        self.read_again()

    def write_log(self, name: str, text: str, at: float | None = None) -> None:
        stamp = time.strftime("[%H:%M:%S]", time.localtime(at))
        with (self.user / "logs" / name).open("ab") as file:
            file.write(f"{stamp}{text}\n".encode())

    def debug(self, text: str) -> None:
        if not self.silent:
            self.write_log("debug.log", f"[D]{text}")

    def read_again(self) -> None:
        times = self._times()
        changed = [path for path in times if times[path] != self._read.get(path)]
        self._read = times
        for path in changed:
            file = path.relative_to(self.folder).as_posix() if self.folder in path.parents else ""
            if file in self.deaf:
                continue
            text = path.read_text(encoding="utf-8")
            for mistake, line in self.mistakes.items():
                if mistake in text:
                    self.write_log("error.log", line)
            if file.startswith("events/"):
                self.debug(f"[jomini_eventmanager.cpp:621]: Loaded [2] events from '{file}' ")
            elif file.startswith("common/on_action/"):
                self.debug("[onaction.cpp:482]: >>> Total of : 1068")
            elif file.startswith("localization/"):
                self.debug("[localize.cpp:2317]: Reloaded localization")
            elif file.startswith("gui/"):
                done = f'[LoadAssetsGUI] Loading of "{file}" is complete'
                self.debug(f"[pdx_gui_assetfactory.cpp:689]: {done}")

    def _run(self, command: str, timeout: float = 15, probe: bool = False) -> None:
        self._ensure_alive()
        self.typed.append(command)
        self.debug(f"[console.cpp:1164]: Running console command: {command}")
        name = re.fullmatch(r"run (\S+)", command)
        if name:
            for said in re.findall(
                r'error_log = "([^"]+)"', (self.user / "run" / name[1]).read_text("utf-8-sig")
            ):
                self.write_log("error.log", f"[E][jomini_effect_impl.cpp:444]: file: x: {said}")
