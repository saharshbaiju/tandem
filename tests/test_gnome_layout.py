"""Issue #13: the GNOME backend keeps the user's own monitor layout.

When Tandem's virtual monitor appears, Mutter swaps the whole layout for its
default "linear" one (preferred modes, default scales, no rotation, side by
side). These tests feed place_monitor() that state, in the shapes Mutter's
DisplayConfig.GetCurrentState really returns, and check what it sends back
through ApplyMonitorsConfig. No Mutter is needed: the D-Bus calls are mocked.
"""

import support  # noqa: F401  (must come first: sys.path + scratch HOME)

import types
import unittest
from unittest import mock

from backends import gnome

LOGICAL, PHYSICAL = 1, 2
ROTATED_90 = 1

# Mode ids as Mutter writes them: WIDTHxHEIGHT@RATE.
DELL_144 = "2560x1440@143.912"
DELL_60 = "2560x1440@59.951"
LAPTOP = "1920x1200@60.000"
VIRTUAL = "1280x720@60.000"


def mode(mode_id, current=False, preferred=False,
         scales=(1.0, 1.25, 1.5, 2.0)):
    width, height = (int(n) for n in mode_id.split("@")[0].split("x"))
    rate = float(mode_id.split("@")[1])
    props = {}
    if current:
        props["is-current"] = True
    if preferred:
        props["is-preferred"] = True
    return (mode_id, width, height, rate, 1.0, list(scales), props)


def monitor(connector, current_mode, other_modes=(), props=None):
    modes = [mode(current_mode, current=True)]
    modes += [mode(m) for m in other_modes]
    return ((connector, "Vendor", "Product", "serial"), modes, props or {})


def logical(x, y, scale, connector, primary=False, transform=0):
    return (x, y, scale, transform, primary,
            [(connector, "Vendor", "Product", "serial")], {})


def state(monitors, logicals, layout_mode=LOGICAL, serial=7):
    props = {"layout-mode": layout_mode, "supports-changing-layout-mode": True}
    return (serial, monitors, logicals, props)


# The user's layout: the laptop (eDP-1) rotated on the left, the Dell
# (DP-1) at 144 Hz and scale 1.25 on its right and primary.
USER_STATE = state(
    [monitor("eDP-1", LAPTOP), monitor("DP-1", DELL_144, [DELL_60])],
    [logical(0, 0, 1.0, "eDP-1", transform=ROTATED_90),
     logical(1200, 0, 1.25, "DP-1", primary=True)])

# What Mutter has made of it once the virtual monitor (Meta-0) is there:
# the Dell at its preferred 60 Hz mode and scale 1.0, nothing rotated, all
# side by side from the primary.
LINEAR_STATE = state(
    [monitor("eDP-1", LAPTOP), monitor("DP-1", DELL_60, [DELL_144]),
     monitor("Meta-0", VIRTUAL)],
    [logical(0, 0, 1.0, "DP-1", primary=True),
     logical(2560, 0, 1.0, "eDP-1"),
     logical(4480, 0, 1.0, "Meta-0")])


@unittest.skipIf(gnome.GLib is None, "needs python-gobject")
class PlaceMonitorTest(unittest.TestCase):
    def place(self, current_state, side="right", scale=1.0, saved=None):
        """place_monitor('Meta-0') on `current_state`; returns
        {connector: (x, y, scale, transform, primary, mode)} of the config
        sent, or None when nothing was sent."""
        sent = []

        def fake_call(_bus, _name, _path, _iface, method, args=None, **_kw):
            if method == "GetCurrentState":
                return current_state
            self.assertEqual(method, "ApplyMonitorsConfig")
            sent.append(args.unpack())
            return ()

        with mock.patch.object(gnome, "_call", side_effect=fake_call):
            changed = gnome.place_monitor(object(), "Meta-0", side, scale,
                                          saved)
        self.assertEqual(changed, bool(sent))
        if not sent:
            return None
        (_serial, method, config, global_props), = sent
        self.assertEqual(method, gnome.APPLY_TEMPORARY)
        self.sent_layout_mode = global_props.get("layout-mode")
        self.assert_mutter_accepts(config, global_props.get("layout-mode",
                                                            LOGICAL))
        return {conn: (x, y, sc, transform, primary, mode_id)
                for x, y, sc, transform, primary, monitors in config
                for conn, mode_id, _props in monitors}

    def assert_mutter_accepts(self, config, layout_mode):
        """What Mutter checks before applying: one primary, starts at 0,0,
        no overlaps, and every monitor shares an edge with another."""
        rects = []
        for x, y, sc, transform, _primary, monitors in config:
            w, h = (int(n) for n in monitors[0][1].split("@")[0].split("x"))
            if transform % 2:
                w, h = h, w
            if layout_mode == LOGICAL:
                w, h = round(w / sc), round(h / sc)
            rects.append((x, y, x + w, y + h))
        self.assertEqual(sum(1 for c in config if c[4]), 1, "one primary")
        self.assertEqual(min(r[0] for r in rects), 0)
        self.assertEqual(min(r[1] for r in rects), 0)
        for i, a in enumerate(rects):
            for b in rects[i + 1:]:
                overlap = (a[0] < b[2] and b[0] < a[2]
                           and a[1] < b[3] and b[1] < a[3])
                self.assertFalse(overlap, f"{a} overlaps {b}")
            if len(rects) > 1:
                self.assertTrue(any(
                    ((a[2] == b[0] or b[2] == a[0])
                     and a[1] < b[3] and b[1] < a[3])
                    or ((a[3] == b[1] or b[3] == a[1])
                        and a[0] < b[2] and b[0] < a[2])
                    for b in rects if b is not a), f"{a} touches nothing")

    def test_the_users_layout_comes_back_around_the_virtual_monitor(self):
        saved = gnome.SavedLayout.from_state(USER_STATE)
        sent = self.place(LINEAR_STATE, saved=saved)
        # Shifted so the layout starts at 0,0; relative positions are kept.
        self.assertEqual(sent["eDP-1"], (0, 0, 1.0, ROTATED_90, False, LAPTOP))
        self.assertEqual(sent["DP-1"], (1200, 0, 1.25, 0, True, DELL_144))
        # 2560 / 1.25 = 2048 logical pixels wide: Meta-0 right after it.
        self.assertEqual(sent["Meta-0"], (3248, 0, 1.0, 0, False, VIRTUAL))
        self.assertEqual(self.sent_layout_mode, LOGICAL)

    def test_without_a_saved_layout_the_others_are_resent_as_they_are(self):
        sent = self.place(LINEAR_STATE, side="left")
        self.assertEqual(sent["Meta-0"], (0, 0, 1.0, 0, False, VIRTUAL))
        self.assertEqual(sent["DP-1"], (1280, 0, 1.0, 0, True, DELL_60))
        self.assertEqual(sent["eDP-1"], (3840, 0, 1.0, 0, False, LAPTOP))

    def test_nothing_is_sent_when_everything_is_already_in_place(self):
        saved = gnome.SavedLayout.from_state(USER_STATE)
        placed = state(
            [monitor("eDP-1", LAPTOP), monitor("DP-1", DELL_144, [DELL_60]),
             monitor("Meta-0", VIRTUAL)],
            [logical(0, 0, 1.0, "eDP-1", transform=ROTATED_90),
             logical(1200, 0, 1.25, "DP-1", primary=True),
             logical(3248, 0, 1.0, "Meta-0")])
        self.assertIsNone(self.place(placed, saved=saved))

    # When the saved layout no longer fits, Mutter's own layout is kept and
    # only Meta-0 is moved (to the left, so there is something to send).

    def assert_mutters_layout_kept(self, sent, mutter_state):
        for x, y, sc, transform, primary, specs, _props in mutter_state[2]:
            conn = specs[0][0]
            if conn != "Meta-0":
                self.assertEqual(sent[conn][2:4], (sc, transform), conn)
        self.assertEqual(sent["Meta-0"][:2], (0, 0))

    def test_a_monitor_unplugged_since_keeps_mutters_layout(self):
        saved = gnome.SavedLayout.from_state(USER_STATE)
        without_laptop = state(
            [monitor("DP-1", DELL_60, [DELL_144]), monitor("Meta-0", VIRTUAL)],
            [logical(0, 0, 1.0, "DP-1", primary=True),
             logical(2560, 0, 1.0, "Meta-0")])
        sent = self.place(without_laptop, side="left", saved=saved)
        self.assert_mutters_layout_kept(sent, without_laptop)
        self.assertEqual(sent["DP-1"][5], DELL_60)

    def test_a_monitor_plugged_in_since_keeps_mutters_layout(self):
        saved = gnome.SavedLayout.from_state(USER_STATE)
        with_tv = state(
            [monitor("eDP-1", LAPTOP), monitor("DP-1", DELL_60, [DELL_144]),
             monitor("HDMI-1", LAPTOP), monitor("Meta-0", VIRTUAL)],
            [logical(0, 0, 1.0, "HDMI-1", primary=True),
             logical(1920, 0, 1.0, "DP-1"),
             logical(4480, 0, 1.0, "eDP-1"),
             logical(6400, 0, 1.0, "Meta-0")])
        sent = self.place(with_tv, side="left", saved=saved)
        self.assert_mutters_layout_kept(sent, with_tv)
        self.assertEqual([c for c, s in sent.items() if s[4]], ["HDMI-1"])

    def test_a_saved_mode_no_longer_offered_keeps_mutters_layout(self):
        saved = gnome.SavedLayout.from_state(USER_STATE)
        only_60 = state(
            [monitor("eDP-1", LAPTOP), monitor("DP-1", DELL_60),
             monitor("Meta-0", VIRTUAL)],
            LINEAR_STATE[2])
        sent = self.place(only_60, side="left", saved=saved)
        self.assert_mutters_layout_kept(sent, only_60)

    def test_a_saved_layout_with_a_gap_is_not_sent(self):
        # Saved while Meta-0 sat between the two: a 1952 px gap, which the
        # 1280 px phone monitor can't fill. Mutter would reject that.
        gap = state(USER_STATE[1],
                    [logical(0, 0, 1.25, "DP-1", primary=True),
                     logical(4000, 0, 1.0, "eDP-1", transform=ROTATED_90)])
        saved = gnome.SavedLayout.from_state(gap)
        sent = self.place(LINEAR_STATE, side="left", saved=saved)
        self.assert_mutters_layout_kept(sent, LINEAR_STATE)

    def test_the_saved_layout_mode_is_the_one_sent(self):
        user = state(USER_STATE[1], USER_STATE[2], layout_mode=PHYSICAL)
        saved = gnome.SavedLayout.from_state(user)
        self.place(LINEAR_STATE, saved=saved)
        self.assertEqual(self.sent_layout_mode, PHYSICAL)

    def test_a_layout_mode_mutter_cant_switch_to_keeps_mutters_layout(self):
        user = state(USER_STATE[1], USER_STATE[2], layout_mode=PHYSICAL)
        saved = gnome.SavedLayout.from_state(user)
        fixed_mode = LINEAR_STATE[:3] + ({"layout-mode": LOGICAL},)
        sent = self.place(fixed_mode, side="left", saved=saved)
        self.assert_mutters_layout_kept(sent, fixed_mode)


class SavedLayoutTest(unittest.TestCase):
    def test_from_state_reads_modes_positions_and_leaves_out_ours(self):
        saved = gnome.SavedLayout.from_state(LINEAR_STATE,
                                             leave_out={"Meta-0"})
        self.assertEqual(saved.logical_monitors,
                         ((0, 0, 1.0, 0, True, ("DP-1",)),
                          (2560, 0, 1.0, 0, False, ("eDP-1",))))
        self.assertEqual(saved.modes, {"eDP-1": LAPTOP, "DP-1": DELL_60})
        self.assertEqual(saved.layout_mode, LOGICAL)


@unittest.skipIf(gnome.GLib is None, "needs python-gobject")
class RestoreLayoutTest(unittest.TestCase):
    """restore_layout(): the user's layout back once our monitor is gone."""

    def restore(self, current_state, saved):
        sent = []

        def fake_call(_bus, _name, _path, _iface, method, args=None, **_kw):
            if method == "GetCurrentState":
                return current_state
            sent.append(args.unpack())
            return ()

        with mock.patch.object(gnome, "_call", side_effect=fake_call):
            changed = gnome.restore_layout(object(), saved)
        self.assertEqual(changed, bool(sent))
        return sent

    def test_the_saved_layout_is_sent_when_mutter_chose_another(self):
        # Mutter brought back monitors.xml's layout: the Dell on the left.
        from_monitors_xml = state(
            USER_STATE[1],
            [logical(0, 0, 1.25, "DP-1", primary=True),
             logical(2048, 0, 1.0, "eDP-1", transform=ROTATED_90)])
        saved = gnome.SavedLayout.from_state(USER_STATE)
        (_serial, _method, config, _props), = self.restore(from_monitors_xml,
                                                           saved)
        self.assertEqual(
            sorted((x, y, sc, tr, pr, [m[:2] for m in mons])
                   for x, y, sc, tr, pr, mons in config),
            [(0, 0, 1.0, ROTATED_90, False, [("eDP-1", LAPTOP)]),
             (1200, 0, 1.25, 0, True, [("DP-1", DELL_144)])])

    def test_nothing_is_sent_when_the_layout_is_already_the_saved_one(self):
        saved = gnome.SavedLayout.from_state(USER_STATE)
        self.assertEqual(self.restore(USER_STATE, saved), [])

    def test_nothing_is_sent_when_other_monitors_are_connected(self):
        saved = gnome.SavedLayout.from_state(USER_STATE)
        laptop_only = state([monitor("eDP-1", LAPTOP)],
                            [logical(0, 0, 1.0, "eDP-1", primary=True)])
        self.assertEqual(self.restore(laptop_only, saved), [])


class DisplayChangeTest(unittest.TestCase):
    """GnomeBackend._on_monitors_changed: what becomes the saved layout, and
    when the encoder is restarted."""

    def setUp(self):
        self.backend = gnome.GnomeBackend(types.SimpleNamespace())
        self.backend.connector = "Meta-0"
        self.original = gnome.SavedLayout.from_state(USER_STATE)
        self.backend._saved_layout = self.original
        self.backend.request_capture_restart = self.restart = mock.Mock()

    def changed_to(self, new_state):
        with mock.patch.object(gnome, "display_state",
                               return_value=new_state), \
                mock.patch.object(gnome, "log"):
            self.backend._on_monitors_changed()

    def test_a_change_with_the_same_monitors_is_the_users_and_is_saved(self):
        self.backend._placed_connectors = {"eDP-1", "DP-1", "Meta-0"}
        self.changed_to(LINEAR_STATE)
        self.assertEqual(self.backend._saved_layout,
                         gnome.SavedLayout.from_state(LINEAR_STATE,
                                                      leave_out={"Meta-0"}))
        self.restart.assert_called_once_with()

    def test_a_monitor_coming_or_going_restarts_but_is_not_saved(self):
        self.backend._placed_connectors = {"eDP-1", "DP-1"}
        self.changed_to(LINEAR_STATE)
        self.assertIs(self.backend._saved_layout, self.original)
        self.restart.assert_called_once_with()

    def test_changes_while_our_monitor_is_being_placed_are_ignored(self):
        self.backend._placed_connectors = None
        self.changed_to(LINEAR_STATE)
        self.assertIs(self.backend._saved_layout, self.original)
        self.restart.assert_not_called()

    def test_the_echo_of_our_own_placement_is_ignored(self):
        self.backend._placed_connectors = {"eDP-1", "DP-1", "Meta-0"}
        self.backend._last_layout = gnome.SavedLayout.from_state(LINEAR_STATE)
        self.changed_to(LINEAR_STATE)
        self.assertIs(self.backend._saved_layout, self.original)
        self.restart.assert_not_called()


class RestartAfterOwnChangeTest(unittest.TestCase):
    """Our own ApplyMonitorsConfig restarts the encoder, never in a loop."""

    def setUp(self):
        self.backend = gnome.GnomeBackend(types.SimpleNamespace())
        self.backend.connector = "Meta-0"
        self.backend.request_capture_restart = self.restart = mock.Mock()
        patcher = mock.patch.object(gnome, "log")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_only_once_until_a_placement_finds_nothing_to_change(self):
        self.backend._restart_after_own_change()
        self.backend._restart_after_own_change()   # the monitor was re-made
        self.assertEqual(self.restart.call_count, 1)

    def test_a_side_or_scale_change_from_the_user_restarts_again(self):
        self.backend._restart_after_own_change()
        with mock.patch.object(self.backend, "_place",
                               return_value=(True, None)):
            self.assertTrue(self.backend.apply_live("left", 1.0))
        self.assertEqual(self.restart.call_count, 2)

    def test_a_live_change_that_sends_nothing_does_not_restart(self):
        with mock.patch.object(self.backend, "_place",
                               return_value=(False, None)):
            self.assertTrue(self.backend.apply_live("right", 1.0))
        self.restart.assert_not_called()

    def test_no_restart_function_no_restart(self):
        self.backend.request_capture_restart = None
        self.backend._restart_after_own_change()     # must not raise


class PlacementAcrossRestartsTest(unittest.TestCase):
    """_place_when_ready, pipeline after pipeline, with a Mutter that makes a
    new monitor for every new pipeline (the old one lingers for a second).
    Every new monitor needs placing, so every pipeline sends a change; the
    encoder must still be restarted only once, not in a loop."""

    def test_one_restart_when_mutter_remakes_the_monitor_each_time(self):
        clock = [0.0]
        fake_time = types.SimpleNamespace(
            monotonic=lambda: clock[0],
            sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds))
        backend = gnome.GnomeBackend(types.SimpleNamespace(side="right",
                                                           scale=1.0))
        backend._before = {"DP-1"}
        pipelines = []                  # (proc, monitor, started at)

        def start_pipeline():
            proc = mock.Mock()
            proc.poll.return_value = None
            backend.proc = proc
            pipelines.append((proc, f"Meta-{len(pipelines)}", clock[0]))
            return proc

        def listed(_bus):
            _proc, monitor, started = pipelines[-1]
            if len(pipelines) > 1 and clock[0] - started < 1.0:
                return {"DP-1", pipelines[-2][1]}    # the old one lingers
            return {"DP-1", monitor}

        placed = set()

        def place(_side, _scale, _bus):
            first_time = backend.connector not in placed
            placed.add(backend.connector)
            return first_time, None

        def state(_bus):
            monitors = [((c, "", "", ""), [], {}) for c in listed(None)]
            return (1, monitors, [], {})

        backend.request_capture_restart = mock.Mock(side_effect=start_pipeline)
        with mock.patch.object(gnome, "time", fake_time), \
                mock.patch.object(gnome, "Gio"), \
                mock.patch.object(gnome, "log"), \
                mock.patch.object(gnome, "connectors", side_effect=listed), \
                mock.patch.object(gnome, "display_state", side_effect=state), \
                mock.patch.object(backend, "_place", side_effect=place):
            start_pipeline()
            for _ in range(5):          # each restart's placement thread
                if len(pipelines) > 5:
                    break
                backend._place_when_ready(pipelines[-1][0])
                if backend._placed_connectors is not None:
                    break               # settled: no further restart
        self.assertEqual(backend.request_capture_restart.call_count, 1)
        self.assertEqual(len(pipelines), 2)
        self.assertEqual(backend._placed_connectors, {"DP-1", "Meta-1"})


@unittest.skipIf(gnome.GLib is None, "needs python-gobject")
class TeardownTest(unittest.TestCase):
    def test_the_layout_is_restored_once_our_monitor_is_gone(self):
        backend = gnome.GnomeBackend(types.SimpleNamespace())
        backend.bus, backend.connector = object(), "Meta-0"
        backend._saved_layout = gnome.SavedLayout.from_state(USER_STATE)
        gone_after_two_looks = iter([{"Meta-0", "DP-1"}, {"DP-1"}])
        with mock.patch.object(backend, "_stop_session"), \
                mock.patch.object(gnome, "connectors",
                                  side_effect=lambda _bus:
                                  next(gone_after_two_looks)), \
                mock.patch.object(gnome, "restore_layout",
                                  return_value=True) as restore, \
                mock.patch.object(gnome, "log") as log, \
                mock.patch.object(gnome.time, "sleep"):
            backend.teardown()
        restore.assert_called_once_with(backend.bus, backend._saved_layout)
        log.assert_called_once_with("put your monitor layout back")


if __name__ == "__main__":
    unittest.main()
