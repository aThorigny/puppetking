"""Offline unit tests for headless load checks (check_load)."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

import puppetking
from puppetking import load_check as load_check_mod
from puppetking.game import PilotError
from puppetking.load_check import LoadCheckResult, check_load

_HISTORY_OK_LOG = (
    "[00:00:10] [pdx_mod.cpp:100]: My Mod|mod/my_mod.mod|Enabled\n"
    "[00:00:35] [history.cpp:200]: Completed running through post-history.\n"
    "[00:00:36] [application.cpp:300]: Quit: Quit from inside game\n"
)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _setup_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path, Path]:
    user_dir = tmp_path / "ck3"
    (user_dir / "logs").mkdir(parents=True, exist_ok=True)
    (user_dir / "save games").mkdir(parents=True, exist_ok=True)
    exe = tmp_path / "binaries" / "ck3.exe"
    _write(exe, "")
    output = tmp_path / "out"
    monkeypatch.setattr(load_check_mod, "find_exe", lambda: exe)
    monkeypatch.setattr(load_check_mod, "find_user_dir", lambda: user_dir)
    monkeypatch.setattr(load_check_mod, "is_game_running", lambda: False)
    monkeypatch.setattr(load_check_mod.time, "sleep", lambda _: None)
    return user_dir, exe, output


def _patch_popen(
    monkeypatch: pytest.MonkeyPatch,
    *,
    user_dir: Path,
    debug_text: str | None = None,
    error_text: str | None = None,
    append_error: bool = False,
    returncode: int = 0,
    timeout_once: bool = False,
    on_wait=None,
) -> list[dict]:
    calls: list[dict] = []

    class _FakePopen:
        pid = 4321

        def __init__(self, args, cwd=None):
            self.args = list(args)
            self.cwd = cwd
            self._wait_calls = 0
            calls.append({"args": self.args, "cwd": cwd})

        def wait(self, timeout=None):
            self._wait_calls += 1
            if on_wait is not None and self._wait_calls == 1:
                on_wait()
            if timeout_once and self._wait_calls == 1:
                raise subprocess.TimeoutExpired(self.args, timeout or 0)
            if self._wait_calls == 1:
                if debug_text is not None:
                    _write(user_dir / "logs" / "debug.log", debug_text)
                if error_text is not None:
                    err_path = user_dir / "logs" / "error.log"
                    if append_error and err_path.exists():
                        with err_path.open("a", encoding="utf-8") as f:
                            f.write(error_text)
                    else:
                        _write(err_path, error_text)
            return returncode

    monkeypatch.setattr(load_check_mod.subprocess, "Popen", _FakePopen)
    return calls


# --- Exports -----------------------------------------------------------------


def test_public_exports():
    assert puppetking.check_load is check_load
    assert puppetking.LoadCheckResult is LoadCheckResult
    assert "check_load" in puppetking.__all__
    assert "LoadCheckResult" in puppetking.__all__


# --- Load check outcomes -----------------------------------------------------


def test_check_load_ok_with_history_and_mod(tmp_path, monkeypatch):
    user_dir, _, output = _setup_env(tmp_path, monkeypatch)
    _patch_popen(monkeypatch, user_dir=user_dir, debug_text=_HISTORY_OK_LOG, returncode=0)

    result = check_load(output=output, mods=("mod/my_mod.mod",))

    assert isinstance(result, LoadCheckResult)
    assert result.exit_code == 0
    assert result.duration >= 0
    assert result.history_done is True
    assert result.missing_mods == []
    assert result.errors == []
    assert result.ok is True
    assert result.report.anomalies == []


def test_check_load_missing_history_marker(tmp_path, monkeypatch):
    user_dir, _, output = _setup_env(tmp_path, monkeypatch)
    _patch_popen(
        monkeypatch,
        user_dir=user_dir,
        debug_text="[00:00:05] [application.cpp:10]: Quit: Quit from inside game\n",
        returncode=0,
    )

    result = check_load(output=output)

    assert result.exit_code == 0
    assert result.history_done is False
    assert result.ok is False


def test_check_load_missing_mod(tmp_path, monkeypatch):
    user_dir, _, output = _setup_env(tmp_path, monkeypatch)
    _patch_popen(monkeypatch, user_dir=user_dir, debug_text=_HISTORY_OK_LOG, returncode=0)

    result = check_load(output=output, mods=("mod/my_mod.mod", "mod/missing.mod"))

    assert result.history_done is True
    assert result.missing_mods == ["mod/missing.mod"]
    assert result.ok is False


def test_check_load_nonzero_exit_code_does_not_raise(tmp_path, monkeypatch):
    user_dir, _, output = _setup_env(tmp_path, monkeypatch)
    _patch_popen(monkeypatch, user_dir=user_dir, debug_text=_HISTORY_OK_LOG, returncode=1)

    result = check_load(output=output)

    assert result.exit_code == 1
    assert result.history_done is True
    assert result.ok is False


# --- Timeout & cleanup -------------------------------------------------------


def test_check_load_timeout_kills_process_restores_and_raises(tmp_path, monkeypatch):
    user_dir, _, output = _setup_env(tmp_path, monkeypatch)
    settings = user_dir / "pdx_settings.txt"
    _write(settings, "original-settings")
    killed: list[list[str]] = []

    def _fake_run(cmd, **kwargs):
        killed.append(list(cmd))

    monkeypatch.setattr(load_check_mod.subprocess, "run", _fake_run)
    _patch_popen(
        monkeypatch,
        user_dir=user_dir,
        timeout_once=True,
        on_wait=lambda: _write(settings, "modified-during-run"),
    )

    with pytest.raises(PilotError, match=r"did not exit after 12 s: terminated, player files"):
        check_load(output=output, timeout=12)

    assert killed == [["taskkill", "/PID", "4321", "/F"]]
    assert settings.read_text(encoding="utf-8") == "original-settings"
    assert not (output / "_guardian_backup").exists()


# --- error.log handling ------------------------------------------------------


def test_check_load_ignores_preexisting_error_log_lines_on_append(tmp_path, monkeypatch):
    user_dir, _, output = _setup_env(tmp_path, monkeypatch)
    _write(user_dir / "logs" / "error.log", "old error 1\nold error 2\n")
    _patch_popen(
        monkeypatch,
        user_dir=user_dir,
        debug_text=_HISTORY_OK_LOG,
        error_text="new error 1\nnew error 2\n",
        append_error=True,
        returncode=0,
    )

    result = check_load(output=output)

    assert result.errors == ["new error 1", "new error 2"]


def test_check_load_reads_recreated_error_log(tmp_path, monkeypatch):
    user_dir, _, output = _setup_env(tmp_path, monkeypatch)
    _write(
        user_dir / "logs" / "error.log",
        "previous session error line one\nprevious session error line two\n",
    )
    _patch_popen(
        monkeypatch,
        user_dir=user_dir,
        debug_text=_HISTORY_OK_LOG,
        error_text="fresh launch error\n",
        append_error=False,
        returncode=0,
    )

    result = check_load(output=output)

    assert result.errors == ["fresh launch error"]


# --- dlc_load.json lifecycle -------------------------------------------------


def test_check_load_removes_created_dlc_load(tmp_path, monkeypatch):
    user_dir, _, output = _setup_env(tmp_path, monkeypatch)
    dlc_load = user_dir / "dlc_load.json"
    observed: list[dict] = []

    def _inspect_during_run():
        observed.append(json.loads(dlc_load.read_text(encoding="utf-8")))

    _patch_popen(
        monkeypatch,
        user_dir=user_dir,
        debug_text=_HISTORY_OK_LOG,
        on_wait=_inspect_during_run,
    )

    result = check_load(output=output, mods=("mod/my_mod.mod",))

    assert result.ok is True
    assert observed == [{"enabled_mods": ["mod/my_mod.mod"], "disabled_dlcs": []}]
    assert not dlc_load.exists()
    assert not (output / "_guardian_backup").exists()


def test_check_load_restores_existing_dlc_load(tmp_path, monkeypatch):
    user_dir, _, output = _setup_env(tmp_path, monkeypatch)
    dlc_load = user_dir / "dlc_load.json"
    original = json.dumps(
        {"enabled_mods": ["mod/other.mod"], "disabled_dlcs": ["dlc/dlc001.dlc"]},
        indent=2,
    )
    _write(dlc_load, original)
    observed: list[dict] = []

    def _inspect_during_run():
        observed.append(json.loads(dlc_load.read_text(encoding="utf-8")))

    _patch_popen(
        monkeypatch,
        user_dir=user_dir,
        debug_text=_HISTORY_OK_LOG,
        on_wait=_inspect_during_run,
    )

    result = check_load(output=output, mods=("mod/my_mod.mod",))

    assert result.ok is True
    assert observed == [
        {"enabled_mods": ["mod/my_mod.mod"], "disabled_dlcs": ["dlc/dlc001.dlc"]}
    ]
    assert dlc_load.read_text(encoding="utf-8") == original
    assert not (output / "_guardian_backup").exists()


# --- Pre-launch guards & arguments -------------------------------------------


def test_check_load_refuses_when_game_already_running(tmp_path, monkeypatch):
    user_dir, _, output = _setup_env(tmp_path, monkeypatch)
    monkeypatch.setattr(load_check_mod, "is_game_running", lambda: True)
    calls = _patch_popen(monkeypatch, user_dir=user_dir)

    with pytest.raises(PilotError, match="already running"):
        check_load(output=output)

    assert calls == []


def test_check_load_refuses_output_inside_save_games(tmp_path, monkeypatch):
    user_dir, _, _ = _setup_env(tmp_path, monkeypatch)
    calls = _patch_popen(monkeypatch, user_dir=user_dir)

    with pytest.raises(PilotError, match="save games"):
        check_load(output=user_dir / "save games" / "nested")

    assert calls == []


def test_check_load_launch_arguments(tmp_path, monkeypatch):
    user_dir, exe, output = _setup_env(tmp_path, monkeypatch)
    calls = _patch_popen(monkeypatch, user_dir=user_dir, debug_text=_HISTORY_OK_LOG)

    check_load(output=output, options=("-no_dlc", "-log_all"))

    assert len(calls) == 1
    args = calls[0]["args"]
    assert args[0] == str(exe)
    assert "-gdpr-compliant" in args
    assert "-debug_mode" in args
    assert "-nographics" in args
    assert "-shutdown_after_history" in args
    assert "-no_dlc" in args
    assert "-log_all" in args
    assert not any(arg.startswith("-loadsave") for arg in args)
    assert calls[0]["cwd"] == str(exe.parent)


def test_check_load_popen_failure_cleans_up_and_raises(tmp_path, monkeypatch):
    user_dir, _, output = _setup_env(tmp_path, monkeypatch)
    dlc_load = user_dir / "dlc_load.json"

    def _failing_popen(*args, **kwargs):
        raise OSError("cannot execute")

    monkeypatch.setattr(load_check_mod.subprocess, "Popen", _failing_popen)

    with pytest.raises(PilotError, match="failed to launch CK3"):
        check_load(output=output, mods=("mod/my_mod.mod",))

    assert not dlc_load.exists()
    assert not (output / "_guardian_backup").exists()


def test_check_load_ignores_stale_debug_log(tmp_path, monkeypatch):
    user_dir, _, output = _setup_env(tmp_path, monkeypatch)
    stale = user_dir / "logs" / "debug.log"
    _write(stale, _HISTORY_OK_LOG)
    os.utime(stale, (1_000_000, 1_000_000))
    _patch_popen(monkeypatch, user_dir=user_dir, returncode=0)

    result = check_load(output=output, mods=("mod/my_mod.mod",))

    assert result.history_done is False
    assert result.missing_mods == ["mod/my_mod.mod"]
    assert result.ok is False
