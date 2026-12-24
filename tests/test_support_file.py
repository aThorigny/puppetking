"""The ``support-file`` command, on temporary folders and without the game."""

from __future__ import annotations

import json
import os
import time
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from puppetking import __main__ as cli_mod
from puppetking import game as game_mod
from puppetking import personal_data, support_file
from puppetking.__main__ import main
from puppetking.guardian import ProcessId

WEBHOOK = "https://discord.com/api/webhooks/1234/SECRET-token_x"
USER = "Jane Doe"
COMPUTER = "JANE-PC"


class Run:
    """The output folder of a run that ended, and the CK3 user folder with its logs."""

    def __init__(self, root: Path) -> None:
        self.home = root / "Users" / USER
        self.user = self.home / "Documents" / "Paradox Interactive" / "Crusader Kings III"
        self.logs = self.user / "logs"
        self.output = self.home / "tests" / "my_mod"
        self.work = root / "work"
        for folder in (self.logs, self.output, self.work):
            folder.mkdir(parents=True)
        self.launched = datetime.now().replace(microsecond=0) - timedelta(minutes=10)
        self.write(
            self.output / "pilot_log.txt",
            f"[{self.launched:%Y-%m-%d %H:%M:%S}] CK3 version: 1.21.2\n"
            f"[{self.launched:%Y-%m-%d %H:%M:%S}] kept as {self.output / 'a.ck3'}\n",
        )
        self.write(self.output / "report.md", f"# Report\n\n{self.home}\\notes.txt\n")
        self.game_logs(self.launched + timedelta(seconds=15))

    @staticmethod
    def write(path: Path, text: str) -> None:
        path.write_text(text, encoding="utf-8")

    def game_logs(self, start: datetime, folder: Path | None = None) -> None:
        clock = f"[{start:%H:%M:%S}]"
        self.write(
            (folder or self.logs) / "debug.log",
            f"{clock}[D][a.cpp:1]: Log start\n"
            f"{clock}[D][mod.cpp:2]: My Mod|mod/my_mod.mod|Enabled\n"
            f"{clock}[D][mod.cpp:2]: Old Mod|mod/old.mod|Disabled\n",
        )
        self.write((folder or self.logs) / "error.log", f"{clock}[E][b.cpp:3]: Unknown trigger\n")
        end = (start + timedelta(minutes=2)).timestamp()
        for name in ("debug.log", "error.log"):
            os.utime((folder or self.logs) / name, (end, end))


@pytest.fixture
def run(tmp_path, monkeypatch) -> Run:
    made = Run(tmp_path)
    monkeypatch.chdir(made.work)
    monkeypatch.delenv("CK3_USER_DIR", raising=False)
    monkeypatch.setenv("USERNAME", "janed")
    monkeypatch.setenv("COMPUTERNAME", COMPUTER)
    monkeypatch.setenv("USERDOMAIN", COMPUTER)
    monkeypatch.setattr(personal_data.platform, "node", lambda: COMPUTER)
    monkeypatch.setattr(Path, "home", classmethod(lambda _cls: made.home))
    monkeypatch.setattr(game_mod, "default_user_dir", lambda: made.user)
    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)
    monkeypatch.setattr(game_mod, "find_exe", lambda: made.home / "Steam" / "ck3.exe")
    return made


def _zip(path: Path) -> dict[str, str]:
    with zipfile.ZipFile(path) as archive:
        return {name: archive.read(name).decode("utf-8") for name in archive.namelist()}


def _support(run: Run, *options: str) -> dict[str, str]:
    assert main(["support-file", str(run.output), *options]) == 0
    return _zip(run.work / "puppetking-support.zip")


def _refused(run: Run, capsys, folder: Path | None = None, *options: str) -> str:
    assert main(["support-file", str(folder or run.output), *options]) == 1
    assert not list(run.work.iterdir())
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Nothing was written." in captured.err
    return captured.err


def test_files_of_the_zip(run, capsys):
    files = _support(run)
    assert list(files) == [
        "doctor.txt",
        "pilot_log.txt",
        "report.md",
        "error.log",
        "debug.log",
        "mods.txt",
        "contents.txt",
    ]
    assert "[OK     ] user directory: <CK3 user folder>" in files["doctor.txt"]
    assert files["mods.txt"] == "My Mod|mod/my_mod.mod|Enabled\n"
    assert "Unknown trigger" in files["error.log"]
    assert "results.json (written by pytest only)" in files["contents.txt"]
    assert "Notice" not in files["contents.txt"]

    out = capsys.readouterr().out
    assert str(run.work / "puppetking-support.zip") in out
    for line in files["contents.txt"].splitlines():
        assert line in out
    assert "Nothing was sent. BEFORE YOU SHARE IT, open it and read each file." in out


def test_personal_data_is_hidden_in_every_file(run):
    folder = str(run.home)
    forms = [
        folder,
        folder.replace("\\", "/"),
        folder.replace("\\", "\\\\"),
        folder.upper(),
        folder.lower().replace("\\", "/"),
        str(run.user / "mod" / "x.mod"),
        run.user.as_posix().upper() + "/save games/campaign.ck3",
        "D:/Backup/jane doe/file.txt",
        r"\\JANE-PC\share\Jane Doe\file.txt",
    ]
    text = "\n".join(
        [*forms, f'"{folder}\\x.txt"', "by janed", "JANED_mod", "jane-pc:80", "Jane%20Doe", WEBHOOK]
        + [WEBHOOK.replace("/", "\\/"), "discord.com/api/webhooks/1234/SECRET", "76561198000000001"]
    )
    for name in ("pilot_log.txt", "report.md"):
        with (run.output / name).open("a", encoding="utf-8") as f:
            f.write(text + "\n")
    data = {"mods": [text], "error": text}
    run.write(run.output / "results.json", json.dumps(data, indent=1))
    for name in ("error.log", "debug.log"):
        with (run.logs / name).open("a", encoding="utf-8") as f:
            f.write(text + f"\n{USER}'s Mod|mod/janed.mod|Enabled\n")

    files = _support(run)
    assert "results.json" in files
    for name, content in files.items():
        lowered = content.casefold()
        for secret in ("jane", "secret", "webhooks/", "7656119"):
            assert secret not in lowered, (name, secret)
    json.loads(files["results.json"])
    assert "<CK3 user folder>/mod/x.mod" in files["error.log"].replace("\\", "/")
    assert "by <user>" in files["error.log"]
    assert "<computer>" in files["error.log"]
    assert "<webhook removed>" in files["error.log"]
    assert "<user>'s Mod|mod/<user>.mod|Enabled" in files["mods.txt"]


def test_only_the_end_of_a_large_debug_log(run):
    start = run.launched + timedelta(seconds=15)
    run.write(
        run.logs / "debug.log",
        f"[{start:%H:%M:%S}][D][mod.cpp:2]: Early|mod\\early.mod|Enabled\n"
        + "".join(f"line {number}\n" for number in range(50_000)),
    )
    files = _support(run)
    lines = files["debug.log"].splitlines()
    assert (len(lines), lines[0], lines[-1]) == (2000, "line 48000", "line 49999")
    assert files["mods.txt"] == "Early|mod\\early.mod|Enabled\n"
    assert "last 2000 lines" in files["contents.txt"]


def test_large_logs_are_cleaned_quickly(run):
    line = "[12:00:00][E][pdx.cpp:1]: Error: 'x' in file: \"events/a b/c.txt\" near line: 12, a/b\n"
    run.write(run.logs / "error.log", line * 50_000)
    started = time.monotonic()
    _support(run)
    assert time.monotonic() - started < 60


def test_the_middle_of_a_huge_error_log_is_left_out(run, monkeypatch):
    monkeypatch.setattr(support_file, "ERROR_LINES", 3)
    run.write(run.logs / "error.log", "".join(f"line {number}\n" for number in range(10)))
    files = _support(run)
    assert files["error.log"].splitlines() == [
        "line 0",
        "line 1",
        "line 2",
        "[... 4 lines left out here ...]",
        "line 7",
        "line 8",
        "line 9",
    ]
    assert "without 4 lines in the middle" in files["contents.txt"]
    run.write(run.logs / "error.log", "".join(f"line {number}\n" for number in range(6)))
    (run.work / "puppetking-support.zip").unlink()
    assert len(_support(run)["error.log"].splitlines()) == 6


@pytest.mark.parametrize("encoding", ["utf-8-sig", "utf-16", "utf-16-le", "utf-16-be", "cp1252"])
def test_names_are_hidden_whatever_the_encoding_of_the_file(run, monkeypatch, encoding):
    monkeypatch.setenv("USERNAME", "Zoé")
    text = "[12:00:00][E][a.cpp:1]: by Zoé in C:\\Users\\Zoé\\x.txt\r\n"
    for path in (run.logs / "error.log", run.logs / "debug.log", run.output / "report.md"):
        path.write_bytes(text.encode(encoding))
    files = _support(run)
    for name in ("error.log", "debug.log", "report.md"):
        assert files[name] == "[12:00:00][E][a.cpp:1]: by <user> in <abs>/x.txt\n"


def test_logs_of_a_later_game(run, capsys):
    run.game_logs(run.launched + timedelta(minutes=5))
    files = _support(run)
    assert "Notice: error.log, debug.log and mods.txt come from a later game" in files[
        "contents.txt"
    ]
    assert "later game" in capsys.readouterr().out


def test_logs_of_an_earlier_game(run):
    run.game_logs(run.launched - timedelta(hours=2))
    assert "earlier game" in _support(run)["contents.txt"]


def test_a_long_run_is_not_a_later_game(run):
    """The logs go on well after the last line of pilot_log.txt, and past midnight."""
    launched = datetime.now().replace(microsecond=0) - timedelta(hours=20)
    run.write(
        run.output / "pilot_log.txt", f"[{launched:%Y-%m-%d %H:%M:%S}] CK3 version: 1.21.2\n"
    )
    run.game_logs(launched + timedelta(seconds=15))
    os.utime(run.logs / "debug.log")
    assert "Notice" not in _support(run)["contents.txt"]


@pytest.mark.parametrize(("after", "later"), [(3600, True), (0, False)])
def test_without_a_known_launch_the_dates_of_the_files_decide(run, after, later):
    run.write(run.output / "pilot_log.txt", "[no date] nothing\n")
    end = time.time() - 7200
    for path in run.output.iterdir():
        os.utime(path, (end, end))
    for path in run.logs.iterdir():
        os.utime(path, (end + after, end + after))
    assert ("later game" in _support(run)["contents.txt"]) is later


def test_logs_kept_in_the_folder_of_the_run_come_first(run):
    run.game_logs(run.launched, run.output)
    run.write(run.output / "error.log", "kept by the errors command\n")
    run.game_logs(run.launched + timedelta(minutes=5))
    files = _support(run)
    assert files["error.log"] == "kept by the errors command\n"
    assert "from the folder of the run" in files["contents.txt"]
    assert "Notice" not in files["contents.txt"]


def test_missing_files_are_listed(run, capsys):
    for path in run.logs.iterdir():
        path.unlink()
    (run.output / "report.md").unlink()
    files = _support(run)
    assert list(files) == ["doctor.txt", "pilot_log.txt", "contents.txt"]
    missing = files["contents.txt"].split("Not found:")[1]
    for name in ("report.md", "results.json", "error.log", "debug.log", "mods.txt"):
        assert name in missing


def test_a_file_that_cannot_be_read_does_not_stop_the_command(run, monkeypatch):
    real = Path.open

    def refuse(self, *args, **kwargs):
        if self.name == "report.md":
            raise PermissionError(13, "Permission denied", str(self))
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", refuse)
    files = _support(run)
    assert "report.md: cannot be read (Permission denied)" in files["contents.txt"]


def test_damaged_results_are_cleaned_as_text(run):
    run.write(run.output / "results.json", f'{{"error": "by {USER}\\njaned')
    assert _support(run)["results.json"] == '{"error": "by <user>\\n<user>\n'


def test_doctor_that_stops_does_not_stop_the_command(run, monkeypatch):
    def doctor(out, _user_dir):
        out.write("first line\n")
        raise RuntimeError(f"secret of {USER}")

    monkeypatch.setattr(cli_mod, "run_doctor", doctor)
    files = _support(run)
    assert files["doctor.txt"] == "first line\n"
    assert "the check stopped (RuntimeError)" in files["contents.txt"]


def test_no_save_no_image_and_no_html(run):
    (run.output / "captures").mkdir()
    for name in ("after.ck3", "after.ck3.gz", "report.html", "captures/a.png", "status.json"):
        (run.output / name).write_bytes(b"private")
    files = _support(run)
    assert all(Path(name).suffix in (".txt", ".md", ".log", ".json") for name in files)
    assert "private" not in "".join(files.values())


def test_refused_while_the_run_is_going_on(run, capsys):
    me = ProcessId.current()
    backup = run.output / "_guardian_backup"
    backup.mkdir()
    snapshot = {"session": {"pid": me.pid, "start": me.start}}
    run.write(backup / "snapshot.json", json.dumps(snapshot))
    assert "still going on" in _refused(run, capsys)

    # A run that was killed left the same folder: this is when a report is most useful.
    snapshot["session"]["start"] = 1.0
    run.write(backup / "snapshot.json", json.dumps(snapshot))
    _support(run)


def test_refused_while_a_series_is_going_on(run, capsys):
    me = ProcessId.current()
    status = {"state": "running", "pid": me.pid, "pid_started": me.start}
    run.write(run.output / "status.json", json.dumps(status))
    assert "still going on" in _refused(run, capsys)
    run.write(run.output / "status.json", json.dumps(status | {"state": "finished"}))
    _support(run)


def test_never_replaces_a_file(run):
    (run.work / "puppetking-support.zip").write_bytes(b"mine")
    assert main(["support-file", str(run.output)]) == 0
    assert main(["support-file", str(run.output)]) == 0
    assert (run.work / "puppetking-support.zip").read_bytes() == b"mine"
    assert "doctor.txt" in _zip(run.work / "puppetking-support-2.zip")
    assert "doctor.txt" in _zip(run.work / "puppetking-support-3.zip")


def test_folders_that_are_not_a_run(run, capsys):
    assert "no such folder" in _refused(run, capsys, run.home / "typo")
    err = _refused(run, capsys, run.output.parent)
    assert "holds several runs" in err
    assert str(run.output) in err
    assert "pilot_log.txt or report.md" in _refused(run, capsys, run.user)


def test_another_user_folder(run, capsys, tmp_path):
    other = tmp_path / "other"
    (other / "logs").mkdir(parents=True)
    run.write(other / "logs" / "error.log", "other folder\n")
    files = _support(run, "--user-dir", str(other))
    assert files["error.log"] == "other folder\n"
    assert "[OK     ] user directory: <CK3 user folder>" in files["doctor.txt"]

    (run.work / "puppetking-support.zip").unlink()
    capsys.readouterr()
    err = _refused(run, capsys, None, "--user-dir", str(tmp_path / "typo"))
    assert "CK3 user folder not found" in err
