"""Offline unit tests for the player-file guardian."""

from __future__ import annotations

import contextlib
import json
import os
import re
import stat
import threading
import time
from pathlib import Path

import pytest

import puppetking.guardian as guardian_mod
from puppetking import live_script
from puppetking.guardian import AlreadyRestored, Guardian, RestoreBusy, lock_path
from puppetking.restore_lock import file_lock


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_guardian_restores_files_and_moves_new_saves(tmp_path):
    user_dir = tmp_path / "ck3"
    _write(user_dir / "save games" / "autosave.ck3", "player")
    _write(user_dir / "save games" / "my_campaign.ck3", "my campaign")
    _write(user_dir / "continue_game.json", "{before}")
    guardian = Guardian(user_dir, tmp_path / "backups")
    guardian.protect()
    time.sleep(0.05)

    # Simulate changes made by CK3 during an automated session.
    _write(user_dir / "save games" / "autosave.ck3", "overwritten by run")
    _write(user_dir / "continue_game.json", "{after}")
    _write(user_dir / "save games" / "checkpoint_t0.ck3", "run save")

    report = guardian.restore(tmp_path / "output")
    assert (user_dir / "save games" / "autosave.ck3").read_text(encoding="utf-8") == "player"
    assert (user_dir / "continue_game.json").read_text(encoding="utf-8") == "{before}"
    assert not (user_dir / "save games" / "checkpoint_t0.ck3").exists()
    assert (tmp_path / "output" / "checkpoint_t0.ck3").read_text(encoding="utf-8") == "run save"
    assert sorted(report.restored) == ["autosave.ck3", "continue_game.json"]
    assert report.moved == [tmp_path / "output" / "checkpoint_t0.ck3"]
    assert report.anomalies == []


def test_guardian_reports_modified_player_save(tmp_path):
    user_dir = tmp_path / "ck3"
    _write(user_dir / "save games" / "my_campaign.ck3", "my campaign")
    guardian = Guardian(user_dir, tmp_path / "backups")
    guardian.protect()

    save = user_dir / "save games" / "my_campaign.ck3"
    save.write_text("modified", encoding="utf-8")
    os.utime(save, (time.time() + 10, time.time() + 10))

    report = guardian.restore(tmp_path / "output")
    assert report.anomalies == ["save modified without backup: my_campaign.ck3"]


def test_guardian_refuses_a_save_folder_on_a_missing_drive(tmp_path):
    user_dir = tmp_path / "ck3"
    _write(user_dir / "pdx_settings.txt", "settings")
    drive = tmp_path / "drive"
    try:
        (user_dir / "save games").symlink_to(drive, target_is_directory=True)
    except OSError:
        pytest.skip("this account may not create links")
    guardian = Guardian(user_dir, tmp_path / "backups")
    with pytest.raises(NotADirectoryError, match="cannot be opened"):
        guardian.protect()
    assert not (tmp_path / "backups").exists()

    _write(drive / "campaign.ck3", "player")  # the drive is back
    guardian.protect()
    assert guardian.restore(tmp_path / "output").moved == []
    assert (drive / "campaign.ck3").read_text(encoding="utf-8") == "player"


def test_guardian_resumes_from_snapshot(tmp_path):
    user_dir = tmp_path / "ck3"
    _write(user_dir / "save games" / "autosave_1.ck3", "player")
    Guardian(user_dir, tmp_path / "backups").protect()
    _write(user_dir / "save games" / "autosave_1.ck3", "run")

    report = Guardian.resume(user_dir, tmp_path / "backups").restore(tmp_path / "output")
    assert (user_dir / "save games" / "autosave_1.ck3").read_text(encoding="utf-8") == "player"
    assert report.restored == ["autosave_1.ck3"]


def test_guardian_restores_loaded_save(tmp_path):
    user_dir = tmp_path / "ck3"
    save = user_dir / "save games" / "my_campaign.ck3"
    _write(save, "player")
    guardian = Guardian(user_dir, tmp_path / "backups")
    guardian.protect(loaded_save=save)

    _write(save, "rewritten")
    os.utime(save, (time.time() + 10, time.time() + 10))

    report = guardian.restore(tmp_path / "output")
    assert save.read_text(encoding="utf-8") == "player"
    assert "my_campaign.ck3" in report.restored
    assert report.anomalies == []


def test_guardian_refuses_second_protect_in_same_backup_dir(tmp_path):
    user_dir = tmp_path / "ck3"
    backups = tmp_path / "backups"
    _write(user_dir / "save games" / "autosave.ck3", "player")
    Guardian(user_dir, backups).protect()
    _write(user_dir / "save games" / "autosave.ck3", "run")

    with pytest.raises(FileExistsError):
        Guardian(user_dir, backups).protect()

    assert (backups / "save games" / "autosave.ck3").read_text(encoding="utf-8") == "player"
    report = Guardian.resume(user_dir, backups).restore(tmp_path / "output")
    assert (user_dir / "save games" / "autosave.ck3").read_text(encoding="utf-8") == "player"
    assert report.anomalies == []


def test_guardian_resume_moves_created_dlc_load(tmp_path):
    user_dir = tmp_path / "ck3"
    backups = tmp_path / "backups"
    output = tmp_path / "output"
    user_dir.mkdir(parents=True)

    Guardian(user_dir, backups).protect()
    content = '{"enabled_mods": ["mod/my_mod.mod"], "disabled_dlcs": []}'
    _write(user_dir / "dlc_load.json", content)

    report = Guardian.resume(user_dir, backups).restore(output)
    assert not (user_dir / "dlc_load.json").exists()
    assert (output / "dlc_load.created.json").read_text(encoding="utf-8") == content
    assert report.removed == ["dlc_load.json"]
    assert report.anomalies == []


def test_guardian_restores_existing_dlc_load_without_removing(tmp_path):
    user_dir = tmp_path / "ck3"
    backups = tmp_path / "backups"
    output = tmp_path / "output"
    _write(user_dir / "dlc_load.json", '{"enabled_mods": [], "disabled_dlcs": []}')

    guardian = Guardian(user_dir, backups)
    guardian.protect()
    _write(user_dir / "dlc_load.json", '{"enabled_mods": ["mod/my_mod.mod"], "disabled_dlcs": []}')

    report = guardian.restore(output)
    assert (user_dir / "dlc_load.json").read_text(encoding="utf-8") == (
        '{"enabled_mods": [], "disabled_dlcs": []}'
    )
    assert report.restored == ["dlc_load.json"]
    assert report.removed == []
    assert not (output / "dlc_load.created.json").exists()
    assert report.anomalies == []


def test_guardian_absent_dlc_load_stays_absent(tmp_path):
    user_dir = tmp_path / "ck3"
    backups = tmp_path / "backups"
    output = tmp_path / "output"
    user_dir.mkdir(parents=True)

    guardian = Guardian(user_dir, backups)
    guardian.protect()

    report = guardian.restore(output)
    assert report.removed == []
    assert report.anomalies == []
    assert not output.exists()


def test_guardian_resume_handles_legacy_snapshot_without_absent_key(tmp_path):
    user_dir = tmp_path / "ck3"
    backups = tmp_path / "backups"
    output = tmp_path / "output"
    user_dir.mkdir(parents=True)

    Guardian(user_dir, backups).protect()
    snapshot_path = backups / "snapshot.json"
    snapshot = json.loads(snapshot_path.read_text(encoding="utf-8"))
    snapshot.pop("absent", None)
    snapshot_path.write_text(json.dumps(snapshot), encoding="utf-8")

    _write(user_dir / "dlc_load.json", '{"enabled_mods": ["mod/my_mod.mod"], "disabled_dlcs": []}')

    report = Guardian.resume(user_dir, backups).restore(output)
    assert report.removed == []
    assert report.anomalies == []
    assert (user_dir / "dlc_load.json").exists()


def test_guardian_reports_anomaly_when_moving_created_dlc_load_fails(tmp_path, monkeypatch):
    user_dir = tmp_path / "ck3"
    backups = tmp_path / "backups"
    output = tmp_path / "output"
    user_dir.mkdir(parents=True)

    guardian = Guardian(user_dir, backups)
    guardian.protect()
    _write(user_dir / "dlc_load.json", '{"enabled_mods": ["mod/my_mod.mod"], "disabled_dlcs": []}')

    def _fail_move(*_args, **_kwargs):
        raise OSError("permission denied")

    monkeypatch.setattr(guardian_mod, "move_file", _fail_move)

    report = guardian.restore(output)
    assert report.removed == []
    assert len(report.anomalies) == 1
    assert "could not move created dlc_load.json" in report.anomalies[0]
    assert (user_dir / "dlc_load.json").exists()


def test_guardian_same_instance_moves_created_dlc_load(tmp_path):
    user_dir = tmp_path / "ck3"
    backups = tmp_path / "backups"
    output = tmp_path / "output"
    user_dir.mkdir(parents=True)

    guardian = Guardian(user_dir, backups)
    guardian.protect()
    content = '{"enabled_mods": ["mod/my_mod.mod"], "disabled_dlcs": []}'
    _write(user_dir / "dlc_load.json", content)

    report = guardian.restore(output)
    assert not (user_dir / "dlc_load.json").exists()
    assert (output / "dlc_load.created.json").read_text(encoding="utf-8") == content
    assert report.removed == ["dlc_load.json"]
    assert report.anomalies == []


# --- files already in the output directory ------------------------------------
def test_guardian_keeps_a_file_already_in_the_output(tmp_path):
    user_dir = tmp_path / "ck3"
    output = tmp_path / "output"
    saves = user_dir / "save games"
    saves.mkdir(parents=True)
    _write(output / "campaign.ck3", "player save moved here after a crash")

    guardian = Guardian(user_dir, tmp_path / "backups")
    guardian.protect()
    _write(saves / "campaign.ck3", "another save")

    report = guardian.restore(output)
    assert (output / "campaign.ck3").read_text(encoding="utf-8") == "another save"
    kept = output / "campaign_kept1.ck3"
    assert kept.read_text(encoding="utf-8") == "player save moved here after a crash"
    assert report.moved == [output / "campaign.ck3"]
    assert report.kept == [kept]
    assert report.anomalies == []


def test_guardian_replaces_a_save_typed_by_an_earlier_run(tmp_path):
    user_dir = tmp_path / "ck3"
    output = tmp_path / "output"
    (user_dir / "save games").mkdir(parents=True)
    for run in ("first", "second", "third"):
        guardian = Guardian(user_dir, tmp_path / f"backups_{run}")
        guardian.protect()
        _write(user_dir / "save games" / "Typed.ck3", f"{run} run")
        report = guardian.restore(output, commands=["observe", "save Typed"])
        assert report.kept == []
    assert (output / "Typed.ck3").read_text(encoding="utf-8") == "third run"
    assert [p.name for p in output.glob("*.ck3")] == ["Typed.ck3"]


@pytest.mark.parametrize("late", [False, True])
def test_a_save_made_after_the_run_is_not_taken_for_one_of_its_saves(tmp_path, late):
    user_dir, output = tmp_path / "ck3", tmp_path / "output"
    typed = user_dir / "save games" / "Typed.ck3"
    guardian = Guardian(user_dir, tmp_path / "backups_first")
    guardian.saves_dir.mkdir(parents=True)
    guardian.protect()
    _write(typed, "first")
    guardian.keep_replaced = late  # the player may have written it since
    assert guardian.restore(output, commands=["save Typed"]).moved == [output / "Typed.ck3"]
    guardian.discard()

    guardian = Guardian(user_dir, tmp_path / "backups_second")
    guardian.protect()
    _write(typed, "second")
    report = guardian.restore(output, commands=["save Typed"])
    assert (output / "Typed.ck3").read_text(encoding="utf-8") == "second"
    assert report.kept == ([output / "Typed_kept1.ck3"] if late else [])
    if late:
        assert report.kept[0].read_text(encoding="utf-8") == "first"


def test_guardian_restores_the_rest_when_a_new_save_cannot_be_moved(tmp_path, monkeypatch):
    user_dir = tmp_path / "ck3"
    autosave = user_dir / "save games" / "autosave.ck3"
    _write(autosave, "player")
    guardian = Guardian(user_dir, tmp_path / "backups")
    guardian.protect()
    _write(autosave, "overwritten by run")
    _write(user_dir / "save games" / "locked.ck3", "run save")

    def _locked(*_args):
        raise PermissionError("open in another program")

    monkeypatch.setattr(guardian_mod, "move_file", _locked)
    report = guardian.restore(tmp_path / "output")
    assert autosave.read_text(encoding="utf-8") == "player"
    assert report.moved == []
    assert len(report.anomalies) == 1
    assert "could not move new save locked.ck3" in report.anomalies[0]


def test_guardian_keeps_a_different_dlc_load_already_in_the_output(tmp_path):
    user_dir = tmp_path / "ck3"
    output = tmp_path / "output"
    user_dir.mkdir()
    for run, content in enumerate(["{mine}", "{run}", "{run}"]):
        guardian = Guardian(user_dir, tmp_path / f"backups_{run}")
        guardian.protect()
        _write(user_dir / "dlc_load.json", content)
        report = guardian.restore(output)
        assert report.removed == ["dlc_load.json"]
    assert (output / "dlc_load.created.json").read_text(encoding="utf-8") == "{run}"
    kept = [p.name for p in output.iterdir() if "_kept" in p.name]
    assert kept == ["dlc_load.created_kept1.json"]
    assert (output / kept[0]).read_text(encoding="utf-8") == "{mine}"


# --- console `save` commands ----------------------------------------------------
@pytest.fixture
def protected(tmp_path) -> Guardian:
    saves = tmp_path / "ck3" / "save games"
    for name in ("loaded", "autosave_1", "My_Campaign", "old game", "My"):
        _write(saves / f"{name}.ck3", "player")
    guardian = Guardian(tmp_path / "ck3", tmp_path / "backups")
    guardian.protect(loaded_save=saves / "loaded.ck3")
    return guardian


@pytest.mark.parametrize(
    "command",
    [
        "save",
        " SAVE ",
        "save\tMy_Campaign",
        'save ""',
        "save My_Campaign",
        "save  My_Campaign ",
        "save My_Campaign.ck3",
        'save "My_Campaign"',
        "save old game",
        "save My other name",
        "save ../last_save",
        "save ..\\last_save",
        "save C:last_save",
        "autosave",
        "Pause_And_Save_On 1070.1.1",
        "save My_Campaign; observe",
        "save checkpoint;",
        "observe;save My_Campaign",
        "observe ; ; SAVE\tcheckpoint",
        "observe; autosave",
        'effect debug_log = "x; save My_Campaign"',
        'effect debug_log = "x;"save My_Campaign"',
        '"save My_Campaign"',
        "save=My_Campaign",
        "(autosave)",
    ],
)
def test_a_console_save_that_may_hit_a_player_save_is_refused(protected, command):
    assert protected.why_not_save(command)
    assert protected.why_not_save(command, [command])  # typed before: still not the run's own


@pytest.mark.parametrize(
    "command",
    [
        "save checkpoint",
        "save loaded",
        "save autosave_1",
        "observe",
        "save_all",
        "run save.txt",
        ";",
        "tick_day 3; observe",
        'effect debug_log = "gold; stress; saved"',
        "effect = { save_scope_as = target }",
        "effect = { every_vassal = { save_temporary_scope_as = v } }",
        "reload gui",
    ],
)
def test_other_commands_are_allowed(protected, command):
    assert protected.why_not_save(command) is None


def test_a_run_may_write_its_own_save_again(protected):
    _write(protected.saves_dir / "checkpoint.ck3", "run")
    assert protected.why_not_save("save checkpoint") is not None
    assert protected.why_not_save("save checkpoint", ["observe", "save checkpoint"]) is None


# --- restoring after the player has played again --------------------------------
def test_a_save_with_almost_the_name_of_a_copied_one_is_refused(tmp_path):
    saves = tmp_path / "ck3" / "save games"
    for name in ("strasse", "stra\u00dfe", "autosave"):
        _write(saves / f"{name}.ck3", "player")
    guardian = Guardian(tmp_path / "ck3", tmp_path / "backups")
    guardian.protect(saves / "strasse.ck3")
    assert guardian.why_not_save("save strasse") is None
    assert guardian.why_not_save("save autosave") is None
    assert "no backup" in guardian.why_not_save("save stra\u00dfe")


def test_resume_keeps_what_the_player_did_since_the_crash(tmp_path):
    user_dir = tmp_path / "ck3"
    output = tmp_path / "output"
    campaign = user_dir / "save games" / "campaign.ck3"
    _write(campaign, "year 1100")
    _write(user_dir / "pdx_settings.txt", "old settings")
    guardian = Guardian(user_dir, output / "_guardian_backup")
    guardian.protect(loaded_save=campaign)
    _write(campaign, "played on to year 1150")  # after a crash of the script
    campaign.with_name("year_1160.ck3").write_text("new save", encoding="utf-8")

    report = Guardian.resume(user_dir, output / "_guardian_backup").restore(output)

    assert campaign.read_text(encoding="utf-8") == "year 1100"
    newer = output / guardian_mod.REPLACED_DIR / "campaign.ck3"
    assert newer.read_text(encoding="utf-8") == "played on to year 1150"
    assert report.kept == [newer]  # the unchanged settings are left alone
    assert (output / "year_1160.ck3").read_text(encoding="utf-8") == "new save"
    assert report.anomalies == []


def test_resume_twice_keeps_both_versions(tmp_path):
    user_dir = tmp_path / "ck3"
    output = tmp_path / "output"
    autosave = user_dir / "save games" / "autosave.ck3"
    _write(autosave, "before")
    Guardian(user_dir, tmp_path / "backups").protect()
    for text in ("first", "second!"):
        _write(autosave, text)
        Guardian.resume(user_dir, tmp_path / "backups").restore(output)
        assert autosave.read_text(encoding="utf-8") == "before"
    folder = output / guardian_mod.REPLACED_DIR
    assert {p.read_text(encoding="utf-8") for p in folder.iterdir()} == {"first", "second!"}


def test_resume_does_not_replace_a_file_it_cannot_keep(tmp_path, monkeypatch):
    user_dir = tmp_path / "ck3"
    autosave = user_dir / "save games" / "autosave.ck3"
    _write(autosave, "before")
    Guardian(user_dir, tmp_path / "backups").protect()
    _write(autosave, "played since")

    def _full(*_args):
        raise OSError("disk full")

    monkeypatch.setattr(guardian_mod, "move_file", _full)
    report = Guardian.resume(user_dir, tmp_path / "backups").restore(tmp_path / "output")
    assert autosave.read_text(encoding="utf-8") == "played since"
    assert report.restored == []
    assert "autosave.ck3 not restored" in report.anomalies[0]


def test_a_normal_restore_keeps_no_copy_of_the_autosaves(tmp_path):
    user_dir = tmp_path / "ck3"
    _write(user_dir / "save games" / "autosave.ck3", "player")
    guardian = Guardian(user_dir, tmp_path / "backups")
    guardian.protect()
    _write(user_dir / "save games" / "autosave.ck3", "written by the run")
    report = guardian.restore(tmp_path / "output")
    assert report.kept == []
    assert not (tmp_path / "output" / guardian_mod.REPLACED_DIR).exists()


def test_a_file_that_cannot_be_restored_does_not_stop_the_others(tmp_path, monkeypatch):
    user_dir = tmp_path / "ck3"
    saves = user_dir / "save games"
    for name in ("autosave_1.ck3", "autosave_2.ck3"):
        _write(saves / name, "player")
    guardian = Guardian(user_dir, tmp_path / "backups")
    guardian.protect()
    for name in ("autosave_1.ck3", "autosave_2.ck3"):
        _write(saves / name, "written by the run")
    real_copy = guardian_mod.shutil.copy2

    def _full(src, dest, *args, **kwargs):
        if Path(dest).name == "autosave_1.ck3":
            raise OSError(28, "disk full")
        return real_copy(src, dest, *args, **kwargs)

    monkeypatch.setattr(guardian_mod.shutil, "copy2", _full)
    report = guardian.restore(tmp_path / "output")
    assert report.restored == ["autosave_2.ck3"]
    assert (saves / "autosave_2.ck3").read_text(encoding="utf-8") == "player"
    assert "could not restore autosave_1.ck3" in report.anomalies[0]


@pytest.mark.parametrize("late", [False, True])
def test_a_file_that_cannot_be_looked_at_does_not_stop_the_others(tmp_path, monkeypatch, late):
    user_dir = tmp_path / "ck3"
    saves = user_dir / "save games"
    names = ("autosave_1.ck3", "autosave_2.ck3")
    for name in (*names, "campaign.ck3"):
        _write(saves / name, "player")
    guardian = Guardian(user_dir, tmp_path / "backups")
    guardian.protect()
    for name in (*names, "new_1.ck3", "new_2.ck3"):
        _write(saves / name, "written by the run")
    refused = ("autosave_1.ck3", "campaign.ck3", "new_1.ck3")

    def _refusing(real):
        def look(self, **kwargs):
            if self.parent == saves and self.name in refused:
                raise PermissionError(13, "access denied")
            return real(self, **kwargs)

        return look

    if late:
        guardian = Guardian.resume(user_dir, tmp_path / "backups")
    with monkeypatch.context() as patch:
        patch.setattr(Path, "stat", _refusing(Path.stat))
        for method in ("exists", "is_file"):  # as from Python 3.14 on: no error, only False
            real = getattr(Path, method)
            patch.setattr(
                Path,
                method,
                lambda self, real=real: self.name not in refused and real(self),
            )
        planned = guardian.preview().anomalies
        report = guardian.restore(tmp_path / "output")
    assert (saves / "autosave_2.ck3").read_text(encoding="utf-8") == "player"
    assert [path.name for path in report.moved] == ["new_2.ck3"]
    assert report.restored == ["autosave_2.ck3"]
    assert planned == report.anomalies and len(planned) == 3
    assert all("access denied" in text for text in planned)
    assert all(any(name in text for text in planned) for name in refused)
    report = guardian.restore(tmp_path / "output")  # the file can be read again
    assert report.anomalies == []
    assert (saves / "autosave_1.ck3").read_text(encoding="utf-8") == "player"


def test_a_file_that_cannot_be_looked_at_stops_the_backup(tmp_path, monkeypatch):
    saves = tmp_path / "ck3" / "save games"
    _write(saves / "campaign.ck3", "player")
    real = os.stat

    def _stat(path, *args, **kwargs):
        if os.fspath(path) == str(saves / "campaign.ck3"):
            raise PermissionError(13, "access denied")
        return real(path, *args, **kwargs)

    # Left out of the snapshot, it would be taken for a save of the run afterwards.
    monkeypatch.setattr(os, "stat", _stat)
    with pytest.raises(PermissionError):
        Guardian(tmp_path / "ck3", tmp_path / "backups").protect()


def test_a_damaged_list_of_run_saves_does_not_stop_the_restoration(tmp_path):
    user_dir, output = tmp_path / "ck3", tmp_path / "output"
    autosave = user_dir / "save games" / "autosave.ck3"
    _write(autosave, "player")
    guardian = Guardian(user_dir, tmp_path / "backups")
    guardian.protect()
    _write(autosave, "written by the run")
    _write(user_dir / "save games" / "new.ck3", "new")
    _write(output / "new.ck3", "older")
    _write(output / "puppetking-saves.json", '{"new.ck3": [1e999, 1]}')
    report = guardian.restore(output)
    assert report.anomalies == [] and report.kept == [output / "new_kept1.ck3"]
    assert autosave.read_text(encoding="utf-8") == "player"


# --- a save of a subfolder ------------------------------------------------------
@pytest.mark.parametrize("resumed", [False, True])
@pytest.mark.parametrize("changed", [(), ("top",), ("sub",), ("top", "sub")])
@pytest.mark.parametrize("name", ["old/autosave.ck3", "old/AutoSave.ck3", "old/older/autosave.ck3"])
def test_a_save_of_a_subfolder_and_an_autosave_both_come_back(tmp_path, name, changed, resumed):
    user_dir = tmp_path / "ck3"
    output = tmp_path / "output"
    files = {
        "top": user_dir / "save games" / "autosave.ck3",
        "sub": user_dir / "save games" / name,
    }
    for key, path in files.items():
        _write(path, f"player {key}")
    before = {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in files.values()}
    guardian = Guardian(user_dir, output / "_guardian_backup")
    guardian.protect(loaded_save=files["sub"])
    for key in changed:
        _write(files[key], f"{key} written by the run")
    if resumed:
        guardian = Guardian.resume(user_dir, output / "_guardian_backup")

    report = guardian.restore(output)

    assert {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in before} == before
    labels = {"top": "autosave.ck3", "sub": str(Path(name))}
    assert sorted(report.restored) == sorted(labels[key] for key in changed)
    assert report.anomalies == []
    kept = [path.read_text(encoding="utf-8") for path in report.kept]
    assert sorted(kept) == ([f"{k} written by the run" for k in sorted(changed)] if resumed else [])


def test_find_save_accepts_only_what_resume_can_put_back(tmp_path):
    guardian = Guardian(tmp_path / "ck3", tmp_path / "backups")
    saves = guardian.saves_dir
    _write(saves / "old" / "campaign.ck3", "player")
    _write(tmp_path / "drive" / "campaign.ck3", "player")
    names = ["old/campaign", "old/../old/campaign", str(saves / "old" / "campaign")]
    with contextlib.suppress(OSError):  # this account may not create links
        (saves / "linked").symlink_to(tmp_path / "drive", target_is_directory=True)
        names.append("linked/campaign")
    for name in names:
        found = guardian.find_save(name)
        assert found is not None and found.name == "campaign.ck3" and found.parent.parent == saves
        guardian.protect(loaded_save=found)
        assert found in Guardian.resume(guardian.user_dir, guardian.backup_dir)._copies
        guardian.discard()
    for name in ("../campaign", "old/../../campaign", str(tmp_path / "drive" / "campaign")):
        assert guardian.find_save(name) is None


def test_only_a_save_of_a_subfolder_has_its_copy_elsewhere(tmp_path):
    user_dir = tmp_path / "ck3"
    saves = user_dir / "save games"
    for path in (saves / "autosave.ck3", saves / "campaign.ck3", saves / "old" / "autosave.ck3"):
        _write(path, "player")
    _write(user_dir / "pdx_settings.txt", "settings")

    def copies(name: str) -> set[str]:
        guardian = Guardian(user_dir, tmp_path / f"backups {name.replace('/', ' ')}")
        guardian.protect(loaded_save=saves / f"{name}.ck3")
        found = [p for p in guardian.backup_dir.rglob("*") if p.is_file()]
        guardian.discard()
        return {p.relative_to(guardian.backup_dir).as_posix() for p in found}

    usual = {"snapshot.json", "root/pdx_settings.txt", "save games/autosave.ck3"}
    assert copies("campaign") == usual | {"save games/campaign.ck3"}
    assert copies("autosave") == usual
    assert copies("old/autosave") == usual | {"loaded save/autosave.ck3"}


def test_a_guardian_used_twice_forgets_the_first_save(tmp_path):
    saves = tmp_path / "ck3" / "save games"
    guardian = Guardian(tmp_path / "ck3", tmp_path / "backups")
    for folder in ("one", "two"):
        _write(saves / folder / "autosave.ck3", folder)
        guardian.protect(loaded_save=saves / folder / "autosave.ck3")
        guardian.discard()
    guardian.protect(loaded_save=saves / "two" / "autosave.ck3")
    assert guardian.restore(tmp_path / "output").anomalies == []
    assert (saves / "one" / "autosave.ck3").read_text(encoding="utf-8") == "one"


# --- One restoration at a time -------------------------------------------------


def test_locked_refuses_a_backup_already_restored_or_replaced(tmp_path):
    first = Guardian(tmp_path / "ck3", tmp_path / "backups")
    first.protect()
    late = Guardian.resume(tmp_path / "ck3", tmp_path / "backups")
    with first.locked(0):
        assert first.discard()
    with pytest.raises(AlreadyRestored), late.locked(0):
        pass
    Guardian(tmp_path / "ck3", tmp_path / "backups").protect()  # a later run
    with pytest.raises(AlreadyRestored), late.locked(0):
        pass
    assert (tmp_path / "backups" / "snapshot.json").is_file()


def test_locked_without_a_backup(tmp_path):
    with pytest.raises(AlreadyRestored), Guardian(tmp_path, tmp_path / "none").locked(0):
        pass
    with pytest.raises(FileNotFoundError):
        Guardian.resume(tmp_path, tmp_path / "none")


def test_protect_waits_for_the_deletion_of_an_earlier_backup(tmp_path, monkeypatch):
    monkeypatch.setattr(guardian_mod, "LOCK_WAIT", 0.0)
    guardian = Guardian(tmp_path / "ck3", tmp_path / "out" / "backups")
    guardian.backup_dir.mkdir(parents=True)
    with file_lock(lock_path(guardian.backup_dir), {}, 0), pytest.raises(RestoreBusy):
        guardian.protect()
    guardian.protect()


def test_the_backup_of_a_read_only_file_is_deleted(tmp_path, monkeypatch):
    settings = tmp_path / "ck3" / "pdx_settings.txt"
    _write(settings, "settings")
    settings.chmod(stat.S_IREAD)
    guardian = Guardian(tmp_path / "ck3", tmp_path / "backups")
    guardian.protect()
    copy = tmp_path / "backups" / "root" / "pdx_settings.txt"
    seen = []
    real_rmtree = guardian_mod.shutil.rmtree

    def _rmtree(path, **kwargs):  # only Windows needs the copy to be writable
        seen.append(bool(copy.stat().st_mode & stat.S_IWRITE))
        real_rmtree(path, **kwargs)

    monkeypatch.setattr(guardian_mod.shutil, "rmtree", _rmtree)
    guardian.restore(tmp_path / "output")
    assert guardian.discard()
    assert seen == [True] and not (tmp_path / "backups").exists()
    assert not settings.stat().st_mode & stat.S_IWRITE  # the player's file stays as it was
    settings.chmod(stat.S_IREAD | stat.S_IWRITE)


def test_discard_deletes_the_snapshot_first(tmp_path, monkeypatch):
    guardian = Guardian(tmp_path / "ck3", tmp_path / "backups")
    _write(tmp_path / "ck3" / "pdx_settings.txt", "mine")
    guardian.protect()
    monkeypatch.setattr(guardian_mod.shutil, "rmtree", lambda *args, **kwargs: None)
    assert guardian.discard()
    assert guardian_mod.backup_id(guardian.backup_dir) is None


def test_discard_keeps_everything_when_the_snapshot_cannot_be_deleted(tmp_path, monkeypatch):
    guardian = Guardian(tmp_path / "ck3", tmp_path / "backups")
    _write(tmp_path / "ck3" / "pdx_settings.txt", "mine")
    guardian.protect()

    def refuse(*_args, **_kwargs):
        raise PermissionError("open in another program")

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", refuse)
        assert not guardian.discard()
    assert (guardian.backup_dir / "root" / "pdx_settings.txt").is_file()


def test_discard_tries_again_while_the_snapshot_is_being_read(tmp_path, monkeypatch):
    guardian = Guardian(tmp_path / "ck3", tmp_path / "backups")
    guardian.protect()
    unlink, refusals = Path.unlink, [1, 2]

    def busy(self, *args, **kwargs):
        if refusals:
            refusals.pop()
            raise PermissionError("open in another program")
        return unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", busy)
    assert guardian.discard()
    assert not guardian.backup_dir.exists()


def test_a_save_is_refused_when_windows_cannot_tell_two_names_apart(tmp_path, monkeypatch):
    user_dir = tmp_path / "ck3"
    _write(user_dir / "save games" / "stra\u00dfe.ck3", "my campaign")
    _write(user_dir / "save games" / "strasse.ck3", "loaded")
    guardian = Guardian(user_dir, tmp_path / "backups")
    guardian.protect(user_dir / "save games" / "strasse.ck3")
    assert guardian.why_not_save("save strasse") is None

    def refused(one, other):
        raise PermissionError("access denied")

    monkeypatch.setattr(guardian_mod.os.path, "samefile", refused)
    assert "has no backup" in guardian.why_not_save("save strasse")


@pytest.mark.parametrize("name", ["save games", "dlc_load.json"])
def test_the_other_files_come_back_when_windows_refuses_to_look_at_one(tmp_path, monkeypatch, name):
    user_dir, output = tmp_path / "ck3", tmp_path / "out"
    _write(user_dir / "pdx_settings.txt", "before")
    _write(user_dir / "save games" / "mine.ck3", "mine")
    guardian = Guardian(user_dir, output / "backup")
    guardian.protect()
    _write(user_dir / "pdx_settings.txt", "changed by the run")
    look = guardian_mod._mode

    def refuses_one(path):
        if path == user_dir / name:
            raise PermissionError("access denied")
        return look(path)

    monkeypatch.setattr(guardian_mod, "_mode", refuses_one)
    report = guardian.restore(output)
    assert report.restored == ["pdx_settings.txt"]
    assert len(report.anomalies) == 1 and "access denied" in report.anomalies[0]
    assert (user_dir / "save games" / "mine.ck3").read_text(encoding="utf-8") == "mine"


def test_a_replaced_file_never_leaves_the_output_folder(tmp_path):
    guardian = Guardian(tmp_path / "ck3", tmp_path / "out" / "backups")
    settings = tmp_path / "ck3" / "pdx_settings.txt"
    _write(settings, "before")
    guardian.protect()
    _write(settings, "played since")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    try:
        (tmp_path / "out" / guardian_mod.REPLACED_DIR).symlink_to(
            elsewhere, target_is_directory=True
        )
    except OSError:
        pytest.skip("symbolic links are not allowed here")
    report = Guardian.resume(tmp_path / "ck3", guardian.backup_dir).restore(tmp_path / "out")
    assert "is a link to another folder" in report.anomalies[0]
    assert settings.read_text(encoding="utf-8") == "played since"
    assert list(elsewhere.iterdir()) == []


def test_the_temporary_files_of_run_are_those_the_modules_write():
    assert guardian_mod.RUN_FILE_PATTERNS == (
        f"{live_script.FILE_PREFIX}*.txt",
        f"{_date_prefix()}*.txt",
    )


def _date_prefix() -> str:
    """Read in the source: the module needs Windows."""
    source = Path(guardian_mod.__file__).with_name("error_log_probe.py")
    return re.search(r'^FILE_PREFIX = "(.+)"$', source.read_text(encoding="utf-8"), re.M).group(1)


def test_a_failed_launch_waits_for_the_process_that_watches_over_the_backup(tmp_path, monkeypatch):
    """Otherwise ``record_watcher`` could write ``snapshot.json`` again in a deleted backup."""
    guard = Guardian(tmp_path / "ck3", tmp_path / "backups")
    _write(guard.user_dir / "dlc_load.json", "{}")
    guard.protect()
    began, still_there = threading.Event(), []
    write = guardian_mod._write_snapshot

    def slowly(backup_dir, data):
        if threading.current_thread() is watcher:
            began.set()
            time.sleep(0.3)
            still_there.append((backup_dir / "snapshot.json").is_file())
        write(backup_dir, data)

    monkeypatch.setattr(guardian_mod, "_write_snapshot", slowly)
    watcher = threading.Thread(target=guardian_mod.record_watcher, args=(guard.backup_dir,))
    watcher.start()
    assert began.wait(10)
    assert guard.undo_mod_list() is None
    watcher.join(10)
    assert still_there and all(still_there), "deleted by the failed launch"
    assert not guard.backup_dir.exists()
