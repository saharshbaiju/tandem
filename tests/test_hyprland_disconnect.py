"""Tests for stopping capture and removing the output on Hyprland
(backends/hyprland.py): the "pressing d after a long session is slow or
freezes Hyprland" bug.

The encoder is a real process here, a stand-in for wf-recorder: on SIGTERM
it writes out the frames it still holds (as wf-recorder flushes its encoder)
and then exits. Nothing in these tests talks to Hyprland."""

import support  # noqa: F401  (must come first: sys.path + scratch HOME)

import os
import signal
import subprocess
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

from backends import hyprland

# On SIGTERM: write `backlog` bytes, then exit 0. With ignore=1, SIGTERM is
# ignored entirely (an encoder stuck in a driver call).
FAKE_ENCODER = """
import os, signal, sys, time
backlog, ignore = int(sys.argv[1]), sys.argv[2] == "1"
def stop(*_):
    if ignore:
        return
    os.write(1, b"\\0" * backlog)
    os._exit(0)
signal.signal(signal.SIGTERM, stop)
while True:
    time.sleep(0.01)
"""


class FakeEncoderCase(unittest.TestCase):
    def setUp(self):
        # Named wf-recorder, so capture_pids() finds it like the real one.
        folder = tempfile.mkdtemp()
        self.addCleanup(os.rmdir, folder)
        self.binary = os.path.join(folder, "wf-recorder")
        os.symlink(sys.executable, self.binary)
        self.addCleanup(os.unlink, self.binary)

    def encoder(self, backlog=0, ignore=False, output="EXT-TEST"):
        proc = subprocess.Popen(
            [self.binary, "-c", FAKE_ENCODER, str(backlog),
             "1" if ignore else "0", "-o", output],
            stdout=subprocess.PIPE, stdin=subprocess.DEVNULL, bufsize=0)
        self.addCleanup(self._reap, proc)
        time.sleep(0.3)                     # signal handler installed
        return proc

    @staticmethod
    def _reap(proc):
        if proc.poll() is None:
            proc.kill()
        proc.wait()

    def backend_running(self, proc):
        backend = hyprland.HyprlandBackend.__new__(hyprland.HyprlandBackend)
        backend.proc, backend.stream, backend.session = proc, proc.stdout, None
        return backend


class StopCaptureTest(FakeEncoderCase):
    def test_an_encoder_flushing_into_an_unread_pipe_exits_cleanly(self):
        # 4 MB is far more than a pipe holds: without draining, the write
        # blocks and the encoder is SIGKILLed after the grace period.
        proc = self.encoder(backlog=4 << 20)
        started = time.monotonic()
        self.backend_running(proc).stop_capture()
        self.assertLess(time.monotonic() - started, 1.5)
        self.assertEqual(proc.returncode, 0)     # exited, not killed

    def test_an_encoder_ignoring_sigterm_is_killed_and_reaped(self):
        proc = self.encoder(ignore=True)
        with mock.patch.object(hyprland, "ENCODER_STOP_GRACE", 0.3):
            self.backend_running(proc).stop_capture()
        self.assertEqual(proc.returncode, -signal.SIGKILL)


class KillStaleCaptureTest(FakeEncoderCase):
    def test_a_leftover_capture_is_gone_before_it_returns(self):
        proc = self.encoder(ignore=True, output="EXT-STALE")
        with mock.patch.object(hyprland, "log"):
            gone = hyprland.kill_stale_capture("EXT-STALE", grace=0.3)
        self.assertTrue(gone)
        self.assertTrue(hyprland.process_gone(proc.pid))

    def test_a_zombie_counts_as_gone(self):
        proc = subprocess.Popen(["true"])
        while not os.path.exists(f"/proc/{proc.pid}") or \
                not hyprland.process_gone(proc.pid):
            time.sleep(0.01)                 # exited, not reaped: a zombie
        self.assertTrue(os.path.exists(f"/proc/{proc.pid}"))
        self.assertEqual(hyprland.wait_until_gone([proc.pid], 0), [])
        proc.wait()


class RemoveOutputTest(unittest.TestCase):
    def test_an_output_still_being_captured_is_not_removed(self):
        with mock.patch.object(hyprland.xdph, "close_leftover_session"), \
             mock.patch.object(hyprland, "kill_stale_capture",
                               return_value=False), \
             mock.patch.object(hyprland, "hyprctl") as hyprctl, \
             mock.patch.object(hyprland, "log"):
            self.assertFalse(hyprland.remove_output("EXT-1"))
        hyprctl.assert_not_called()


class StopDuringEncoderStartTest(unittest.TestCase):
    def test_a_stop_ends_the_encoder_search(self):
        backend = hyprland.HyprlandBackend.__new__(hyprland.HyprlandBackend)
        backend.a = types.SimpleNamespace(encoder="auto", codec="h264",
                                          device=None)
        backend.proc = backend.stream = backend.session = None
        backend._working = None
        backend.stop_requested = lambda: True
        with mock.patch.object(hyprland, "encoder_candidates",
                               return_value=[("libx264", None, {}, "x264")]), \
             mock.patch.object(backend, "_spawn") as spawn:
            with self.assertRaises(RuntimeError):
                backend.start_capture()
        spawn.assert_not_called()


if __name__ == "__main__":
    unittest.main()
