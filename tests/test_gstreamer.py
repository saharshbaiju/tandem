"""Tests for backends/gstreamer.py: pipeline descriptions, encoder choice,
and running gst-launch through spawn_pipeline / stop_pipeline."""

import support  # noqa: F401  (must come first: sys.path + scratch HOME)

import io
import os
import subprocess
import time
import types
import unittest
from unittest import mock

from backends import gnome, gstreamer, xdph

# Every name gnome.py exported before the helpers moved out; xdph.py,
# hyprland.py, core.py and testsrc.py use them as gnome.<name>.
MOVED_NAMES = ("ENCODERS", "_inspect_cache", "gst_inspect", "has_prop",
               "pick_encoder", "bitrate_kbps", "VBV_FRAMES", "vbv_ms",
               "vbv_kbits", "_with_props", "videoconvert", "encoder_chain",
               "LEAKY_QUEUE", "pipewiresrc", "gst_launch", "build_pipeline")


def inspect_output(*props):
    """Fake `gst-inspect-1.0` text listing these properties."""
    lines = ["Factory Details:", "  Rank                     primary"]
    lines += [f"  {prop:<24}: a property" for prop in props]
    return "\n".join(lines) + "\n"


class FakeInspect:
    """Context manager: gst_inspect answers from `elements` (name -> props),
    every other element is missing."""

    def __init__(self, elements):
        self.elements = elements

    def __enter__(self):
        self.saved = dict(gstreamer._inspect_cache)
        gstreamer._inspect_cache.clear()
        self.patch = mock.patch.object(
            gstreamer.subprocess, "run",
            side_effect=lambda argv, **_kw: subprocess.CompletedProcess(
                argv, 0 if argv[1] in self.elements else 1,
                inspect_output(*self.elements.get(argv[1], ())), ""))
        self.patch.start()
        return self

    def __exit__(self, *exc):
        self.patch.stop()
        gstreamer._inspect_cache.clear()
        gstreamer._inspect_cache.update(self.saved)


class ReExportTest(unittest.TestCase):
    def test_gnome_reexports_the_same_objects(self):
        for name in MOVED_NAMES + ("spawn_pipeline", "stop_pipeline"):
            with self.subTest(name=name):
                self.assertIs(getattr(gnome, name), getattr(gstreamer, name))

    def test_gnome_and_gstreamer_share_one_inspect_cache(self):
        self.assertIs(gnome._inspect_cache, gstreamer._inspect_cache)


class ValuesTest(unittest.TestCase):
    def test_bitrate_kbps(self):
        cases = {"12M": 12000, "800K": 800, "12000000": 12000, " 4m ": 4000,
                 "1.5M": 1500, "999": 1, 20000000: 20000}
        for given, expected in cases.items():
            with self.subTest(given=given):
                self.assertEqual(gstreamer.bitrate_kbps(given), expected)

    def test_vbv_is_two_frames(self):
        self.assertEqual(gstreamer.vbv_ms(60), 33)
        self.assertEqual(gstreamer.vbv_ms(30), 67)
        self.assertEqual(gstreamer.vbv_ms(0), 2000)       # fps 0 -> 1
        self.assertEqual(gstreamer.vbv_kbits(12000, 60), 400)
        self.assertEqual(gstreamer.vbv_kbits(0, 60), 1)    # never 0

    def test_keyframe_vbv_has_room_for_a_sharp_keyframe(self):
        self.assertEqual(gstreamer.keyframe_vbv_kbits(12000, 60), 3000)  # 250 ms
        self.assertEqual(gstreamer.keyframe_vbv_kbits(12000, 5), 4800)   # 2 frames
        self.assertEqual(gstreamer.keyframe_vbv_ms(60), 250)
        self.assertEqual(gstreamer.keyframe_vbv_ms(5), 400)
        self.assertEqual(gstreamer.X264_MIN_VBV_MS,
                         gstreamer.KEYFRAME_MIN_VBV_MS)

    def test_va_cpb_never_below_half_a_second(self):
        # vah264enc replaces a CPB under bitrate/2 with its own 2 s
        self.assertEqual(gstreamer.va_cpb_kbits(20000, 60), 10000)
        self.assertEqual(gstreamer.va_cpb_kbits(12001, 60), 6001)  # rounded up
        self.assertEqual(gstreamer.va_cpb_kbits(1000, 1), 2000)    # 2 frames
        self.assertEqual(gstreamer.va_cpb_kbits(0, 60), 1)         # never 0

    def test_keyframe_interval_is_at_least_a_second(self):
        def gop(g, fps):
            return gstreamer.keyframe_interval(
                types.SimpleNamespace(gop=g, fps=fps))
        self.assertEqual(gop(30, 60), 60)
        self.assertEqual(gop(90, 60), 90)
        self.assertEqual(gop(30, 30), 30)

    def test_gst_launch_has_no_eos_flag(self):
        self.assertEqual(gstreamer.gst_launch("a ! b  c=1"),
                         ["gst-launch-1.0", "-q", "a", "!", "b", "c=1"])


class ProbingTest(unittest.TestCase):
    def test_has_prop_accepts_a_name_running_into_the_colon(self):
        text = ("  bitrate             : x\n"
                "  repeat-sequence-header: y\n")
        with mock.patch.object(gstreamer, "gst_inspect", return_value=text):
            self.assertTrue(gstreamer.has_prop("e", "bitrate"))
            self.assertTrue(gstreamer.has_prop("e", "repeat-sequence-header"))
            self.assertFalse(gstreamer.has_prop("e", "bit"))

    def test_gst_inspect_caches_and_reports_missing_as_empty(self):
        with FakeInspect({"x264enc": ()}):
            self.assertTrue(gstreamer.gst_inspect("x264enc"))
            self.assertEqual(gstreamer.gst_inspect("nope"), "")
            self.assertEqual(gstreamer.subprocess.run.call_count, 2)
            gstreamer.gst_inspect("x264enc")
            self.assertEqual(gstreamer.subprocess.run.call_count, 2)

    def test_gst_inspect_survives_a_missing_binary(self):
        saved = dict(gstreamer._inspect_cache)
        gstreamer._inspect_cache.clear()
        try:
            with mock.patch.object(gstreamer.subprocess, "run",
                                   side_effect=FileNotFoundError):
                self.assertEqual(gstreamer.gst_inspect("x264enc"), "")
        finally:
            gstreamer._inspect_cache.clear()
            gstreamer._inspect_cache.update(saved)

    def test_pick_encoder_prefers_hardware_and_honours_a_request(self):
        with FakeInspect({"x264enc": (), "openh264enc": (), "vah264enc": ()}):
            self.assertEqual(gstreamer.pick_encoder(), "vah264enc")
            self.assertEqual(gstreamer.pick_encoder("auto"), "vah264enc")
            self.assertEqual(gstreamer.pick_encoder("x264enc"), "x264enc")
            self.assertIsNone(gstreamer.pick_encoder("nvh264enc"))
        with FakeInspect({}):
            self.assertIsNone(gstreamer.pick_encoder())


class MissingPipelineToolsTest(unittest.TestCase):
    """The checks GNOME and KDE share in their missing()."""

    def which(self, *present):
        return mock.patch.object(gstreamer.shutil, "which",
                                 side_effect=lambda tool: (
                                     f"/usr/bin/{tool}" if tool in present
                                     else None))

    def test_without_gstreamer_tools_elements_are_not_probed(self):
        with self.which(), FakeInspect({}) as inspect:
            self.assertEqual(gstreamer.missing_pipeline_tools(),
                             ["gst-launch-1.0", "gst-inspect-1.0"])
            inspect.patch.target.run.assert_not_called()

    def test_missing_elements_and_encoder(self):
        with self.which("gst-launch-1.0", "gst-inspect-1.0"), \
                FakeInspect({"videoconvert": ()}):
            self.assertEqual(gstreamer.missing_pipeline_tools(),
                             ["gstreamer:pipewiresrc", "gstreamer:h264parse",
                              "gstreamer:h264-encoder"])

    def test_nothing_missing(self):
        with self.which("gst-launch-1.0", "gst-inspect-1.0"), \
                FakeInspect({"pipewiresrc": (), "h264parse": (),
                             "videoconvert": (), "openh264enc": ()}):
            self.assertEqual(gstreamer.missing_pipeline_tools(), [])

    def test_every_pipewire_backend_reports_the_same_gaps(self):
        from backends import kde
        shared = ["gstreamer:pipewiresrc", "gstreamer:h264-encoder"]
        with self.which("gst-launch-1.0", "gst-inspect-1.0",
                        "kscreen-doctor"), \
                FakeInspect({"videoconvert": (), "h264parse": ()}), \
                mock.patch.object(gnome, "Gio", object()), \
                mock.patch.object(kde.kwin_helper, "is_current",
                                  return_value=True):
            for backend in (gnome.GnomeBackend, kde.KdeBackend):
                with self.subTest(backend=backend.name):
                    self.assertEqual(backend.missing(), shared)


class EncoderStartTest(unittest.TestCase):
    """choose_encoder() / start_encoder(): the start of every PipeWire
    backend's start_capture()."""

    def args(self, **values):
        defaults = dict(codec="h264", encoder="auto", width=2400,
                        height=1080, bitrate="12M", gop=30, fps=60)
        defaults.update(values)
        return types.SimpleNamespace(**defaults)

    def test_choose_encoder_notes_an_ignored_codec(self):
        with FakeInspect({"x264enc": ()}), \
                mock.patch.object(gstreamer, "log") as log:
            self.assertEqual(gstreamer.choose_encoder(
                self.args(codec="hevc"), "KDE"), "x264enc")
        log.assert_called_once_with(
            "note: KDE backend encodes h264 only; ignoring codec 'hevc'")

    def test_choose_encoder_without_one_is_a_clear_error(self):
        with FakeInspect({}), mock.patch.object(gstreamer, "log") as log:
            with self.assertRaisesRegex(RuntimeError,
                                        "no usable GStreamer H.264"):
                gstreamer.choose_encoder(self.args(), "KDE")
        log.assert_not_called()

    def test_start_encoder_builds_logs_and_spawns(self):
        process, stream = mock.Mock(), mock.Mock()
        with mock.patch.object(gstreamer, "build_pipeline",
                               return_value=["gst-launch-1.0", "x"]) as build, \
                mock.patch.object(gstreamer, "spawn_pipeline",
                                  side_effect=lambda describe: (
                                      describe(7) and (process, stream))), \
                mock.patch.object(gstreamer, "log") as log:
            result = gstreamer.start_encoder(42, self.args(fps=None),
                                             "x264enc")
        self.assertEqual(result, (process, stream))
        # GOP: at least 1 s of frames (keyframe_interval), as on Hyprland
        build.assert_called_once_with(42, 2400, 1080, 12000, 60, "x264enc",
                                      fd=7, fps=60, pin_colour=True,
                                      max_fps=None)
        log.assert_called_once_with(
            "encoder x264enc; capture cmd: gst-launch-1.0 x")

    def test_below_60_fps_the_capture_rate_is_capped(self):
        """Frame-rate agreement: a 30 or 45 fps stream must not be fed the
        compositor's 60 frames a second (twice the bitrate), but only in the
        pinned attempt, so the plain retry drops a cap a compositor refuses."""
        for fps, pinned, cap in ((30, True, 30), (45, True, 45),
                                 (60, True, None), (120, True, None),
                                 (30, False, None)):
            with self.subTest(fps=fps, pinned=pinned), \
                    mock.patch.object(gstreamer, "build_pipeline",
                                      return_value=["x"]) as build, \
                    mock.patch.object(gstreamer, "spawn_pipeline",
                                      side_effect=lambda describe: describe(7)), \
                    mock.patch.object(gstreamer, "log"):
                gstreamer.start_encoder(42, self.args(fps=fps), "x264enc",
                                        pin_colour=pinned)
                self.assertEqual(build.call_args.kwargs["max_fps"], cap)

    def test_capture_caps(self):
        self.assertEqual(gstreamer.capture_caps(2400, 1080),
                         "video/x-raw,width=2400,height=1080")
        self.assertEqual(gstreamer.capture_caps(2400, 1080, 30),
                         "video/x-raw,width=2400,height=1080,"
                         "max-framerate=30/1")


class PipelineTest(unittest.TestCase):
    ELEMENTS = {"x264enc": ("vbv-buf-capacity",), "openh264enc": (),
                "vah264enc": ("cpb-size",), "vaapih264enc": ("cpb-length",),
                "videoconvert": ("n-threads",),
                "pipewiresrc": ("keepalive-time",), "capssetter": ("caps",)}

    def setUp(self):
        self.inspect = FakeInspect(self.ELEMENTS)
        self.inspect.__enter__()
        self.addCleanup(self.inspect.__exit__)
        cpu_patch = mock.patch("os.cpu_count", return_value=8)
        cpu_patch.start()
        self.addCleanup(cpu_patch.stop)

    def test_x264_chain(self):
        # No frame waits inside x264 (issue #6): one thread, one slice, and
        # a constant frame rate in the caps.
        self.assertEqual(
            gstreamer.encoder_chain("x264enc", 12000, 30, 60),
            "videoconvert n-threads=4 ! video/x-raw,format=I420,colorimetry=bt709 ! "
            "capssetter caps=video/x-raw,framerate=60/1 ! x264enc "
            "tune=zerolatency speed-preset=ultrafast bitrate=12000 "
            "key-int-max=30 bframes=0 threads=1 sliced-threads=false "
            "byte-stream=true vbv-buf-capacity=250")

    def test_x264_chain_without_capssetter(self):
        with FakeInspect({k: v for k, v in self.ELEMENTS.items() if k != "capssetter"}):
            chain = gstreamer.encoder_chain("x264enc", 12000, 30, 60)
        self.assertNotIn("capssetter", chain)
        self.assertIn("! x264enc tune=zerolatency", chain)

    def test_openh264_chain(self):
        self.assertEqual(
            gstreamer.encoder_chain("openh264enc", 4000, 60, 30),
            "videoconvert n-threads=4 ! video/x-raw,format=I420,colorimetry=bt709 ! "
            "capssetter caps=video/x-raw,framerate=30/1 ! openh264enc "
            "usage-type=camera rate-control=bitrate bitrate=4000000 "
            "gop-size=60 complexity=low")

    def test_openh264_without_capssetter_stays_in_screen_mode(self):
        # camera mode fails on a variable frame rate ("Openh264 returned 3")
        with FakeInspect({k: v for k, v in self.ELEMENTS.items() if k != "capssetter"}):
            chain = gstreamer.encoder_chain("openh264enc", 4000, 60, 30)
        self.assertIn("! openh264enc usage-type=screen ", chain)
        self.assertNotIn("capssetter", chain)

    def test_va_chain_without_vapostproc_converts_on_the_cpu(self):
        self.assertEqual(
            gstreamer.encoder_chain("vah264enc", 12000, 30, 60),
            "videoconvert n-threads=4 ! video/x-raw,format=NV12,colorimetry=bt709 ! "
            "capssetter caps=video/x-raw,framerate=60/1 ! vah264enc "
            "rate-control=cbr bitrate=12000 key-int-max=30 b-frames=0 "
            "target-usage=7 cpb-size=6000")

    def test_vaapi_chain(self):
        self.assertEqual(
            gstreamer.encoder_chain("vaapih264enc", 8000, 15, 120),
            "videoconvert n-threads=4 ! video/x-raw,format=NV12,colorimetry=bt709 ! "
            "capssetter caps=video/x-raw,framerate=120/1 ! vaapih264enc "
            "rate-control=cbr bitrate=8000 keyframe-period=15 max-bframes=0 "
            "cpb-length=250")

    def test_nvenc_chain_converts_on_the_cpu_without_cuda_elements(self):
        self.assertEqual(
            gstreamer.encoder_chain("nvh264enc", 12000, 60, 60),
            "videoconvert n-threads=4 ! video/x-raw,format=NV12,colorimetry=bt709 ! "
            "capssetter caps=video/x-raw,framerate=60/1 ! nvh264enc "
            "rc-mode=cbr bitrate=12000 gop-size=60 bframes=0 preset=p1")

    def test_nvenc_chain_on_the_gpu(self):
        elements = dict(self.ELEMENTS, cudaupload=(), cudaconvert=(),
                        nvh264enc=("tune", "zerolatency", "rc-lookahead",
                                   "vbv-buffer-size"))
        with FakeInspect(elements):
            self.assertEqual(
                gstreamer.encoder_chain("nvh264enc", 12000, 60, 60),
                "cudaupload ! cudaconvert ! video/x-raw(memory:CUDAMemory),"
                "format=NV12,colorimetry=bt709 ! "
                "capssetter caps=video/x-raw,framerate=60/1 ! nvh264enc "
                "rc-mode=cbr bitrate=12000 gop-size=60 bframes=0 preset=p1 "
                "tune=ultra-low-latency zerolatency=true rc-lookahead=0 "
                "vbv-buffer-size=1200")                     # 100 ms

    def test_every_chain_feeds_a_420_format(self):
        for encoder in gstreamer.ENCODERS:
            with self.subTest(encoder=encoder):
                chain = gstreamer.encoder_chain(encoder, 8000, 30)
                self.assertRegex(chain, r"format=(NV12|I420),colorimetry=bt709 ! ")

    def test_every_chain_has_the_nominal_rate_right_before_the_encoder(self):
        # PipeWire announces framerate=0/1; VA and NVENC would assume 30 fps
        # and send twice the bitrate at 60.
        for encoder in gstreamer.ENCODERS:
            with self.subTest(encoder=encoder):
                chain = gstreamer.encoder_chain(encoder, 8000, 30, 60)
                self.assertRegex(chain, r"capssetter caps=video/x-raw,"
                                        rf"framerate=60/1 ! {encoder} ")

    def test_without_capssetter_every_chain_still_builds(self):
        with FakeInspect({k: v for k, v in self.ELEMENTS.items() if k != "capssetter"}):
            for encoder in gstreamer.ENCODERS:
                with self.subTest(encoder=encoder):
                    self.assertNotIn("capssetter",
                                     gstreamer.encoder_chain(encoder, 8000, 30))

    def test_va_on_a_second_gpu_uses_that_gpus_postproc(self):
        elements = dict(self.ELEMENTS, varenderD129h264enc=("cpb-size",),
                        varenderD129postproc=())
        with FakeInspect(elements):
            chain = gstreamer.encoder_chain("varenderD129h264enc", 12000, 30, 60)
        self.assertTrue(chain.startswith(
            "varenderD129postproc ! video/x-raw(memory:VAMemory),format=NV12"))
        self.assertIn("! varenderD129h264enc rate-control=cbr", chain)

    def test_unknown_encoder_is_rejected(self):
        with self.assertRaises(ValueError):
            gstreamer.encoder_chain("v4l2h264enc", 1, 1)

    def test_build_pipeline(self):
        argv = gstreamer.build_pipeline(42, 2400, 1080, 12000, 30, "x264enc",
                                        fd=7, fps=60)
        self.assertEqual(argv[:6], ["gst-launch-1.0", "-q", "pipewiresrc",
                                    "path=42", "do-timestamp=true",
                                    "keepalive-time=1000"])
        description = " ".join(argv[2:])
        self.assertIn("! video/x-raw,width=2400,height=1080 ! "
                      + gstreamer.LEAKY_QUEUE + " ! videoconvert", description)
        self.assertTrue(description.endswith(
            "! h264parse config-interval=-1 "
            "! video/x-h264,stream-format=byte-stream,alignment=au "
            "! fdsink fd=7 sync=false"))

    def test_pipewiresrc_without_keepalive_support(self):
        gstreamer._inspect_cache["pipewiresrc"] = inspect_output()
        self.assertEqual(gstreamer.pipewiresrc(5, "always-copy=true"),
                         "pipewiresrc path=5 do-timestamp=true always-copy=true")


class VaRateControlTest(unittest.TestCase):
    def test_vbr_peak_is_the_chosen_bitrate(self):
        # VBR's peak is bitrate * 100 / target-percentage (default 66), which
        # would raise the CPB floor too.
        vbr_only = ('rate-control        : mode\n'
                    '                      Enum "X" Default: 4, "vbr"\n'
                    '                         (4): vbr              - V\n'
                    '                         (16): cqp             - Q\n')
        text = (inspect_output("cpb-size", "target-percentage") + vbr_only)
        with FakeInspect({"capssetter": ("caps",), "videoconvert": ()}):
            gstreamer._inspect_cache["vah264enc"] = text
            chain = gstreamer.encoder_chain("vah264enc", 20000, 60, 60)
        self.assertIn("rate-control=vbr", chain)
        self.assertIn("cpb-size=10000", chain)
        self.assertIn("target-percentage=100", chain)

    def test_cbr_leaves_target_percentage_alone(self):
        with FakeInspect({"capssetter": ("caps",), "videoconvert": (),
                          "vah264enc": ("cpb-size", "target-percentage")}):
            chain = gstreamer.encoder_chain("vah264enc", 20000, 60, 60)
        self.assertNotIn("target-percentage", chain)


class VaEncoderOnTest(unittest.TestCase):
    """va_encoder_on: the VA element that encodes on a given render node
    (GStreamer names the first VA GPU's vah264enc, a second one's
    varenderD129h264enc)."""

    @staticmethod
    def element(node):
        return inspect_output("cpb-size") + (
            f"  device-path         : DRM device path\n"
            f"                        flags: readable\n"
            f'                        String. Default: "{node}"\n')

    def test_picks_the_element_on_the_requested_node(self):
        with FakeInspect({}):
            gstreamer._inspect_cache.update({
                "vah264enc": self.element("/dev/dri/renderD128"),
                "varenderD129h264enc": self.element("/dev/dri/renderD129")})
            self.assertEqual(gstreamer.va_encoder_on("/dev/dri/renderD128"),
                             "vah264enc")
            self.assertEqual(gstreamer.va_encoder_on("/dev/dri/renderD129"),
                             "varenderD129h264enc")
            self.assertIsNone(gstreamer.va_encoder_on("/dev/dri/renderD130"))

    def test_low_power_encoder_when_its_the_only_one(self):
        with FakeInspect({}):
            gstreamer._inspect_cache["vah264lpenc"] = self.element(
                "/dev/dri/renderD128")
            self.assertEqual(gstreamer.va_encoder_on("/dev/dri/renderD128"),
                             "vah264lpenc")

    def test_is_va_encoder(self):
        for name in ("vah264enc", "vah264lpenc", "varenderD129h264enc"):
            self.assertTrue(gstreamer.is_va_encoder(name), name)
        for name in ("vaapih264enc", "nvh264enc", "vah265enc"):
            self.assertFalse(gstreamer.is_va_encoder(name), name)


class XdphPipelineTest(unittest.TestCase):
    """The Hyprland-on-NVIDIA pipeline (xdph.build_pipeline)."""

    ELEMENTS = {"pipewiresrc": (), "capssetter": ("caps",),
                "nvh264enc": ("vbv-buffer-size", "zerolatency", "tune",
                              "rc-lookahead", "repeat-sequence-header")}

    def test_nvenc_gets_the_stream_fps_and_a_keyframe_vbv(self):
        # xdph announces framerate=0/1 whatever the output's refresh
        with FakeInspect(self.ELEMENTS):
            description = " ".join(xdph.build_pipeline(42, 12000, 60, 7, fps=60))
        self.assertIn("colorimetry=bt709 ! capssetter caps=video/x-raw,"
                      "framerate=60/1 ! nvh264enc", description)
        self.assertIn("vbv-buffer-size=1200", description)    # 100 ms

    def test_without_capssetter_the_pipeline_is_unchanged(self):
        with FakeInspect({k: v for k, v in self.ELEMENTS.items()
                          if k != "capssetter"}):
            description = " ".join(xdph.build_pipeline(42, 12000, 60, 7, fps=60))
        self.assertIn("colorimetry=bt709 ! nvh264enc", description)


class SpawnPipelineTest(unittest.TestCase):
    """spawn_pipeline with a real child process standing in for gst-launch."""

    def test_stream_carries_what_the_child_writes_to_the_fd(self):
        def description(fd):
            return ["sh", "-c", f"printf 'annexb' >&{fd}; echo 'a warning' >&2"]

        with mock.patch.object(gstreamer, "log") as log:
            proc, stream = gstreamer.spawn_pipeline(description, label="gst")
            try:
                self.assertEqual(stream.read(), b"annexb")   # EOF: child done
                proc.wait(timeout=5)
                deadline = time.monotonic() + 5
                while not log.called and time.monotonic() < deadline:
                    time.sleep(0.01)
            finally:
                stream.close()
        log.assert_called_with("gst: a warning")

    def test_popen_arguments(self):
        with mock.patch.object(gstreamer.subprocess, "Popen") as popen:
            popen.return_value.stderr = io.BytesIO()
            proc, stream = gstreamer.spawn_pipeline(lambda fd: ["gst", str(fd)])
            stream.close()
        (argv,), kwargs = popen.call_args
        write_fd = kwargs["pass_fds"][0]
        self.assertEqual(argv, ["gst", str(write_fd)])
        self.assertEqual(kwargs, {"stdin": subprocess.DEVNULL,
                                  "stdout": subprocess.DEVNULL,
                                  "stderr": subprocess.PIPE,
                                  "pass_fds": (write_fd,),
                                  "start_new_session": True,
                                  "env": gstreamer.gst_env()})
        with self.assertRaises(OSError):
            os.fstat(write_fd)              # our copy of the write end closed

    def test_spawn_failure_leaves_no_fd_open(self):
        before = set(os.listdir("/proc/self/fd"))
        with self.assertRaises(FileNotFoundError):
            gstreamer.spawn_pipeline(
                lambda fd: ["/nonexistent/gst-launch-1.0", str(fd)])
        self.assertEqual(set(os.listdir("/proc/self/fd")), before)

    def test_description_failure_leaves_no_fd_open(self):
        def broken(_fd):
            raise ValueError("unsupported encoder")

        before = set(os.listdir("/proc/self/fd"))
        with self.assertRaises(ValueError):
            gstreamer.spawn_pipeline(broken)
        self.assertEqual(set(os.listdir("/proc/self/fd")), before)


class StopPipelineTest(unittest.TestCase):
    def test_none_and_exited_processes_are_left_alone(self):
        gstreamer.stop_pipeline(None)
        exited = mock.Mock()
        exited.poll.return_value = 0
        gstreamer.stop_pipeline(exited)
        exited.terminate.assert_not_called()

    def test_terminate_then_kill_after_three_seconds(self):
        stuck = mock.Mock()
        stuck.poll.return_value = None
        stuck.wait.side_effect = [subprocess.TimeoutExpired("gst", 3), 0]
        gstreamer.stop_pipeline(stuck)
        self.assertEqual([call[0] for call in stuck.method_calls],
                         ["poll", "terminate", "wait", "kill", "wait"])
        self.assertEqual(stuck.wait.call_args_list[0], mock.call(timeout=3))

    def test_real_process_stops(self):
        proc = subprocess.Popen(["sleep", "30"])
        gstreamer.stop_pipeline(proc)
        self.assertIsNotNone(proc.poll())


if __name__ == "__main__":
    unittest.main()


class HardwareEncoderEnvironmentTest(unittest.TestCase):
    def test_a_decode_only_va_driver_is_left_out(self):
        # LIBVA_DRIVER_NAME=nvidia (set for browser video decoding on NVIDIA
        # setups) hid the AMD / Intel GPU's VA-API encoder.
        env = gstreamer.gst_env({"LIBVA_DRIVER_NAME": "nvidia", "HOME": "/h"})
        self.assertEqual(env, {"HOME": "/h"})

    def test_a_driver_that_encodes_is_kept(self):
        env = gstreamer.gst_env({"LIBVA_DRIVER_NAME": "i965"})
        self.assertEqual(env, {"LIBVA_DRIVER_NAME": "i965"})

    def test_probes_run_with_that_environment(self):
        with FakeInspect({"x264enc": ()}), \
                mock.patch.dict(os.environ, {"LIBVA_DRIVER_NAME": "nvidia"}):
            gstreamer.gst_inspect("x264enc")
            kwargs = gstreamer.subprocess.run.call_args.kwargs
        self.assertNotIn("LIBVA_DRIVER_NAME", kwargs["env"])

    def test_nvenc_is_tried_after_va_api_and_before_the_cpu(self):
        order = gstreamer.ENCODERS
        self.assertLess(order.index("vah264enc"), order.index("nvh264enc"))
        self.assertLess(order.index("nvh264enc"), order.index("x264enc"))
        self.assertNotIn("x264enc", gstreamer.HARDWARE_ENCODERS)


class NoHardwareEncoderHintTest(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        os.environ.pop("LIBVA_DRIVER_NAME", None)

    def test_nothing_to_say_without_an_amd_or_intel_gpu(self):
        self.assertIsNone(gstreamer.no_hardware_encoder_hint(["nvidia"], set()))
        self.assertIsNone(gstreamer.no_hardware_encoder_hint([], set()))

    def test_amd_on_fedora_points_at_the_freeworld_driver(self):
        hint = gstreamer.no_hardware_encoder_hint(["amdgpu"], {"fedora"})
        self.assertIn("AMD GPU", hint)
        self.assertIn("mesa-va-drivers-freeworld", hint)

    def test_amd_on_opensuse_points_at_packman(self):
        hint = gstreamer.no_hardware_encoder_hint(["amdgpu"],
                                                  {"opensuse-tumbleweed",
                                                   "opensuse", "suse"})
        self.assertIn("Packman", hint)

    def test_intel_elsewhere_gets_the_plain_advice(self):
        hint = gstreamer.no_hardware_encoder_hint(["i915"], {"arch"})
        self.assertIn("Intel GPU", hint)
        self.assertNotIn("freeworld", hint)

    def test_a_set_driver_name_is_mentioned(self):
        os.environ["LIBVA_DRIVER_NAME"] = "nvidia"
        hint = gstreamer.no_hardware_encoder_hint(["amdgpu", "nvidia"], set())
        self.assertIn("LIBVA_DRIVER_NAME=nvidia", hint)

    def test_gpu_drivers_from_sysfs(self):
        import tempfile
        root = tempfile.mkdtemp()
        for card, driver in (("card0", "nvidia"), ("card1", "amdgpu")):
            os.makedirs(f"{root}/class/drm/{card}/device")
            os.makedirs(f"{root}/bus/{driver}", exist_ok=True)
            os.symlink(f"{root}/bus/{driver}",
                       f"{root}/class/drm/{card}/device/driver")
        os.makedirs(f"{root}/class/drm/card1-eDP-1")       # a connector
        self.assertEqual(gstreamer.gpu_kernel_drivers(root),
                         ["nvidia", "amdgpu"])
