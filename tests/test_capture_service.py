"""Offline unit tests for the out-of-process capture worker.

The real worker script runs with a stand-in for ``windows_capture``, so that it can
crash or freeze on demand. No window, no Pillow and no NumPy needed.
"""

from __future__ import annotations

import ctypes
import gc
import importlib.util
import io
import os
import subprocess
import sys
import threading
import time
import weakref
from pathlib import Path
from types import SimpleNamespace

import pytest

from puppetking import screen as screen_mod
from puppetking.game import PilotError
from puppetking.screen import CaptureService, Screen

SERVICE_PATH = (
    Path(__file__).resolve().parents[1] / "src" / "puppetking" / "capture_service.py"
)

# Each capture takes the next word of PLAN (the last one is repeated) and adds a line to LOG.
_FAKE_LIBRARY = '''\
import atexit
import os
import threading
import time

PLAN = {plan!r}.split()
LOG = {log!r}


def note(text):
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(f"{{os.getpid()}} {{text}}\\n")


if "exit" in PLAN:
    atexit.register(note, "exit")


def next_mode():
    with open(LOG, "a+", encoding="utf-8") as f:
        f.seek(0)
        used = sum(" capture " in line for line in f)
    return PLAN[min(used, len(PLAN) - 1)]


class Pixels:
    """2 x 1 window: one red pixel, one blue pixel, in BGRA."""

    shape = (1, 2, 4)

    def __getitem__(self, key):
        assert key == (slice(None), slice(None), slice(2, None, -1)), key
        return self

    def tobytes(self):
        return bytes([255, 0, 0, 0, 0, 255])


class Frame:
    frame_buffer = Pixels()


class InnerControl:
    def stop(self):
        pass


class Control:
    def __init__(self, mode):
        self.mode = mode

    def _end(self, how):
        note(how)
        if self.mode == "crash-at-end":
            os._exit(5)
        if self.mode == "freeze-at-end":
            time.sleep(60)
        if self.mode == "error-at-end":
            raise RuntimeError("session already closed")

    def wait(self):
        self._end("wait")

    def stop(self):
        self._end("stop")


class WindowsCapture:
    def __init__(self, cursor_capture, draw_border, window_hwnd):
        self.handlers = {{}}
        self.hwnd = window_hwnd

    def event(self, handler):
        self.handlers[handler.__name__] = handler
        return handler

    def start_free_threaded(self):
        mode = next_mode()
        note(f"capture {{self.hwnd}}")
        if mode == "crash":
            os._exit(5)
        if mode == "freeze":
            time.sleep(60)
        if mode == "refused":
            raise Exception("Failed to convert item to GraphicsCaptureItem")
        if mode == "closed":
            self.handlers["on_closed"]()
        elif mode != "no-frame":
            print("noise from the library", flush=True)
            os.write(1, b"more noise")
            frame = lambda: self.handlers["on_frame_arrived"](Frame(), InnerControl())
            threading.Thread(target=frame).start()
        return Control(mode)
'''


@pytest.fixture
def make_service(tmp_path, monkeypatch):
    """Return ``make(plan, timeout) -> (service, notes, library_log)``."""
    services: list[CaptureService] = []
    log = tmp_path / "library.log"

    def make(plan: str, timeout: float = 20.0):
        library = tmp_path / "library"
        library.mkdir()
        (library / "windows_capture.py").write_text(
            _FAKE_LIBRARY.format(plan=plan, log=str(log)), encoding="utf-8"
        )
        monkeypatch.setenv("PYTHONPATH", str(library))
        notes: list[str] = []
        service = CaptureService(timeout=timeout, log=notes.append)
        services.append(service)
        return service, notes, log

    yield make
    for service in services:
        service.close()


IMAGE = (2, 1, bytes([255, 0, 0, 0, 0, 255]))


def test_default_command_runs_the_worker_script():
    assert CaptureService()._command == [sys.executable, "-P", str(SERVICE_PATH)]


def test_captures_reuse_one_worker_and_wait_for_each_session_to_end(make_service):
    service, notes, log = make_service("ok")
    assert service.grab(1234) == IMAGE
    assert service.grab(1234) == IMAGE
    service.close()  # the worker ends its last session before it exits
    lines = log.read_text("utf-8").splitlines()
    pid = lines[0].split()[0]  # not service._proc.pid: in a Windows venv, that is a launcher
    assert lines == [
        f"{pid} capture 1234",
        f"{pid} wait",
        f"{pid} capture 1234",
        f"{pid} wait",
    ]
    assert service.restarts == 0
    assert notes == []


@pytest.mark.parametrize("plan", ["crash ok", "crash crash ok"])
def test_a_crash_does_not_stop_puppet_king(make_service, plan):
    service, notes, _ = make_service(plan)
    assert service.grab(1) == IMAGE
    crashes = plan.count("crash")
    assert service.restarts == crashes
    assert notes == ["capture service restarted (end of stream, exit code 5)"] * crashes


def test_gives_up_after_a_fixed_number_of_crashes(make_service):
    service, notes, log = make_service("crash")
    with pytest.raises(PilotError, match="after 3 attempts: end of stream, exit code 5"):
        service.grab(1)
    assert len(log.read_text("utf-8").splitlines()) == 3
    assert len(notes) == 2
    assert service._proc is None


def test_a_frozen_worker_is_replaced(make_service):
    service, notes, _ = make_service("freeze ok", timeout=5.0)
    assert service.grab(1) == IMAGE
    assert notes == ["capture service restarted (timeout (5 s))"]


def test_a_worker_that_always_freezes_gives_an_error(make_service, monkeypatch):
    spawned: list[subprocess.Popen] = []
    real_popen = subprocess.Popen

    def spy(*args, **kwargs):
        spawned.append(real_popen(*args, **kwargs))
        return spawned[-1]

    monkeypatch.setattr(screen_mod.subprocess, "Popen", spy)
    service, _, _ = make_service("freeze", timeout=0.5)
    started = time.monotonic()
    with pytest.raises(PilotError, match=r"unavailable after 3 attempts: timeout \(0.5 s\)"):
        service.grab(1)
    assert time.monotonic() - started < 15
    assert len(spawned) == 3
    assert all(proc.poll() is not None for proc in spawned)  # nothing left behind


@pytest.mark.parametrize("ending", ["crash-at-end", "freeze-at-end"])
def test_a_session_that_ends_badly_costs_no_image(make_service, ending):
    service, _, _ = make_service(f"{ending} ok", timeout=5.0)
    assert service.grab(1) == IMAGE
    assert service.restarts == 0
    assert service.grab(1) == IMAGE
    assert service.restarts == 1


def test_an_error_at_the_end_of_a_session_is_ignored(make_service):
    service, _, _ = make_service("error-at-end")
    assert service.grab(1) == IMAGE
    assert service.grab(1) == IMAGE
    assert service.restarts == 0


@pytest.mark.parametrize(
    ("plan", "message", "ending"),
    [
        ("no-frame ok", "no frame received from the game window", "stop"),
        ("closed ok", "no frame received from the game window", "wait"),
        ("refused ok", "window capture failed: Exception: Failed to convert item", None),
    ],
)
def test_an_error_of_the_window_is_reported_without_a_retry(make_service, plan, message, ending):
    service, notes, log = make_service(plan)
    with pytest.raises(PilotError, match=message):
        service.grab(1, frame_timeout=0.2)
    assert service.grab(1) == IMAGE
    assert notes == []
    lines = [line.split(" ", 1)[1] for line in log.read_text("utf-8").splitlines()]
    assert lines[: 3 if ending else 2] == ["capture 1", *([ending] if ending else []), "capture 1"]


def test_missing_library_gives_the_install_hint(tmp_path, monkeypatch):
    (tmp_path / "windows_capture.py").write_text("raise ImportError('nope')", encoding="utf-8")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    service = CaptureService()
    try:
        with pytest.raises(PilotError, match=r"puppetking\[screen\].*nope"):
            service.grab(1)
        assert service.restarts == 0
    finally:
        service.close()


@pytest.mark.parametrize(
    "reply",
    [
        "struct.pack('>IIQ', 2, 1, 5) + b'12345'",  # wrong size for a 2 x 1 image
        "struct.pack('>IIQ', 2, 1, 1 << 40)",  # absurd size: must not be read
        "b'garbage from a library, long enough'",
    ],
)
def test_unreadable_replies_are_refused(tmp_path, reply):
    script = tmp_path / "bad.py"
    script.write_text(
        "import struct, sys, time\n"
        "sys.stdin.buffer.read(16)\n"
        f"sys.stdout.buffer.write({reply})\n"
        "sys.stdout.buffer.flush()\n",
        encoding="utf-8",
    )
    service = CaptureService([sys.executable, str(script)])
    with pytest.raises(PilotError, match="unavailable after 3 attempts"):
        service.grab(1)


@pytest.mark.parametrize("hwnd", [None, 0])
def test_without_a_window_no_worker_is_started(hwnd):
    service = CaptureService(["missing"])  # never the whole screen instead
    with pytest.raises(PilotError, match="no game window"):
        service.grab(hwnd)


@pytest.mark.skipif(os.name != "nt", reason="starts a Python that needs Windows")
def test_the_worker_ends_when_its_parent_dies(tmp_path, make_service):
    make_service("ok exit")  # installs the stand-in library
    code = (
        "import os; from puppetking.screen import CaptureService; s = CaptureService();"
        "s.grab(1); os._exit(3)"
    )
    path = os.pathsep.join([str(tmp_path / "library"), *filter(None, sys.path)])
    env = {**os.environ, "PYTHONPATH": path}
    parent = subprocess.run([sys.executable, "-c", code], env=env, check=False)  # noqa: S603
    assert parent.returncode == 3
    log = tmp_path / "library.log"
    deadline = time.monotonic() + 10
    while " exit" not in log.read_text("utf-8") and time.monotonic() < deadline:
        time.sleep(0.05)
    assert " exit" in log.read_text("utf-8")


def test_worker_that_cannot_start(tmp_path):
    service = CaptureService([str(tmp_path / "missing.exe")])
    with pytest.raises(PilotError, match="failed to start"):
        service.grab(1)


def test_threads_never_mix_their_captures(make_service):
    service, _, _ = make_service("ok")
    results: list[tuple[int, int, bytes]] = []
    threads = [
        threading.Thread(target=lambda: results.append(service.grab(1))) for _ in range(8)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(20)
    assert results == [IMAGE] * 8
    assert service.restarts == 0


def test_an_interrupted_capture_leaves_no_late_reply(make_service, monkeypatch):
    service, _, _ = make_service("ok")
    assert service.grab(1) == IMAGE
    first = service._proc

    def interrupted(timeout):
        raise KeyboardInterrupt

    monkeypatch.setattr(service._queue, "get", interrupted)
    with pytest.raises(KeyboardInterrupt):
        service.grab(1)
    assert first.poll() is not None
    assert service.grab(1) == IMAGE


def test_exit_code_of_a_native_crash_is_readable():
    class _Dead:
        def wait(self, timeout):
            return 0xC0000005

    assert CaptureService._exit_code(_Dead()) == ", exit code 0xc0000005"


def test_screen_captures_through_the_worker_and_closes_it(make_service, monkeypatch):
    pytest.importorskip("PIL.Image")
    make_service("ok")  # installs the stand-in library
    monkeypatch.setattr(screen_mod, "_ensure_dpi", lambda: None)
    monkeypatch.setattr(screen_mod, "_client_size", lambda hwnd: (2, 1))
    scr = Screen(hwnd=1234)
    image = scr.capture()
    assert (image.mode, image.size) == ("RGB", (2, 1))
    assert [image.getpixel((0, 0)), image.getpixel((1, 0))] == [(255, 0, 0), (0, 0, 255)]
    worker = scr._grabber._proc
    scr.close()
    assert worker.wait(5) == 0


# --- the worker code itself, without a subprocess ------------------------------


def _load_worker():
    spec = importlib.util.spec_from_file_location("capture_service_test", SERVICE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Native:
    """Like the native object of ``windows-capture``: its reference is hidden from ``gc``."""

    def __init__(self, owner):
        self._owner = id(owner)
        ctypes.pythonapi.Py_IncRef(ctypes.py_object(owner))

    def __del__(self):
        ctypes.pythonapi.Py_DecRef(ctypes.cast(self._owner, ctypes.py_object))


class _Pixels(bytes):
    """An image that tells when it leaves the memory."""

    alive = 0

    def __new__(cls):
        cls.alive += 1
        return super().__new__(cls, IMAGE[2])

    def __del__(self):
        type(self).alive -= 1


class _LeakySession:
    """A session that never leaves the memory unless its native object is let go."""

    sessions: weakref.WeakSet[_LeakySession] = weakref.WeakSet()
    frames = 1
    refused = False

    def __init__(self, **_options):
        self.handlers = {}
        self.capture = _Native(self)
        self.sessions.add(self)

    def event(self, handler):
        self.handlers[handler.__name__] = handler

    def start_free_threaded(self):
        if self.refused:
            raise RuntimeError("refused")
        buffer = SimpleNamespace(tobytes=_Pixels)
        pixels = type("Buffer", (), {"shape": (1, 2, 4), "__getitem__": lambda *_: buffer})()
        for _ in range(self.frames):
            self.handlers["on_frame_arrived"](
                SimpleNamespace(frame_buffer=pixels), SimpleNamespace(stop=lambda: None)
            )
        return SimpleNamespace(wait=lambda: None, stop=lambda: None)


@pytest.fixture
def leaky_library(monkeypatch):
    monkeypatch.setitem(
        sys.modules, "windows_capture", SimpleNamespace(WindowsCapture=_LeakySession)
    )
    monkeypatch.setattr(_Pixels, "alive", 0)
    monkeypatch.setattr(_LeakySession, "sessions", weakref.WeakSet())
    return _LeakySession


@pytest.mark.parametrize("frames", [1, 3])
def test_images_and_sessions_do_not_stay_in_memory(leaky_library, monkeypatch, frames):
    monkeypatch.setattr(leaky_library, "frames", frames)
    grabber = _load_worker().Grabber()
    for _ in range(5):
        assert grabber.capture(1, 1.0) == IMAGE
        grabber.finish()
    gc.collect()
    assert (_Pixels.alive, len(leaky_library.sessions)) == (0, 0)


def test_a_returned_image_is_not_kept_by_a_session_that_still_runs(leaky_library):
    grabber = _load_worker().Grabber()
    image = grabber.capture(1, 1.0)
    del image
    (session,) = leaky_library.sessions
    session.start_free_threaded()  # a late frame, after the image has been returned
    assert _Pixels.alive == 0


def test_a_session_without_an_image_does_not_stay_in_memory(leaky_library, monkeypatch):
    module = _load_worker()
    grabber = module.Grabber()
    monkeypatch.setattr(leaky_library, "frames", 0)
    with pytest.raises(module.CaptureError, match="no frame"):
        grabber.capture(1, 0.01)
    grabber.finish()
    monkeypatch.setattr(leaky_library, "refused", True)
    with pytest.raises(RuntimeError, match="refused"):
        grabber.capture(1, 0.01)
    grabber.finish()
    gc.collect()
    assert len(leaky_library.sessions) == 0


def test_serve_answers_each_request_then_ends_the_session():
    module = _load_worker()
    calls: list[object] = []
    outcomes = [IMAGE, module.CaptureError("no frame"), RuntimeError("boom")]

    class _Grabber:
        def capture(self, hwnd, timeout):
            calls.append((hwnd, timeout))
            outcome = outcomes.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

        def finish(self):
            calls.append("finish")

    stdin = io.BytesIO(module.REQUEST.pack(7, 1.5) * 3 + b"cut")
    stdout = io.BytesIO()
    module.serve(stdin, stdout, _Grabber())

    assert calls == [(7, 1.5), "finish"] * 3
    stdout.seek(0)
    header = module.REPLY.size
    replies = [CaptureService._read_reply(stdout) for _ in range(4)]
    assert replies[0] == module.REPLY.pack(2, 1, 6) + IMAGE[2]
    assert replies[1][header:] == b"no frame"
    assert replies[2][header:] == b"window capture failed: RuntimeError: boom"
    assert replies[3] == b""
