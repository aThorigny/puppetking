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

    monkeypatch.setattr(guardian_mod.shutil, "move", _fail_move)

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
