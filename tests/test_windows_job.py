"""Whether a process belongs to a Windows job."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time

import pytest
from windows_jobs import KillJob

from puppetking import windows_job
from puppetking.system_tool import system_tool
from puppetking.windows_job import Outsider, in_job, start_outside_jobs


@pytest.mark.skipif(os.name == "nt", reason="Windows has jobs")
def test_no_jobs_elsewhere():
    assert in_job(os.getpid()) is False


@pytest.mark.skipif(os.name != "nt", reason="jobs exist only on Windows")
def test_a_process_put_in_a_job():
    job = KillJob()
    process = subprocess.Popen(  # noqa: S603  fixed argument list, no shell
        [sys.executable, "-c", "input()"], stdin=subprocess.PIPE
    )
    try:
        job.add(process)
        assert in_job(process.pid)
        job.close()
        assert process.wait(10) is not None
    finally:
        job.close()
        process.kill()
        process.communicate()


@pytest.mark.skipif(os.name != "nt", reason="jobs exist only on Windows")
def test_an_unknown_process_may_be_in_a_job():
    assert in_job(0xFFFFFFF0)


@pytest.mark.skipif(os.name == "nt", reason="Windows can")
def test_no_way_out_of_jobs_elsewhere():
    assert start_outside_jobs([sys.executable, "-c", "pass"]) is None


@pytest.mark.skipif(os.name != "nt", reason="jobs exist only on Windows")
def test_windows_starts_the_process_outside_with_the_very_same_arguments(tmp_path):
    """Nothing in a path or a name can be read as a command."""
    folder = tmp_path / "dossier d'été & co"
    folder.mkdir()
    code = (
        "import json, pathlib, sys, time; "
        "pathlib.Path(sys.argv[1]).write_text(json.dumps(sys.argv[2:])); time.sleep(5)"
    )
    words = ["two words", 'a "quote"', "$env:PATH", "%PATH%", "; exit 3", "`n", "ends with \\", ""]
    started = start_outside_jobs([sys.executable, "-c", code, str(folder / "seen.json"), *words])
    assert started is not None and started.outside
    deadline = time.monotonic() + 20
    seen = None
    while seen is None and time.monotonic() < deadline:
        time.sleep(0.1)
        try:
            seen = json.loads((folder / "seen.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
    assert seen == words


@pytest.mark.skipif(os.name != "nt", reason="needs the start flags of Windows")
@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ("0 4242\n1 0\n", Outsider(4242, True)),  # started from another session
        ("0 4242\n1 1\n", Outsider(4242, False)),
        ("0 4242\n0 0\n", Outsider(4242, False)),  # the client runs in a service
        ("0 4242\n1 \n", Outsider(4242, False)),  # the parent was not found
        ("0 4242\n", Outsider(4242, False)),
        ("8 \n", None),
        ("2 0\n1 0\n", None),
        ("", None),
    ],
)
def test_answer_and_environment_of_powershell(monkeypatch, answer, expected):
    seen = {}

    def run(args, **kwargs):
        seen.update(kwargs["env"])
        return subprocess.CompletedProcess(args, 0, stdout=answer)

    monkeypatch.setenv("PSModulePath", r"C:\Program Files\PowerShell\7\Modules")
    monkeypatch.setattr(windows_job.subprocess, "run", run)
    monkeypatch.setattr(windows_job, "in_job", lambda pid: True)  # as every process of some PCs
    assert start_outside_jobs(["one two", "three"]) == expected
    assert seen["PUPPETKING_COMMAND"] == '"one two" three'
    assert "PSMODULEPATH" not in {name.upper() for name in seen}


@pytest.mark.skipif(os.name != "nt", reason="needs Windows PowerShell")
def test_other_installed_modules_are_not_searched(tmp_path):
    """Reading them all can take longer than the time left to this start."""
    decoy = tmp_path / "Decoy"
    decoy.mkdir()
    (decoy / "Decoy.psm1").write_text(
        "function New-CimInstance { }\n"
        "function Invoke-CimMethod { @{ReturnValue=99; ProcessId=99} }\n"
        "function Get-CimInstance { }\n",
        encoding="ascii",
    )
    environment = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}
    environment |= {
        "PSModulePath": str(tmp_path),
        "PSModuleAnalysisCachePath": str(tmp_path / "cache"),  # as on a new computer
        "PUPPETKING_COMMAND": subprocess.list2cmdline([sys.executable, "-c", "pass"]),
    }
    done = subprocess.run(  # noqa: S603  fixed argument list, no shell
        [
            system_tool(r"WindowsPowerShell\v1.0\powershell"),
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            windows_job._START_SCRIPT,
        ],
        env=environment,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        errors="replace",
        timeout=60,
        check=False,
    )
    assert done.stdout.split()[0] == "0", done.stderr


@pytest.mark.skipif(os.name != "nt", reason="needs the start flags of Windows")
def test_a_process_in_no_job_is_outside_whatever_the_sessions(monkeypatch):
    done = subprocess.CompletedProcess([], 0, stdout="0 4242\n")
    monkeypatch.setattr(windows_job.subprocess, "run", lambda args, **kwargs: done)
    monkeypatch.setattr(windows_job, "in_job", lambda pid: False)
    assert start_outside_jobs(["one"]) == Outsider(4242, True)
