"""Tests for the Hyprland backend's encoders (backends/hyprland.py).

Encoder choice: with Hyprland rendering on NVIDIA, wf-recorder can only
capture through wl_shm (Hyprland copies every frame on its render thread),
so the zero-copy xdph + GStreamer NVENC path comes first, also for NVENC
picked by name. VA-API on a GPU other than Hyprland's can't go through
wf-recorder on FFmpeg 8+ (hwupload), so it goes through xdph + GStreamer.

The wf-recorder command: wf-recorder opens every encoder with a 1/1000000
time base, which made x264 and VA-API budget for ~1,000,000 fps (grey or
blurry picture); every encoder now gets the stream's rate through the -F
filter (encoder_timebase_filter).

No GPU, ffmpeg or Hyprland is needed: the machine is faked."""

import support  # noqa: F401  (must come first: sys.path + scratch HOME)

import contextlib
import types
import unittest
from unittest import mock

from backends import hyprland

# A hybrid laptop as the kernel shows it: NVIDIA on card0/renderD129 (where
# Hyprland renders), the AMD iGPU on card1/renderD128.
HYBRID = {"cards": {"card0": "nvidia", "card1": "amdgpu"},
          "nodes": {"/dev/dri/renderD128": "card1",
                    "/dev/dri/renderD129": "card0"},
          "compositor": "card0"}
AMD_ONLY = {"cards": {"card1": "amdgpu"},
            "nodes": {"/dev/dri/renderD128": "card1"},
            "compositor": "card1"}


@contextlib.contextmanager
def machine(spec, xdph_problem=None, va_element="vah264enc",
            software=("libx264",), can_upload=False):
    """Fake GPUs, GStreamer and ffmpeg for encoder_candidates."""
    cards, nodes = spec["cards"], spec["nodes"]
    aliases = {f"/dev/dri/{card}": card for card in cards}
    aliases["/dev/dri/by-path/pci-0000:c5:00.0-render"] = "card1"

    def card_of(path):
        return nodes.get(path) or aliases.get(path) or (
            path if path in cards else None)

    def gpu_driver(path):
        return cards.get(card_of(path) or "")

    def render_node(card):
        return next((n for n, c in nodes.items() if c == card), None)

    def va_driver_for(node):
        return hyprland.VA_DRIVERS.get(gpu_driver(node) or "")

    hyprland._logged.clear()
    with mock.patch.object(hyprland, "compositor_card",
                           return_value=spec["compositor"]), \
         mock.patch.object(hyprland, "_card_of", side_effect=card_of), \
         mock.patch.object(hyprland, "gpu_driver", side_effect=gpu_driver), \
         mock.patch.object(hyprland, "render_node", side_effect=render_node), \
         mock.patch.object(hyprland, "va_driver_for", side_effect=va_driver_for), \
         mock.patch.object(hyprland, "va_installed", return_value=False), \
         mock.patch.object(hyprland, "va_encode_nodes",
                           return_value=sorted(n for n in nodes
                                               if va_driver_for(n))), \
         mock.patch.object(hyprland.gstreamer, "va_encoder_on",
                           return_value=va_element), \
         mock.patch.object(hyprland.xdph, "unavailable_reason",
                           side_effect=lambda elements=None: xdph_problem), \
         mock.patch.object(hyprland, "software_encoders",
                           side_effect=lambda: list(software)), \
         mock.patch.object(hyprland, "wf_recorder_can_upload",
                           return_value=can_upload), \
         mock.patch.object(hyprland, "log") as log:
        yield log


def encoders(requested, spec=HYBRID, device=None, **fakes):
    with machine(spec, **fakes):
        return [c[0] for c in hyprland.encoder_candidates(requested, device)]


class NvidiaEncoderTest(unittest.TestCase):
    def test_auto_starts_with_the_zero_copy_path(self):
        self.assertEqual(encoders("auto", va_element=None),
                         [hyprland.XDPH_NVENC, "h264_nvenc", "libx264"])

    def test_nvenc_chosen_by_name_also_starts_with_it(self):
        self.assertEqual(encoders("h264_nvenc"),
                         [hyprland.XDPH_NVENC, "h264_nvenc", "libx264"])

    def test_without_the_portal_nvenc_goes_through_wf_recorder(self):
        self.assertEqual(encoders("h264_nvenc", xdph_problem="not running"),
                         ["h264_nvenc", "libx264"])

    def test_a_cpu_encoder_chosen_by_name_stays_first(self):
        self.assertEqual(encoders("libx264"), ["libx264"])

    def test_other_gpus_never_get_the_nvidia_path(self):
        self.assertEqual(encoders("auto", spec=AMD_ONLY),
                         ["h264_vaapi", hyprland.XDPH_VA, "libx264"])

    def test_auto_on_hybrid_tries_the_igpus_va_before_the_cpu(self):
        self.assertEqual(encoders("auto"),
                         [hyprland.XDPH_NVENC, "h264_nvenc", hyprland.XDPH_VA,
                          "libx264"])


class VaapiTest(unittest.TestCase):
    def candidates(self, requested, spec, device, **fakes):
        with machine(spec, **fakes) as log:
            return hyprland.encoder_candidates(requested, device), log

    def test_vaapi_on_the_compositors_gpu_is_zero_copy(self):
        # wf-recorder enables DMA-BUF only when -d is the compositor's render
        # node path, so any name of that GPU becomes that path.
        for device in ("/dev/dri/card1", "/dev/dri/renderD128",
                       "/dev/dri/by-path/pci-0000:c5:00.0-render"):
            with self.subTest(device=device):
                cands, _ = self.candidates("h264_vaapi", AMD_ONLY, device)
                self.assertEqual(cands[0][:3], ("h264_vaapi",
                                                "/dev/dri/renderD128",
                                                {"LIBVA_DRIVER_NAME": "radeonsi"}))
                self.assertNotIn("uploaded", cands[0][3])

    def test_vaapi_on_another_gpu_goes_through_xdph_first(self):
        cands, log = self.candidates("h264_vaapi", HYBRID,
                                     "/dev/dri/renderD128")
        self.assertEqual([c[0] for c in cands],
                         [hyprland.XDPH_VA, hyprland.XDPH_NVENC, "h264_nvenc",
                          "libx264"])
        self.assertEqual(cands[0][1], "/dev/dri/renderD128")
        said = [c.args[0] for c in log.call_args_list]
        self.assertEqual(sum("isn't the GPU Hyprland renders on" in m
                             for m in said), 1)

    def test_old_ffmpeg_can_still_upload_through_wf_recorder(self):
        cands, _ = self.candidates("h264_vaapi", HYBRID, "/dev/dri/renderD128",
                                   can_upload=True)
        self.assertEqual([c[0] for c in cands][:2],
                         [hyprland.XDPH_VA, "h264_vaapi"])
        self.assertIn("uploaded from system memory", cands[1][3])

    def test_the_cross_gpu_line_is_logged_once(self):
        with machine(HYBRID) as log:
            for _ in range(3):
                hyprland.encoder_candidates("h264_vaapi", "/dev/dri/renderD128")
        said = [c.args[0] for c in log.call_args_list]
        self.assertEqual(sum("isn't the GPU" in m for m in said), 1)

    def test_a_device_without_va_encode_moves_to_one_with_it(self):
        # the default --device is renderD128, which can be the NVIDIA GPU
        spec = dict(HYBRID, nodes={"/dev/dri/renderD128": "card0",
                                   "/dev/dri/renderD129": "card1"})
        cands, _ = self.candidates("h264_vaapi", spec, "/dev/dri/renderD128")
        self.assertEqual(cands[0][:2], (hyprland.XDPH_VA, "/dev/dri/renderD129"))

    def test_xdph_va_is_skipped_without_its_elements(self):
        self.assertEqual(encoders("h264_vaapi", device="/dev/dri/renderD128",
                                  va_element=None),
                         [hyprland.XDPH_NVENC, "h264_nvenc", "libx264"])


class SoftwareEncoderTest(unittest.TestCase):
    def test_libopenh264_is_not_offered_when_ffmpeg_lacks_it(self):
        with mock.patch.object(hyprland, "software_encoders",
                               return_value=["libx264"]):
            self.assertNotIn("libopenh264", hyprland.encoder_choices())
        with mock.patch.object(hyprland, "software_encoders",
                               return_value=["libx264", "libopenh264"]):
            self.assertIn("libopenh264", hyprland.encoder_choices())

    def test_asking_for_a_missing_one_says_so_and_uses_the_other(self):
        with machine(HYBRID) as log:
            cands = hyprland.encoder_candidates("libopenh264", None)
        self.assertEqual([c[0] for c in cands], ["libx264"])
        self.assertIn("leave it out", log.call_args_list[-1].args[0])


class CandidateFilterTest(unittest.TestCase):
    def backend(self, codec):
        b = hyprland.HyprlandBackend.__new__(hyprland.HyprlandBackend)
        b.a = types.SimpleNamespace(encoder="auto", device=None, codec=codec)
        b._working = None
        return b

    def test_hevc_drops_both_xdph_paths(self):
        with machine(HYBRID):
            cands = [c[0] for c in self.backend("hevc")._candidates()]
        self.assertEqual(cands, ["h264_nvenc", "libx264"])


def args(**values):
    defaults = dict(output="EXT-1", bitrate="20M", fps=30, gop=30,
                    width=2772, height=1280, codec="h264")
    defaults.update(values)
    return types.SimpleNamespace(**defaults)


class RateControlBufferTest(unittest.TestCase):
    """Every encoder but OpenH264 gets room for a sharp keyframe
    (gstreamer.KEYFRAME_MIN_VBV_MS, as on GNOME and KDE)."""

    def bufsize(self, encoder, fps=30, bitrate="20M"):
        params = hyprland.encoder_params(encoder, args(bitrate=bitrate, fps=fps))
        return int(next(p for p in params if p.startswith("bufsize="))[8:])

    def test_at_least_250_ms(self):
        for encoder in ("libx264", "h264_vaapi"):
            with self.subTest(encoder=encoder):
                self.assertEqual(self.bufsize(encoder), 20_000_000 // 4)

    def test_nvenc_at_least_100_ms(self):
        """A shorter keyframe burst on the path that already looked right."""
        self.assertEqual(self.bufsize("h264_nvenc"), 20_000_000 // 10)
        self.assertEqual(self.bufsize("h264_nvenc", fps=10),
                         20_000_000 * 2 // 10)              # 2 frames

    def test_openh264_keeps_two_frames(self):
        self.assertEqual(self.bufsize("libopenh264"), 20_000_000 * 2 // 30)

    def test_gop_is_at_least_a_second(self):
        params = hyprland.encoder_params("libx264", args(fps=60, gop=30))
        self.assertIn("g=60", params)


class WfRecorderCommandTest(unittest.TestCase):
    """The wf-recorder command _spawn builds."""

    def command(self, encoder, fps=30, plain_colour=False, device=None,
                same_gpu=True):
        backend = hyprland.HyprlandBackend.__new__(hyprland.HyprlandBackend)
        backend.a = args(fps=fps)
        with mock.patch.object(hyprland.subprocess, "Popen") as popen, \
                mock.patch.object(hyprland, "wf_recorder_flags",
                                  return_value={"buffrate"}), \
                mock.patch.object(hyprland, "same_gpu_as_compositor",
                                  return_value=same_gpu), \
                mock.patch.object(hyprland.colour, "ffmpeg_filter_options",
                                  return_value=frozenset(
                                      {"out_color_matrix", "out_range"})), \
                mock.patch.object(hyprland, "hypr_env", return_value={}), \
                mock.patch.object(hyprland.threading, "Thread"), \
                mock.patch.object(hyprland, "log"):
            backend._spawn(encoder, device, {}, plain_colour=plain_colour)
        return popen.call_args.args[0]

    @staticmethod
    def filter_of(cmd):
        return cmd[cmd.index("-F") + 1]

    def test_every_wf_recorder_encoder_gets_the_stream_fps(self):
        for encoder in ("libx264", "libopenh264", "h264_vaapi", "h264_nvenc"):
            for fps in (30, 60):
                with self.subTest(encoder=encoder, fps=fps):
                    cmd = self.command(encoder, fps=fps)
                    self.assertEqual(cmd.count("-F"), 1)
                    self.assertTrue(self.filter_of(cmd).endswith(
                        hyprland.encoder_timebase_filter(fps)))
                    self.assertIn(f"settb=1/{fps},", self.filter_of(cmd))

    def test_timebase_filter_keeps_timestamps_strictly_increasing(self):
        # settb alone let two frames share a timestamp, and the muxer dropped
        # one ("non monotonically increasing dts")
        self.assertEqual(
            hyprland.encoder_timebase_filter(30),
            "settb=1/30,setpts='if(isnan(PREV_OUTPTS),PTS,"
            "max(PTS,PREV_OUTPTS+1))'")

    def test_colour_conversion_comes_first_and_is_labelled(self):
        cmd = self.command("libx264")
        self.assertTrue(self.filter_of(cmd).startswith(
            "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p,settb="))
        self.assertIn("colorspace=bt709", cmd)

    def test_plain_colour_retry_still_gets_the_fps(self):
        cmd = self.command("libx264", plain_colour=True)
        self.assertTrue(self.filter_of(cmd).startswith("settb=1/30,"))
        self.assertNotIn("colorspace=bt709", cmd)
        cmd = self.command("h264_vaapi", plain_colour=True,
                           device="/dev/dri/renderD128")
        self.assertTrue(self.filter_of(cmd).startswith(
            hyprland.WF_VAAPI_FILTER + ",settb=1/30,"))
        self.assertNotIn("colorspace=bt709", cmd)

    def test_vaapi_from_another_gpu_uploads(self):
        cmd = self.command("h264_vaapi", device="/dev/dri/renderD128",
                           same_gpu=False)
        self.assertTrue(self.filter_of(cmd).startswith("hwupload,scale_vaapi="))

    def test_vaapi_on_the_same_gpu_does_not_upload(self):
        cmd = self.command("h264_vaapi", device="/dev/dri/renderD128")
        self.assertNotIn("hwupload", self.filter_of(cmd))
        self.assertEqual(cmd[cmd.index("-d") + 1], "/dev/dri/renderD128")

    def test_nvenc_keeps_converting_by_itself(self):
        cmd = self.command("h264_nvenc")
        self.assertTrue(self.filter_of(cmd).startswith("settb="))
        self.assertIn("colorspace=bt709", cmd)


class XdphVaSpawnTest(unittest.TestCase):
    def test_runs_the_shared_gstreamer_pipeline_without_libva_nvidia(self):
        backend = hyprland.HyprlandBackend.__new__(hyprland.HyprlandBackend)
        backend.a = args()
        session = types.SimpleNamespace(node=77)
        with mock.patch.object(hyprland.xdph, "ScreenCastSession",
                               return_value=session), \
                mock.patch.object(hyprland.gstreamer, "va_encoder_on",
                                  return_value="vah264enc"), \
                mock.patch.object(hyprland.gstreamer, "build_pipeline",
                                  return_value=["gst-launch-1.0"]) as build, \
                mock.patch.object(hyprland.gstreamer, "gst_env",
                                  return_value={"PATH": "/usr/bin"}), \
                mock.patch.object(hyprland.subprocess, "Popen") as popen, \
                mock.patch.object(hyprland.os, "fdopen"), \
                mock.patch.object(hyprland.threading, "Thread"), \
                mock.patch.object(hyprland, "log"):
            backend._spawn_xdph(hyprland.XDPH_VA, "/dev/dri/renderD128")
        call = build.call_args
        self.assertEqual(call.args[0], 77)
        self.assertEqual(call.args[5], "vah264enc")
        self.assertEqual(call.kwargs["fps"], 30)
        self.assertEqual(popen.call_args.kwargs["env"], {"PATH": "/usr/bin"})


if __name__ == "__main__":
    unittest.main()
