"""Offline unit tests for headless load checks (check_load)."""

from __future__ import annotations

import json
import os
import subprocess
from collections import namedtuple
from pathlib import Path

import pytest

import puppetking
from puppetking import game as game_mod
from puppetking import guardian as guardian_mod
from puppetking import leftovers
from puppetking import load_check as load_check_mod
from puppetking.game import PilotError
from puppetking.guardian import Report, lock_path
from puppetking.load_check import LoadCheckResult, check_load
from puppetking.restore_lock import file_lock
from puppetking.system_tool import system_tool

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
    monkeypatch.setattr(game_mod, "default_user_dir", lambda: user_dir)
    monkeypatch.setattr(game_mod, "is_game_running", lambda: False)  # for the queue
    monkeypatch.setattr(load_check_mod, "is_game_running", lambda: False)
    clock = [0.0]  # fake clock: sleeping advances it, so polling loops end at once

    def _fake_sleep(seconds: float) -> None:
        clock[0] += seconds

    monkeypatch.setattr(load_check_mod.time, "sleep", _fake_sleep)
    monkeypatch.setattr(load_check_mod.time, "monotonic", lambda: clock[0])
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
    timeout_always: bool = False,
    wait_exc: BaseException | None = None,
    on_wait=None,
) -> list[dict]:
    calls: list[dict] = []

    class _FakePopen:
        pid = 4321

        def __init__(self, args, cwd=None):
            self.args = list(args)
            self.cwd = cwd
            self._wait_calls = 0
            self._returncode: int | None = None
            self._hung = False
            calls.append({"args": self.args, "cwd": cwd, "proc": self})

        def poll(self) -> int | None:
            """First poll runs the scenario; a hung game keeps returning None."""
            if self._returncode is not None:
                return self._returncode
            if self._hung:
                return None
            self._wait_calls += 1
            if on_wait is not None:
                on_wait()
            if wait_exc is not None:
                self._hung = True
                raise wait_exc
            if timeout_always or timeout_once:
                self._hung = True
                return None
            if debug_text is not None:
                _write(user_dir / "logs" / "debug.log", debug_text)
            if error_text is not None:
                err_path = user_dir / "logs" / "error.log"
                if append_error and err_path.exists():
                    with err_path.open("a", encoding="utf-8") as f:
                        f.write(error_text)
                else:
                    _write(err_path, error_text)
            self._returncode = returncode
            return returncode

        def wait(self, timeout=None):
            """Only used after taskkill: the game exits, unless timeout_always."""
            if self._returncode is not None:
                return self._returncode
            if timeout_always:
                raise subprocess.TimeoutExpired(self.args, timeout or 0)
            self._returncode = 1
            return 1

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

    assert killed == [[system_tool("taskkill"), "/PID", "4321", "/F"]]
    assert settings.read_text(encoding="utf-8") == "original-settings"
    assert not (output / "_guardian_backup").exists()


def test_check_load_keyboard_interrupt_kills_restores_and_reraises(tmp_path, monkeypatch):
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
        wait_exc=KeyboardInterrupt(),
        on_wait=lambda: _write(settings, "modified-during-run"),
    )

    with pytest.raises(KeyboardInterrupt):
        check_load(output=output)

    assert killed == [[system_tool("taskkill"), "/PID", "4321", "/F"]]
    assert settings.read_text(encoding="utf-8") == "original-settings"
    assert not (output / "_guardian_backup").exists()


def test_check_load_double_timeout_skips_restore_and_keeps_backups(tmp_path, monkeypatch):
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
        timeout_always=True,
        on_wait=lambda: _write(settings, "modified-during-run"),
    )

    with pytest.raises(PilotError, match="restore skipped"):
        check_load(output=output, timeout=10)

    assert killed == [[system_tool("taskkill"), "/PID", "4321", "/F"]]
    assert settings.read_text(encoding="utf-8") == "modified-during-run"
    assert (output / "_guardian_backup").exists()


def test_check_load_another_instance_after_launch_skips_restore(tmp_path, monkeypatch):
    user_dir, _, output = _setup_env(tmp_path, monkeypatch)
    settings = user_dir / "pdx_settings.txt"
    _write(settings, "original-settings")
    running_states = iter([False, True])
    monkeypatch.setattr(load_check_mod, "is_game_running", lambda: next(running_states))
    _patch_popen(
        monkeypatch,
        user_dir=user_dir,
        debug_text=_HISTORY_OK_LOG,
        on_wait=lambda: _write(settings, "modified-during-run"),
    )

    with pytest.raises(PilotError, match="another CK3 instance"):
        check_load(output=output)

    assert settings.read_text(encoding="utf-8") == "modified-during-run"
    assert (output / "_guardian_backup").exists()


def test_check_load_restores_nothing_when_windows_cannot_tell_if_ck3_runs(tmp_path, monkeypatch):
    user_dir, _, output = _setup_env(tmp_path, monkeypatch)
    settings = user_dir / "pdx_settings.txt"
    _write(settings, "original-settings")
    answers = iter([False])

    def running():
        for answer in answers:
            return answer
        raise PilotError("cannot tell whether Crusader Kings III is running")

    monkeypatch.setattr(load_check_mod, "is_game_running", running)
    _patch_popen(
        monkeypatch,
        user_dir=user_dir,
        debug_text=_HISTORY_OK_LOG,
        on_wait=lambda: _write(settings, "modified-during-run"),
    )
    with pytest.raises(PilotError, match="cannot tell .* player files not restored"):
        check_load(output=output)
    assert settings.read_text(encoding="utf-8") == "modified-during-run"
    assert (output / "_guardian_backup" / "snapshot.json").is_file()


def test_check_load_gives_up_when_the_backup_stays_locked(tmp_path, monkeypatch):
    user_dir, _, output = _setup_env(tmp_path, monkeypatch)
    monkeypatch.setattr(guardian_mod, "LOCK_WAIT", 0.0)
    held = file_lock(lock_path(output / "_guardian_backup"), {"pid": 99}, 0)
    _patch_popen(
        monkeypatch, user_dir=user_dir, debug_text=_HISTORY_OK_LOG, on_wait=held.__enter__
    )
    with pytest.raises(PilotError, match="process 99 is using the backup"):
        check_load(output=output)
    held.__exit__(None, None, None)
    assert (output / "_guardian_backup" / "snapshot.json").is_file()


def test_check_load_changes_nothing_after_another_process_restored(tmp_path, monkeypatch):
    user_dir, _, output = _setup_env(tmp_path, monkeypatch)

    def restored_by_another():
        guardian_mod.Guardian.resume(user_dir, output / "_guardian_backup").discard()
        _write(user_dir / "dlc_load.json", "chosen since")

    _patch_popen(
        monkeypatch, user_dir=user_dir, debug_text=_HISTORY_OK_LOG, on_wait=restored_by_another
    )
    result = check_load(output=output, mods=("mod/my_mod.mod",))
    assert result.report == Report(already_restored=True)
    assert (user_dir / "dlc_load.json").read_text(encoding="utf-8") == "chosen since"


def test_check_load_timeout_with_restore_anomaly_reports_anomaly_and_backup_dir(
    tmp_path, monkeypatch
):
    user_dir, _, output = _setup_env(tmp_path, monkeypatch)
    monkeypatch.setattr(load_check_mod.subprocess, "run", lambda *a, **kw: None)
    monkeypatch.setattr(
        load_check_mod.Guardian,
        "restore",
        lambda self, out: Report(
            restored=[],
            moved=[],
            anomalies=["could not restore pdx_settings.txt: locked"],
        ),
    )
    _patch_popen(monkeypatch, user_dir=user_dir, timeout_once=True)

    with pytest.raises(PilotError) as exc_info:
        check_load(output=output, timeout=12)

    msg = str(exc_info.value)
    assert "player files restored" not in msg
    assert "could not restore pdx_settings.txt: locked" in msg
    assert str(output.resolve() / "_guardian_backup") in msg
    assert (output / "_guardian_backup").exists()


def test_check_load_moves_new_save_to_output(tmp_path, monkeypatch):
    user_dir, _, output = _setup_env(tmp_path, monkeypatch)
    new_save = user_dir / "save games" / "new.ck3"
    _patch_popen(
        monkeypatch,
        user_dir=user_dir,
        debug_text=_HISTORY_OK_LOG,
        on_wait=lambda: _write(new_save, "save-data"),
    )

    result = check_load(output=output)

    moved_save = output.resolve() / "new.ck3"
    assert moved_save.is_file()
    assert not new_save.exists()
    assert moved_save in result.report.moved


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


def test_check_load_refuses_insufficient_disk_space(tmp_path, monkeypatch):
    user_dir, _, output = _setup_env(tmp_path, monkeypatch)
    _write(user_dir / "pdx_settings.txt", "x" * 1024)
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(load_check_mod.shutil, "disk_usage", lambda _: usage(100, 100, 0))
    calls = _patch_popen(monkeypatch, user_dir=user_dir)

    with pytest.raises(PilotError, match="insufficient disk space"):
        check_load(output=output)

    assert calls == []


def test_check_load_refuses_loadsave_option(tmp_path, monkeypatch):
    user_dir, _, output = _setup_env(tmp_path, monkeypatch)
    protect_calls: list[Path] = []
    monkeypatch.setattr(
        load_check_mod.Guardian,
        "protect",
        lambda self, loaded_save=None: protect_calls.append(self.backup_dir),
    )
    calls = _patch_popen(monkeypatch, user_dir=user_dir)

    with pytest.raises(ValueError, match="-loadsave"):
        check_load(output=output, options=("-loadsave=x",))

    with pytest.raises(ValueError, match="-LoadSave"):
        check_load(output=output, options=("-LoadSave=x",))

    assert calls == []
    assert protect_calls == []


def test_wait_exit_polls_until_the_game_exits(monkeypatch):
    sleeps: list[float] = []
    monkeypatch.setattr(load_check_mod.time, "sleep", sleeps.append)

    class _Proc:
        args = ("ck3.exe",)
        def __init__(self):
            self.codes = [None, None, 0]

        def poll(self):
            return self.codes.pop(0)

    assert load_check_mod._wait_exit(_Proc(), timeout=60) == 0
    assert sleeps == [0.5, 0.5]


def test_wait_exit_raises_timeout_expired(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(load_check_mod.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(load_check_mod.time, "sleep", lambda s: clock.__setitem__(0, clock[0] + s))

    class _Proc:
        args = ("ck3.exe",)

        def poll(self):
            return None

    with pytest.raises(subprocess.TimeoutExpired):
        load_check_mod._wait_exit(_Proc(), timeout=2)
    assert clock[0] >= 2


# --- Separate user folder ----------------------------------------------------


def test_check_load_uses_the_given_user_dir(tmp_path, monkeypatch):
    player_dir, _, output = _setup_env(tmp_path, monkeypatch)
    _write(player_dir / "dlc_load.json", "player list")
    _write(player_dir / "logs" / "debug.log", "player log")
    other = tmp_path / "other user"
    calls = _patch_popen(
        monkeypatch, user_dir=other, debug_text=_HISTORY_OK_LOG, error_text="[10:00:00] oops\n"
    )
    other.mkdir()

    result = check_load(output=output, mods=("mod/my_mod.mod",), user_dir=other)

    assert f"-userdir={other.resolve().as_posix()}/" in calls[0]["args"]
    assert result.ok
    assert result.log_written is True
    assert result.errors == ["[10:00:00] oops"]
    assert (player_dir / "dlc_load.json").read_text(encoding="utf-8") == "player list"


def test_check_load_says_when_no_log_was_written(tmp_path, monkeypatch):
    user_dir, _, output = _setup_env(tmp_path, monkeypatch)
    _patch_popen(monkeypatch, user_dir=user_dir)
    result = check_load(output=output)
    assert result.log_written is False
    assert result.ok is False


def test_check_load_refuses_two_user_folders(tmp_path):
    with pytest.raises(ValueError, match="cannot be used together"):
        check_load(output=tmp_path, user_dir=tmp_path, options=("-userdir=C:/x/",))


def test_check_load_timeout_has_its_own_error(tmp_path, monkeypatch):
    user_dir, _, output = _setup_env(tmp_path, monkeypatch)
    monkeypatch.setattr(load_check_mod.subprocess, "run", lambda *a, **kw: None)
    _patch_popen(monkeypatch, user_dir=user_dir, timeout_once=True)
    with pytest.raises(load_check_mod.LoadTimeout, match="player files restored"):
        check_load(output=output, timeout=1)


@pytest.mark.parametrize("variable", [False, True])
def test_check_load_refuses_a_folder_the_game_would_not_use(tmp_path, monkeypatch, variable):
    user_dir, _, output = _setup_env(tmp_path, monkeypatch)
    calls = _patch_popen(monkeypatch, user_dir=user_dir)
    other = tmp_path / "other"
    other.mkdir()
    if variable:
        monkeypatch.setenv("CK3_USER_DIR", str(other))
    options = () if variable else (f"-userdir={other}/",)
    with pytest.raises(PilotError) as caught:
        check_load(output=output, options=options)
    assert str(other) in str(caught.value) and str(user_dir) in str(caught.value)
    assert calls == [] and not output.exists()


def test_check_load_refuses_a_missing_user_dir(tmp_path, monkeypatch):
    user_dir, _, output = _setup_env(tmp_path, monkeypatch)
    calls = _patch_popen(monkeypatch, user_dir=user_dir)
    with pytest.raises(PilotError, match="not found"):
        check_load(output=output, user_dir=tmp_path / "missing")
    assert calls == [] and not (tmp_path / "missing").exists()


def test_check_load_refuses_while_another_run_has_files_to_put_back(tmp_path, monkeypatch):
    user_dir, _, output = _setup_env(tmp_path, monkeypatch)
    calls = _patch_popen(monkeypatch, user_dir=user_dir, debug_text=_HISTORY_OK_LOG)
    earlier = guardian_mod.Guardian(user_dir, tmp_path / "earlier" / "_guardian_backup")
    earlier.protect()
    with pytest.raises(PilotError, match="were not put back"):
        check_load(output=output)
    assert calls == [] and not output.exists()

    # A folder made for one launch holds no file of the player.
    assert check_load(output=output, temporary_user_dir=True).history_done
    assert len(list(leftovers.folder().glob("*.json"))) == 1
    earlier.restore(earlier.backup_dir.parent)
    assert check_load(output=output).history_done
    assert list(leftovers.folder().glob("*.json")) == []


def test_check_load_says_where_a_kept_backup_is(tmp_path, monkeypatch):
    user_dir, _, output = _setup_env(tmp_path, monkeypatch)
    campaign = user_dir / "save games" / "campaign.ck3"
    _write(campaign, "campaign")
    _patch_popen(
        monkeypatch, user_dir=user_dir, debug_text=_HISTORY_OK_LOG, on_wait=campaign.unlink
    )
    report = check_load(output=output).report
    assert report.anomalies == ["missing save: campaign.ck3"] and report.unrestored == []
    backup = output.resolve() / "_guardian_backup"
    log = (output / "pilot_log.txt").read_text(encoding="utf-8")
    assert f"the backup is kept in {backup}" in log
