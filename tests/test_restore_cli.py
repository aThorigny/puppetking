"""The ``restore`` command, on temporary folders and without the game."""

from __future__ import annotations

import argparse
import io
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from puppetking import guardian as guardian_mod
from puppetking import leftovers, restore_cli
from puppetking.guardian import Guardian, lock_path, record_watcher
from puppetking.restore_lock import file_lock

NOT_RUNNING = 2**22 + 5  # no such process, on Windows or Linux


class Stopped:
    """A run that was killed in the middle of a game."""

    def __init__(self, tmp_path: Path) -> None:
        self.user = tmp_path / "ck3"
        self.saves = self.user / "save games"
        self.output = tmp_path / "out"
        self.backup = self.output / "_guardian_backup"
        self.snapshot = self.backup / "snapshot.json"
        self.found_user_dir = self.user
        self.game_running = False
        self.write("save games/autosave.ck3", "player")
        self.write("save games/campaign.ck3", "campaign")
        self.write("pdx_settings.txt", "settings")
        self.write("run/puppetking_sample.txt", "sample of the player")
        self.output.mkdir()
        Guardian(self.user, self.backup).protect()
        self.edit(session={"pid": NOT_RUNNING, "start": 1.0})
        self.write("save games/autosave.ck3", "written by the run")
        self.write("save games/checkpoint.ck3", "new")
        self.write("dlc_load.json", "{}")
        self.write("run/puppetking_q_0a1b2c3d.txt", "question")
        self.write("run/puppetking_date_0a1b2c3d.txt", "date")

    def write(self, name: str, text: str) -> None:
        path = self.user / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def data(self) -> dict:
        return json.loads(self.snapshot.read_text(encoding="utf-8"))

    def edit(self, *drop: str, **changes) -> None:
        data = {k: v for k, v in (self.data() | changes).items() if k not in drop}
        self.snapshot.write_text(json.dumps(data), encoding="utf-8")

    def files(self) -> dict[str, bytes]:
        """Every file of the user and output folders."""
        return {
            str(path): path.read_bytes()
            for root in (self.user, self.output)
            for path in sorted(root.rglob("*"))
            if path.is_file()
        }

    def text(self, name: str) -> str:
        return (self.user / name).read_text(encoding="utf-8")

    def command(self, *options: str) -> tuple[int, str, str]:
        parser = argparse.ArgumentParser()
        restore_cli.add_commands(parser.add_subparsers())
        out, err = io.StringIO(), io.StringIO()
        code = restore_cli.run_command(
            parser.parse_args(["restore", str(self.output), *options]),
            out,
            err,
            is_game_running=lambda: self.game_running,
            find_user_dir=lambda: self.found_user_dir,
        )
        return code, out.getvalue(), err.getvalue()

    def assert_refused(self, *options: str, match: str) -> None:
        before = self.files()
        code, _, err = self.command(*options)
        assert code == 1
        assert match in err
        assert self.files() == before


@pytest.fixture
def stopped(tmp_path) -> Stopped:
    return Stopped(tmp_path)


def test_preview_lists_everything_and_changes_nothing(stopped):
    before = stopped.files()
    code, out, err = stopped.command()
    assert (code, err) == (0, "")
    assert stopped.files() == before
    assert f"user folder: {stopped.user}" in out
    assert "would put back: 1\n  " + os.path.join("save games", "autosave.ck3") in out
    assert "_replaced_by_restore: 1" in out
    assert os.path.join("save games", "checkpoint.ck3") in out
    assert "dlc_load.json" in out
    assert "puppetking_q_0a1b2c3d.txt" in out and "puppetking_date_0a1b2c3d.txt" in out
    assert "puppetking_sample.txt" not in out
    assert "nothing was changed: add --apply to do it" in out


def test_apply_restores_and_deletes_the_backup(stopped):
    code, out, err = stopped.command("--apply")
    assert (code, err) == (0, "")
    assert stopped.text("save games/autosave.ck3") == "player"
    assert not (stopped.user / "dlc_load.json").exists()
    assert (stopped.output / "checkpoint.ck3").read_text(encoding="utf-8") == "new"
    aside = stopped.output / "_replaced_by_restore" / "autosave.ck3"
    assert aside.read_text(encoding="utf-8") == "written by the run"
    assert [p.name for p in (stopped.user / "run").iterdir()] == ["puppetking_sample.txt"]
    assert not stopped.backup.exists()
    assert not lock_path(stopped.backup).exists()
    assert "done: your files are as they were before the run" in out


def test_the_preview_says_what_apply_does(stopped):
    plan = Guardian.resume(stopped.user, stopped.backup).preview()
    report = Guardian.resume(stopped.user, stopped.backup).restore(stopped.output)
    assert [p.name for p in plan.put_back] == report.restored
    assert [p.name for p in plan.moved] == [p.name for p in report.moved]
    assert plan.removed == report.removed
    assert plan.cleaned == report.cleaned
    assert plan.anomalies == report.anomalies == []
    assert [p.name for p in plan.aside] == [p.name for p in report.kept]


def test_anomalies_keep_the_backup(stopped):
    (stopped.saves / "campaign.ck3").unlink()
    assert "missing save: campaign.ck3" in stopped.command()[1]
    code, out, _ = stopped.command("--apply")
    assert code == 1
    assert "missing save: campaign.ck3" in out
    assert f"the backup is kept in {stopped.backup}" in out
    assert stopped.snapshot.is_file()
    assert stopped.text("save games/autosave.ck3") == "player"

    # Once is enough: a second time would undo what the player did since.
    stopped.write("save games/autosave.ck3", "played since")
    for options in ((), ("--apply",)):
        stopped.assert_refused(*options, match="already put back")


def test_a_missing_copy_is_an_anomaly_and_the_other_files_come_back(stopped):
    stopped.write("pdx_settings.txt", "changed by the run")
    (stopped.backup / "save games" / "autosave.ck3").unlink()
    assert "no copy in the backup" in stopped.command()[1]
    code, out, _ = stopped.command("--apply")
    assert code == 1
    assert "could not restore autosave.ck3: no copy in the backup" in out
    assert stopped.text("save games/autosave.ck3") == "written by the run"
    assert stopped.text("pdx_settings.txt") == "settings"


@pytest.mark.parametrize("options", [(), ("--apply",)])
def test_refused_while_the_game_runs(stopped, options):
    stopped.game_running = True
    stopped.assert_refused(*options, match="Crusader Kings III is running")


def test_refused_when_windows_cannot_tell_if_the_game_runs(stopped, monkeypatch):
    def unknown(_self):
        raise RuntimeError("cannot tell whether Crusader Kings III is running")

    monkeypatch.setattr(Stopped, "game_running", property(unknown), raising=False)
    stopped.assert_refused("--apply", match="cannot tell")


def test_refused_when_the_game_starts_just_before_the_restoration(stopped, monkeypatch):
    resume = Guardian.resume

    def game_starts(*args):
        stopped.game_running = True
        return resume(*args)

    monkeypatch.setattr(restore_cli.Guardian, "resume", game_starts)
    stopped.assert_refused("--apply", match="Crusader Kings III is running")


def test_refused_without_a_backup(stopped):
    shutil.rmtree(stopped.backup)
    stopped.assert_refused("--apply", match="no backup in")


@pytest.fixture
def alive():
    process = subprocess.Popen(  # noqa: S603  fixed argument list, no shell
        [sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE
    )
    yield process
    process.kill()
    process.communicate()


@pytest.mark.parametrize(
    ("role", "words"),
    [("session", "made this backup is still running"), ("watcher", "already waiting to restore")],
)
def test_refused_while_the_owner_or_its_watcher_is_alive(stopped, alive, role, words):
    start = guardian_mod._process_start(alive.pid)
    stopped.edit(**{role: {"pid": alive.pid, "start": start}})
    stopped.assert_refused("--apply", match=words)
    stopped.assert_refused("--apply", match=f"process {alive.pid}")
    # The same number, given later to another program.
    stopped.edit(**{role: {"pid": alive.pid, "start": start - 100}})
    assert stopped.command("--apply")[0] == 0


def _other_session(stopped: Stopped, tmp_path: Path, process) -> Guardian:
    """A session with another output folder, driven by ``process``."""
    records = leftovers.folder()
    own = {path: path.read_bytes() for path in records.glob("*.json")}
    for path in own:
        path.unlink()  # a session cannot start otherwise
    other = Guardian(stopped.user, tmp_path / "other" / "_guardian_backup")
    other.protect()
    (record,) = records.glob("*.json")
    start = guardian_mod._process_start(process.pid)
    data = json.loads(record.read_text(encoding="utf-8"))
    data["session"] = {"pid": process.pid, "start": start}
    record.write_text(json.dumps(data), encoding="utf-8")
    for path, content in own.items():
        path.write_bytes(content)
    return other


@pytest.mark.parametrize("options", [(), ("--apply",)])
def test_refused_while_a_session_with_another_output_is_alive(stopped, tmp_path, alive, options):
    _other_session(stopped, tmp_path, alive)
    stopped.assert_refused(*options, match=f"process {alive.pid}")
    stopped.assert_refused(*options, match=str(tmp_path / "other"))
    alive.kill()
    alive.wait()
    assert stopped.command(*options)[0] == 0


def test_refused_when_another_session_starts_just_before(stopped, tmp_path, alive, monkeypatch):
    resume = Guardian.resume

    def session_starts(*args):
        monkeypatch.setattr(restore_cli.Guardian, "resume", resume)
        _other_session(stopped, tmp_path, alive)
        return resume(*args)

    monkeypatch.setattr(restore_cli.Guardian, "resume", session_starts)
    stopped.assert_refused("--apply", match=f"process {alive.pid}")


def test_refused_while_a_session_is_starting(stopped):
    with leftovers.locked(0):
        stopped.assert_refused("--apply", match="try again in a moment")
    assert stopped.command("--apply")[0] == 0


def test_refused_when_the_record_of_a_session_cannot_be_read(stopped):
    path = leftovers.folder() / "damaged.json"
    path.write_text("{", encoding="utf-8")
    stopped.assert_refused("--apply", match=str(path))
    path.unlink()
    assert stopped.command("--apply")[0] == 0
    assert list(leftovers.folder().glob("*.json")) == []


def test_protect_and_record_watcher_write_who_they_are(tmp_path):
    guardian = Guardian(tmp_path / "ck3", tmp_path / "out" / "_guardian_backup")
    guardian.protect()
    record_watcher(guardian.backup_dir)
    data = guardian_mod.read_snapshot(guardian.backup_dir)
    assert data["user_dir"] == str(tmp_path / "ck3")
    for role in ("session", "watcher"):
        process = guardian_mod.recorded_process(data, role)
        assert process.pid == os.getpid() and process.start is not None and process.is_alive()
    with guardian.locked(0):  # still the backup of this guardian
        pass


def test_refused_while_another_process_restores(stopped):
    holder = {"pid": 4321}
    with file_lock(lock_path(stopped.backup), holder, 0):
        code, _, err = stopped.command("--apply")
    assert code == 1 and "process 4321 is using the backup" in err
    assert stopped.text("save games/autosave.ck3") == "written by the run"
    assert stopped.command("--apply")[0] == 0


def test_nothing_changes_when_another_process_was_faster(stopped, monkeypatch):
    before = {}
    resume = Guardian.resume

    def restored_just_after(*args):
        guardian = resume(*args)
        guardian.discard()
        before.update(stopped.files())
        return guardian

    monkeypatch.setattr(restore_cli.Guardian, "resume", restored_just_after)
    code, _, err = stopped.command("--apply")
    assert code == 1 and "already restored" in err
    assert stopped.files() == before


def test_an_old_backup_needs_the_user_folder(stopped):
    stopped.edit("id", "user_dir", "session")
    code, out, _ = stopped.command()
    assert code == 0 and "does not say which user folder" in out
    stopped.assert_refused("--apply", match=f'--user-dir "{stopped.user}"')
    assert stopped.command("--apply", "--user-dir", str(stopped.user))[0] == 0
    assert stopped.text("save games/autosave.ck3") == "player"


def test_another_user_folder_must_be_named(stopped, tmp_path):
    stopped.found_user_dir = tmp_path / "documents" / "ck3"
    code, out, _ = stopped.command()
    assert code == 0 and f"user folder: {stopped.user}" in out and "--user-dir" in out
    stopped.assert_refused("--apply", match="not made for the user folder found")
    assert stopped.command("--apply", "--user-dir", str(stopped.user))[0] == 0


def test_the_backup_of_another_folder_is_never_applied_to_this_one(stopped, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    stopped.assert_refused("--apply", "--user-dir", str(other), match="another user folder")
    stopped.assert_refused("--apply", "--user-dir", str(tmp_path / "x"), match="no such user")
    stopped.edit("user_dir")
    stopped.assert_refused("--apply", "--user-dir", str(other), match="names a file that is not")


def test_a_network_folder_is_not_looked_at_until_it_is_named(stopped, monkeypatch):
    monkeypatch.setattr(restore_cli, "is_network_path", lambda path: str(path) == "/far/ck3")
    monkeypatch.setattr(guardian_mod, "is_network_path", lambda path: str(path) == "/far/ck3")
    stopped.edit(user_dir="/far/ck3")
    stopped.assert_refused(match="/far/ck3. If it is yours, add --user-dir")


def _with_copy(stopped: Stopped, original: str, copy: str | None = None) -> None:
    copies = stopped.data()["copies"]
    copies[original] = copy or str(stopped.backup / "root" / "pdx_settings.txt")
    stopped.edit(copies=copies)


@pytest.mark.parametrize(
    "name",
    [
        "mod/other.mod",
        "launcher-v2.sqlite",
        "run/pdx_settings.txt",
        "save games/notes.txt",
        "save games/../../elsewhere.ck3",
        "save games/../pdx_settings.txt",
        "other/campaign.ck3",
        "campaign.ck3",
        "../ck3/pdx_settings.txt",
        "../elsewhere.ck3",
        "",
    ],
)
def test_refused_when_the_snapshot_names_another_file(stopped, name):
    _with_copy(stopped, f"{stopped.user}/{name}")
    stopped.assert_refused("--apply", match="not a settings file or a save")
    stopped.assert_refused(match="not a settings file or a save")


def test_refused_when_a_copy_is_outside_the_backup(stopped, tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("x", encoding="utf-8")
    settings = str(stopped.user / "pdx_settings.txt")
    for copy in (str(outside), f"{stopped.backup}/../../outside.txt", str(stopped.backup)):
        _with_copy(stopped, settings, copy)
        stopped.assert_refused("--apply", match="names a copy outside")


@pytest.mark.parametrize("name", ["autosave.ck3", "AUTOSAVE.ck3"])
def test_two_files_with_the_same_copy_are_left_alone(stopped, name):
    stopped.write("save games/old/autosave.ck3", "loaded save")
    stopped.write("pdx_settings.txt", "changed by the run")
    copy = stopped.backup / "save games" / name
    copy.write_text("one of the two", encoding="utf-8")
    _with_copy(stopped, str(stopped.saves / "old" / "autosave.ck3"), str(copy))
    before = stopped.files()
    code, out, _ = stopped.command()
    assert code == 0 and "cannot be repaired: 2" in out
    assert stopped.files() == before

    code, out, _ = stopped.command("--apply")

    assert code == 1
    assert "anomalies: 2\n  could not restore autosave.ck3: " in out
    assert f"could not restore {Path('old', 'autosave.ck3')}: " in out
    assert stopped.text("save games/autosave.ck3") == "written by the run"
    assert stopped.text("save games/old/autosave.ck3") == "loaded save"
    assert stopped.text("pdx_settings.txt") == "settings"
    assert copy.read_text(encoding="utf-8") == "one of the two"


def test_a_save_of_a_subfolder_named_like_an_autosave(stopped):
    shutil.rmtree(stopped.backup)
    stopped.write("save games/autosave.ck3", "player")
    stopped.write("save games/old/autosave.ck3", "loaded save")
    Guardian(stopped.user, stopped.backup).protect(stopped.saves / "old" / "autosave.ck3")
    stopped.edit(session={"pid": NOT_RUNNING, "start": 1.0})
    stopped.write("save games/autosave.ck3", "written by the run")
    stopped.write("save games/old/autosave.ck3", "written by the run too")
    code, out, _ = stopped.command()
    assert code == 0 and os.path.join("save games", "old", "autosave.ck3") in out
    assert stopped.command("--apply")[0] == 0
    assert stopped.text("save games/autosave.ck3") == "player"
    assert stopped.text("save games/old/autosave.ck3") == "loaded save"


def _link(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target, target_is_directory=target.is_dir())
    except OSError:
        pytest.skip("this account may not create links")


def test_refused_when_a_link_leads_a_copy_outside_the_backup(stopped, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "autosave.ck3").write_text("x", encoding="utf-8")
    shutil.rmtree(stopped.backup / "save games")
    _link(stopped.backup / "save games", elsewhere)
    stopped.assert_refused("--apply", match="names a copy outside")


@pytest.mark.parametrize("name", ["pdx_settings.txt", "../other.txt", 3, ["dlc_load.json"]])
def test_refused_with_a_wrong_absent_name(stopped, name):
    stopped.edit(absent=[name])
    stopped.assert_refused("--apply", match="unexpected created file")


@pytest.mark.parametrize("name", ["../x.ck3", "a/b.ck3", "\\\\server\\share\\x.ck3", "C:x", ".."])
def test_refused_with_a_save_that_is_not_a_file_name(stopped, name):
    stopped.edit(saves={name: [1, 2]})
    stopped.assert_refused("--apply", match="not a file name")


@pytest.mark.parametrize(
    "changes",
    [{"saves": []}, {"copies": 3}, {"saves": {"a.ck3": 1}}, {"saves": {"a.ck3": ["x", 1]}},
     {"saves": {"a.ck3": [float("inf"), 1]}}],
)
def test_refused_with_a_damaged_snapshot(stopped, changes):
    stopped.edit(**changes)
    stopped.assert_refused("--apply", match="is damaged")


@pytest.mark.parametrize("text", ["{", "[]", "\x00"])
def test_refused_with_a_snapshot_that_is_not_json(stopped, text):
    stopped.snapshot.write_text(text, encoding="utf-8")
    stopped.assert_refused("--apply", match="is damaged")


def test_save_games_on_another_drive(tmp_path):
    drive = tmp_path / "drive"
    drive.mkdir()
    user = tmp_path / "ck3"
    user.mkdir()
    _link(user / "save games", drive)
    (drive / "old").mkdir()
    (drive / "old" / "sub.ck3").write_text("sub", encoding="utf-8")
    stopped = Stopped(tmp_path)
    # Named as it is seen from the user folder, then as it is on the other drive.
    copy = stopped.backup / "save games" / "sub.ck3"
    copy.write_text("sub before", encoding="utf-8")
    for original in (user / "save games" / "old" / "sub.ck3", drive / "old" / "sub.ck3"):
        _with_copy(stopped, str(original), str(copy))
        guardian = Guardian.resume(user, stopped.backup)
        assert user / "save games" / "old" / "sub.ck3" in guardian._copies
    assert stopped.command("--apply")[0] == 0
    assert (drive / "old" / "sub.ck3").read_text(encoding="utf-8") == "sub before"
    assert (drive / "autosave.ck3").read_text(encoding="utf-8") == "player"


def test_a_user_folder_reached_through_a_link(stopped, tmp_path):
    link = tmp_path / "documents"
    _link(link, stopped.user)
    stopped.found_user_dir = link
    assert stopped.command()[0] == 0
    guardian = Guardian.resume(link, stopped.backup)
    assert link / "pdx_settings.txt" in guardian._copies
    assert stopped.command("--apply")[0] == 0


def test_a_backup_that_cannot_be_deleted_is_named(stopped, monkeypatch):
    monkeypatch.setattr(Guardian, "discard", lambda self: False)
    code, out, _ = stopped.command("--apply")
    assert code == 0 and "the backup could not be deleted" in out


def test_a_file_error_is_reported(stopped, monkeypatch):
    def denied(*_args):
        raise PermissionError("denied")

    monkeypatch.setattr(restore_cli, "read_snapshot", denied)
    stopped.assert_refused("--apply", match="error: denied")
