"""Tests for the frame-rate agreement between the phones and the computer
(frame_rate.py, tandemd's RATE handling and apply_stream_changes, the shared
settle-and-restart in device_fit.DeviceFit, Hyprland's set_refresh, and the
TUI's view of the rate in use)."""

import support  # noqa: F401  (must come first: sys.path + scratch HOME)

import json
import os
import threading
import types
import unittest
from unittest import mock

import core
import device_fit
import frame_rate
import tandemd
import tui
from backends import hyprland

Rates = frame_rate.PhoneRates


def rates(refresh=(), decoder=(), sustained=None):
    return Rates(tuple(refresh), tuple(decoder), sustained)


class ParseRatesTest(unittest.TestCase):
    def test_a_full_report(self):
        self.assertEqual(
            frame_rate.parse_rates(b'{"refresh":[60.0,120],"decoder":'
                                   b'[[2772,1280,120]],"sustained_fps":45}'),
            rates((60.0, 120.0), ((2772, 1280, 120),), 45))

    def test_everything_is_optional(self):
        self.assertEqual(frame_rate.parse_rates(b"{}"), rates())
        self.assertEqual(frame_rate.parse_rates(b'{"refresh":[90]}'),
                         rates((90.0,)))

    def test_not_a_report(self):
        for body in (b"", b"junk", b"[]", b"60", b'{"refresh":60}',
                     b'{"decoder":{"a":1}}', b"\xff\xfe"):
            self.assertIsNone(frame_rate.parse_rates(body), body)

    def test_nonsense_entries_are_skipped(self):
        parsed = frame_rate.parse_rates(json.dumps({
            "refresh": [60, True, -1, 0, 5000, "90", None, 90.5],
            "decoder": [[1920, 1080, 60], [1920, 1080], [0, 1080, 60],
                        [1920, 1080, True], [99999, 1080, 60],
                        [1920.5, 1080, 60], "x"],
            "sustained_fps": True}).encode())
        self.assertEqual(parsed, rates((60.0, 90.5), ((1920, 1080, 60),)))

    def test_bad_sustained_rates_are_dropped(self):
        for value in (0, -30, 2000, 45.5, "45", True):
            body = json.dumps({"sustained_fps": value}).encode()
            self.assertIsNone(frame_rate.parse_rates(body).sustained, value)

    def test_long_lists_are_cut(self):
        parsed = frame_rate.parse_rates(json.dumps({
            "refresh": list(range(1, 100)),
            "decoder": [[1920, 1080, 60]] * 100}).encode())
        self.assertEqual(len(parsed.refresh), frame_rate.MAX_REFRESH_RATES)
        self.assertEqual(len(parsed.decoder), frame_rate.MAX_DECODER_POINTS)


class DecoderMaxTest(unittest.TestCase):
    def test_a_bigger_point_covers_the_stream(self):
        self.assertEqual(frame_rate.decoder_max_fps(
            [(3840, 2160, 60)], 2772, 1280), 60)

    def test_only_smaller_points_say_nothing(self):
        self.assertIsNone(frame_rate.decoder_max_fps(
            [(1920, 1080, 240)], 2772, 1280))

    def test_the_fastest_covering_point_wins(self):
        self.assertEqual(frame_rate.decoder_max_fps(
            [(3840, 2160, 60), (2772, 1280, 120), (1280, 720, 480)],
            2772, 1280), 120)

    def test_either_way_round(self):
        self.assertEqual(frame_rate.decoder_max_fps(
            [(2772, 1280, 90)], 1280, 2772), 90)

    def test_sizes_count_in_whole_macroblocks(self):
        self.assertEqual(frame_rate.macroblocks(1920, 1080), 120 * 68)
        # 1080 and 1088 rows are the same 68 macroblock rows
        self.assertEqual(frame_rate.decoder_max_fps(
            [(1920, 1080, 120)], 1920, 1088), 120)


class PhoneLimitTest(unittest.TestCase):
    def limit(self, phone, cap=60, size=(2772, 1280)):
        return frame_rate.phone_limit(phone, cap, *size)

    def test_nothing_to_say_keeps_the_configured_rate(self):
        self.assertEqual(self.limit(rates()), (60, ""))

    def test_never_above_the_configured_rate(self):
        self.assertEqual(self.limit(rates((144.0,), ((3840, 2160, 240),))),
                         (60, ""))

    def test_the_fastest_refresh_rate(self):
        self.assertEqual(self.limit(rates((60.0, 90.0)), cap=120),
                         (90, "display"))
        self.assertEqual(self.limit(rates((59.94,))), (60, ""))
        self.assertEqual(self.limit(rates((50.0,))), (50, "display"))

    def test_no_lower_for_even_pacing(self):
        # 60 fps on a 90 Hz-only panel stays 60: 45 would add latency
        self.assertEqual(self.limit(rates((90.0,))), (60, ""))

    def test_the_decoders_claim(self):
        self.assertEqual(self.limit(rates((120.0,), ((3840, 2160, 60),)),
                                    cap=120), (60, "decoder"))

    def test_a_claim_is_never_applied_below_30(self):
        self.assertEqual(self.limit(rates((), ((3840, 2160, 24),))),
                         (30, "decoder"))

    def test_a_measured_rate(self):
        self.assertEqual(self.limit(rates((120.0,), (), 45)),
                         (45, "decoder lag"))

    def test_a_measured_rate_is_floored_at_15(self):
        self.assertEqual(self.limit(rates((), (), 5)), (15, "decoder lag"))

    def test_a_refresh_rate_is_floored_at_15(self):
        # a broken or hostile report must not take every viewer to 1 fps
        self.assertEqual(self.limit(rates((1.0,))), (15, "display"))
        self.assertEqual(self.limit(rates((12.5,))), (15, "display"))

    def test_the_lowest_limit_wins(self):
        self.assertEqual(self.limit(rates((50.0,), ((3840, 2160, 40),))),
                         (40, "decoder"))


class EffectiveFpsTest(unittest.TestCase):
    def test_the_slowest_phone_decides(self):
        fps, why, reason = frame_rate.effective_fps(
            120, [("10.0.0.5", rates((120.0,))),
                  ("10.0.0.6", rates((90.0,)))], 2772, 1280)
        self.assertEqual((fps, why), (90, "display"))
        self.assertEqual(reason, "10.0.0.6's display shows at most 90 Hz")

    def test_phones_without_a_report_limit_nothing(self):
        self.assertEqual(frame_rate.effective_fps(
            60, [("10.0.0.5", None)], 1920, 1080), (60, "", ""))

    def test_the_limiting_phone_leaving_raises_it_to_the_cap_only(self):
        phones = [("a", rates((144.0,))), ("b", rates((50.0,)))]
        self.assertEqual(frame_rate.effective_fps(60, phones, 1920, 1080)[0],
                         50)
        self.assertEqual(frame_rate.effective_fps(60, phones[:1], 1920,
                                                  1080)[0], 60)

    def test_reasons_in_words(self):
        self.assertEqual(frame_rate.describe("p", "decoder", 60, 2772, 1280),
                         "p's decoder handles 60 fps at 2772x1280")
        self.assertEqual(frame_rate.describe("p", "decoder lag", 45, 1, 1),
                         "p's decoder kept up with 45 fps")


class SharedRestartTest(unittest.TestCase):
    """DeviceFit turns SIZE and RATE reports into one restart."""

    def setUp(self):
        self.size = (1920, 1080)
        self.fps_differs = False
        self.restarts = threading.Semaphore(0)
        self.logged = []
        self.fit = device_fit.DeviceFit(lambda: self.size,
                                        self.restarts.release,
                                        self.logged.append, settle=0.05,
                                        rate_changed=lambda: self.fps_differs)
        self.addCleanup(self.fit.stop)

    def restarted(self, timeout=1.0):
        return self.restarts.acquire(timeout=timeout)

    def test_a_new_rate_restarts(self):
        self.fps_differs = True
        self.fit.on_rate()
        self.assertTrue(self.restarted())
        self.assertIsNone(self.fit.take_wanted())      # no resize with it

    def test_the_same_rate_changes_nothing(self):
        self.fit.on_rate()
        self.assertFalse(self.restarted(timeout=0.2))

    def test_size_and_rate_together_are_one_restart(self):
        self.fps_differs = True
        self.fit.on_size("phone", 2400, 1080, True)
        self.fit.on_rate()
        self.assertTrue(self.restarted())
        self.assertEqual(self.fit.take_wanted(), (2400, 1080))
        self.assertFalse(self.restarted(timeout=0.2))

    def test_a_burst_of_rate_reports_is_one_restart(self):
        self.fps_differs = True
        for _ in range(5):
            self.fit.on_rate()
        self.assertTrue(self.restarted())
        self.assertFalse(self.restarted(timeout=0.2))

    def test_without_a_rate_check_rate_reports_do_nothing(self):
        plain = device_fit.DeviceFit(lambda: self.size, self.restarts.release,
                                     self.logged.append, settle=0.01)
        self.addCleanup(plain.stop)
        plain.on_rate()
        self.assertFalse(self.restarted(timeout=0.2))


def daemon_args(**changes):
    args = types.SimpleNamespace(side="right", width=2772, height=1280,
                                 fps=60, fps_max=60, fps_why="", scale=1.0,
                                 quality="high", bitrate="12M", codec="h264",
                                 gop=30, banner_file=None, fit_device=True)
    for key, value in changes.items():
        setattr(args, key, value)
    return args


def phone(address, phone_rates=None):
    return types.SimpleNamespace(addr=(address, 4000), rates=phone_rates)


class RateFrameTest(unittest.TestCase):
    """Broadcaster keeps each phone's RATE report and says when it changed."""

    def setUp(self):
        patcher = mock.patch.object(tandemd, "log")
        self.log = patcher.start()
        self.addCleanup(patcher.stop)
        self.b = tandemd.Broadcaster(b"{}")
        self.changes = []
        self.b.on_phone_rates = lambda: self.changes.append(True)
        self.phone = phone("10.0.0.5")
        self.b._clients = [self.phone]

    def send(self, body):
        self.b._on_client_message(self.phone, frame_rate.FRAME_RATE, body)

    def test_a_report_is_kept_and_passed_on(self):
        self.send(b'{"refresh":[90]}')
        self.assertEqual(self.phone.rates, rates((90.0,)))
        self.assertEqual(self.changes, [True])
        self.assertEqual(self.b.phone_rates(),
                         [("10.0.0.5", rates((90.0,)))])

    def test_the_same_report_again_changes_nothing(self):
        self.send(b'{"refresh":[90]}')
        self.send(b'{"refresh":[90.0]}')
        self.assertEqual(self.changes, [True])

    def test_garbage_is_logged_and_ignored(self):
        self.send(b"junk")
        self.assertIsNone(self.phone.rates)
        self.assertEqual(self.changes, [])
        self.log.assert_called_once_with(
            "client 10.0.0.5 sent unreadable frame rates")

    def test_a_reporting_phone_leaving_others_rechecks(self):
        other = phone("10.0.0.6")
        self.phone.rates = rates((50.0,))
        self.b._clients.append(other)
        self.b._remove(self.phone)
        self.assertEqual(self.changes, [True])

    def test_the_last_phone_leaving_keeps_the_rate(self):
        self.phone.rates = rates((50.0,))
        self.b._remove(self.phone)
        self.assertEqual(self.changes, [])

    def test_a_phone_joining_rechecks(self):
        # An older app never sends RATE: without this, a rate lowered by a
        # phone that left would hold for it too.
        newcomer = mock.Mock(addr=("10.0.0.7", 4001), rates=None)
        with mock.patch.object(tandemd, "Client", return_value=newcomer):
            self.b.add(mock.Mock(), ("10.0.0.7", 4001))
        self.assertIn(newcomer, self.b._clients)
        self.assertEqual(self.changes, [True])


class ApplyStreamChangesTest(unittest.TestCase):
    """With the encoder stopped: the fitted size, then the agreed rate."""

    def setUp(self):
        patcher = mock.patch.object(tandemd, "log")
        self.log = patcher.start()
        self.addCleanup(patcher.stop)
        self.args = daemon_args()
        self.backend = mock.Mock()
        self.backend.name = "hyprland"
        self.b = tandemd.Broadcaster(b"{}")
        self.b.set_banner = mock.Mock()
        self.b._clients = [phone("10.0.0.5", rates((50.0,)))]

    def banner(self):
        return json.loads(self.b.set_banner.call_args[0][0])

    def test_a_lower_rate_reaches_backend_banner_and_log(self):
        tandemd.apply_stream_changes(self.backend, self.args, self.b)
        self.assertEqual((self.args.fps, self.args.fps_why), (50, "display"))
        self.backend.set_refresh.assert_called_once_with(50)
        self.log.assert_called_with("stream fps is now 50 (max 60; 10.0.0.5's "
                                    "display shows at most 50 Hz)")
        banner = self.banner()
        self.assertEqual((banner["fps"], banner["fps_max"],
                          banner["fps_reason"]), (50, 60, "display"))

    def test_back_up_to_the_maximum(self):
        self.args.fps, self.args.fps_why = 50, "display"
        self.b._clients = [phone("10.0.0.6", rates((120.0,)))]
        tandemd.apply_stream_changes(self.backend, self.args, self.b)
        self.assertEqual(self.args.fps, 60)
        self.log.assert_called_with("stream fps is now 60 (the maximum)")

    def test_nothing_changed_does_nothing(self):
        self.b._clients = [phone("10.0.0.6", rates((60.0,)))]
        tandemd.apply_stream_changes(self.backend, self.args, self.b)
        self.backend.set_refresh.assert_not_called()
        self.backend.resize.assert_not_called()
        self.b.set_banner.assert_not_called()

    def test_with_nobody_watching_the_rate_stays(self):
        self.args.fps = 50
        self.b._clients = []
        tandemd.apply_stream_changes(self.backend, self.args, self.b)
        self.assertEqual(self.args.fps, 50)
        self.backend.set_refresh.assert_not_called()

    def test_a_resize_carries_the_new_rate(self):
        """Hyprland's resize puts args.fps in the mode: one mode change."""
        seen = []
        self.backend.resize.side_effect = lambda w, h: seen.append(
            (w, h, self.args.fps))
        tandemd.apply_stream_changes(self.backend, self.args, self.b,
                                     (2400, 1080))
        self.assertEqual(seen, [(2400, 1080, 50)])
        self.backend.set_refresh.assert_not_called()

    def test_the_decoder_claim_is_for_the_new_size(self):
        self.b._clients = [phone("p", rates((), ((2400, 1080, 40),)))]
        tandemd.apply_stream_changes(self.backend, self.args, self.b,
                                     (2400, 1080))
        self.assertEqual(self.args.fps, 40)

    def test_a_refused_refresh_rate_keeps_the_old_one(self):
        self.backend.set_refresh.side_effect = RuntimeError("refused")
        tandemd.apply_stream_changes(self.backend, self.args, self.b)
        self.assertEqual((self.args.fps, self.args.fps_why), (60, ""))
        self.b.set_banner.assert_not_called()

    def test_backends_without_set_refresh_read_args_at_start(self):
        backend = mock.Mock(spec=["name", "resize"])
        backend.name = "kde"
        tandemd.apply_stream_changes(backend, self.args, self.b)
        self.assertEqual(self.args.fps, 50)


class BannerTest(unittest.TestCase):
    def test_the_rate_in_use_and_the_maximum(self):
        args = daemon_args(fps=45, fps_why="decoder lag")
        banner = json.loads(tandemd.build_banner_payload(args))
        self.assertEqual((banner["fps"], banner["fps_max"],
                          banner["fps_reason"]), (45, 60, "decoder lag"))

    def test_the_banner_file_rate_gives_way_to_the_agreed_one(self):
        """Or older apps would pick their display mode for the wrong rate."""
        path = os.path.join(support.SCRATCH_HOME, "banner-fps-test.json")
        self.addCleanup(os.remove, path)
        with open(path, "w") as f:
            json.dump({"side": "left", "fps": 60}, f)
        args = daemon_args(banner_file=path, fps=50, fps_why="display")
        banner = json.loads(tandemd.load_banner_payload(args, "kde"))
        self.assertEqual((banner["side"], banner["fps"], banner["fps_max"],
                          banner["fps_reason"]), ("left", 50, 60, "display"))

    def test_without_an_agreement_the_maximum_is_the_rate(self):
        args = types.SimpleNamespace(**{k: v for k, v in vars(
            daemon_args()).items() if k not in ("fps_max", "fps_why")})
        banner = json.loads(tandemd.build_banner_payload(args))
        self.assertEqual((banner["fps"], banner["fps_max"],
                          banner["fps_reason"]), (60, 60, ""))


class CaptureRateCapTest(unittest.TestCase):
    """GNOME's and KDE's virtual monitors send at most 60 frames a second:
    a higher Max FPS is capped there, or the encoder budgets for frames that
    never come and the phone is told a rate the stream doesn't have."""

    def setUp(self):
        patcher = mock.patch.object(tandemd, "log")
        self.log = patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_setting_above_the_capture_rate_is_capped(self):
        from backends import kde
        args = daemon_args(fps=120, fps_max=120)
        tandemd.cap_to_capture_rate(args, kde.KdeBackend(args))
        self.assertEqual((args.fps, tandemd.fps_max(args)), (60, 60))
        self.log.assert_called_once_with(
            "stream fps is now 60 (max 120; the kde virtual monitor sends at "
            "most 60 frames a second)")
        banner = json.loads(tandemd.build_banner_payload(args))
        self.assertEqual((banner["fps"], banner["fps_max"]), (60, 60))

    def test_the_tui_keeps_showing_why_after_a_phone_lowered_it(self):
        args = daemon_args(fps=120, fps_max=120)
        tandemd.cap_to_capture_rate(
            args, types.SimpleNamespace(name="gnome", max_fps=60))
        args.fps = 45
        self.assertEqual(tandemd.fps_line(args, "x"),
                         "stream fps is now 45 (max 120; x)")
        args.fps = 60
        self.assertEqual(tandemd.fps_line(args, ""),
                         "stream fps is now 60 (max 120; the gnome virtual "
                         "monitor sends at most 60 frames a second)")

    def test_at_or_below_the_capture_rate_nothing_changes(self):
        args = daemon_args(fps=60, fps_max=60)
        tandemd.cap_to_capture_rate(
            args, types.SimpleNamespace(name="gnome", max_fps=60))
        self.assertEqual(args.fps, 60)
        self.log.assert_not_called()

    def test_hyprland_sets_its_own_refresh_rate_and_is_not_capped(self):
        args = daemon_args(fps=120, fps_max=120, output="EXT-1")
        with mock.patch.object(hyprland, "EventWatcher"):
            tandemd.cap_to_capture_rate(args, hyprland.HyprlandBackend(args))
        self.assertEqual(args.fps, 120)


class HyprlandRefreshTest(unittest.TestCase):
    def setUp(self):
        args = daemon_args(output="EXT-1", width=2400, height=1080, fps=45)
        with mock.patch.object(hyprland, "EventWatcher"):
            self.backend = hyprland.HyprlandBackend(args)
        sleep = mock.patch.object(hyprland.time, "sleep")
        sleep.start()
        self.addCleanup(sleep.stop)

    def test_the_output_mode_gets_the_new_refresh_rate(self):
        """Hyprland renders the headless output at its mode's refresh rate,
        which is the rate capture gets frames at."""
        with mock.patch.object(hyprland, "place_output",
                               return_value=True) as place:
            self.backend.set_refresh(45)
        place.assert_called_once_with("EXT-1", 2400, 1080, 45, 1.0, "right")

    def test_a_refused_mode_raises(self):
        with mock.patch.object(hyprland, "place_output", return_value=False), \
             self.assertRaises(RuntimeError):
            self.backend.set_refresh(45)


class TuiRateTest(unittest.TestCase):
    def read(self, *lines):
        stream = tui.Stream(core.Config(backend="kde"))
        stream.proc = types.SimpleNamespace(stderr=iter(lines))
        stream._reader()
        return stream

    def test_the_live_view_learns_the_rate_in_use(self):
        stream = self.read("[tandemd] stream fps is now 45 (max 60; 10.0.0.5's "
                           "decoder kept up with 45 fps)\n")
        self.assertEqual(stream.stream_fps,
                         (45, "10.0.0.5's decoder kept up with 45 fps"))
        self.assertEqual(tui.fps_text(core.Config(fps=60), stream.stream_fps),
                         "45 (max 60: 10.0.0.5's decoder kept up with 45 fps)")

    def test_back_at_the_maximum(self):
        stream = self.read("[tandemd] stream fps is now 45 (max 60; x)\n",
                           "[tandemd] stream fps is now 60 (the maximum)\n")
        self.assertIsNone(stream.stream_fps)
        self.assertEqual(tui.fps_text(core.Config(fps=60), None), "60")

    def test_a_new_setting_above_the_old_rate_shows_plainly(self):
        self.assertEqual(tui.fps_text(core.Config(fps=30), (45, "x")), "30")


if __name__ == "__main__":
    unittest.main()
