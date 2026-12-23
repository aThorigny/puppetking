"""Whether a process belongs to a Windows job."""

from __future__ import annotations

import os
import subprocess
import sys

import pytest
from windows_jobs import KillJob

from puppetking.windows_job import in_job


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
