"""gnome._DBusWorker: the thread every GNOME touch, pointer and key event,
and the monitor-layout watcher, run their D-Bus calls on.

PyGObject before 3.56 (Fedora 43, for one) calls a GLib source's callback
with the unset user data, None; 3.56 and later call it with nothing. The
worker's callback raised TypeError on the older ones, so no queued call ever
ran: GNOME input did nothing there.
"""

import support  # noqa: F401  (must come first: sys.path + scratch HOME)

import threading
import unittest
from unittest import mock

from backends import gnome


@unittest.skipIf(gnome.GLib is None, "needs python-gobject")
class DBusWorkerTest(unittest.TestCase):
    def setUp(self):
        self.worker = gnome._DBusWorker("test-worker")
        self.addCleanup(self.worker.stop)

    def test_queued_calls_run_in_order_on_the_worker_thread(self):
        ran = []
        for n in range(3):
            self.worker.run(lambda n=n: ran.append(
                (n, threading.current_thread().name)))
        self.assertTrue(self.worker.drain(2.0))
        self.assertEqual(ran, [(0, "test-worker"), (1, "test-worker"),
                               (2, "test-worker")])

    def test_calls_run_when_pygobject_passes_the_user_data(self):
        real_idle_source_new = gnome.GLib.idle_source_new

        class OldPyGObjectSource:
            """Calls back with None, as PyGObject 3.54 does."""

            def __init__(self):
                self._source = real_idle_source_new()

            def set_callback(self, callback):
                self._source.set_callback(lambda *_: callback(None))

            def attach(self, context):
                self._source.attach(context)

        ran = threading.Event()
        with mock.patch.object(gnome.GLib, "idle_source_new",
                               OldPyGObjectSource):
            self.worker.run(ran.set)
            self.assertTrue(ran.wait(2.0))


if __name__ == "__main__":
    unittest.main()
