"""Offline unit tests for the player-file guardian."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

import puppetking.guardian as guardian_mod
from puppetking.guardian import Guardian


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


@pytest.mark.parametrize(
    "change",
    [
        {"copies": {"{user}/../notes.txt": "{backup}/root/pdx_settings.txt"}},
        {"copies": {"{user}/launcher.txt": "{backup}/root/pdx_settings.txt"}},
        {"copies": {"{user}/pdx_settings.txt": "{user}/../notes.txt"}},
        {"absent": ["../notes.txt"]},
        {"absent": ["continue_game.json"]},
        {"saves": {"../notes.txt": [1, 1]}},
        {"saves": {"a.ck3": [1]}},
        {"copies": []},
    ],
)
def test_resume_refuses_a_snapshot_with_files_it_does_not_look_after(tmp_path, change):
    user_dir, backup = tmp_path / "ck3", tmp_path / "backups"
    _write(user_dir / "pdx_settings.txt", "mine")
    notes = tmp_path / "notes.txt"
    _write(notes, "mine")
    Guardian(user_dir, backup).protect()
    text = json.dumps(change).replace("{user}", user_dir.as_posix())
    data = json.loads((backup / "snapshot.json").read_text(encoding="utf-8"))
    data.update(json.loads(text.replace("{backup}", backup.as_posix())))
    (backup / "snapshot.json").write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="snapshot.json"):
        Guardian.resume(user_dir, backup)
    assert notes.read_text(encoding="utf-8") == "mine"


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
