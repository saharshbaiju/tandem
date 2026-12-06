"""Tests for the Hyprland backend's encoder choice (backends/hyprland.py).

With Hyprland rendering on NVIDIA, wf-recorder can only capture through
wl_shm: Hyprland copies every frame on its render thread. The xdph +
GStreamer NVENC path is zero-copy, so every NVENC request should get it
first, including NVENC picked by name in the settings."""

import support  # noqa: F401  (must come first: sys.path + scratch HOME)

import types
import unittest
from unittest import mock

from backends import hyprland


def encoders(requested, driver="nvidia", xdph_problem=None):
    with mock.patch.object(hyprland, "compositor_card",
                           return_value="card0"), \
         mock.patch.object(hyprland, "gpu_driver", return_value=driver), \
         mock.patch.object(hyprland, "render_node",
                           return_value="/dev/dri/renderD128"), \
         mock.patch.object(hyprland, "va_driver_for", return_value="radeonsi"), \
         mock.patch.object(hyprland.xdph, "unavailable_reason",
                           return_value=xdph_problem), \
         mock.patch.object(hyprland, "software_encoders",
                           return_value=["libx264"]):
        return [candidate[0]
                for candidate in hyprland.encoder_candidates(requested, None)]


class NvidiaEncoderTest(unittest.TestCase):
    def test_auto_starts_with_the_zero_copy_path(self):
        self.assertEqual(encoders("auto"),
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
        self.assertEqual(encoders("auto", driver="amdgpu"),
                         ["h264_vaapi", "libx264"])


class RateControlBufferTest(unittest.TestCase):
    """x264 gets room for a sharp keyframe (gstreamer.X264_MIN_VBV_MS, as on
    GNOME and KDE); hardware encoders keep the 2-frame buffer."""

    def bufsize(self, encoder, fps=30, bitrate="20M"):
        a = types.SimpleNamespace(bitrate=bitrate, fps=fps, gop=30,
                                  width=2772, height=1280)
        params = hyprland.encoder_params(encoder, a)
        return int(next(p for p in params if p.startswith("bufsize="))[8:])

    def test_x264_gets_at_least_250_ms(self):
        self.assertEqual(self.bufsize("libx264"), 20_000_000 // 4)

    def test_hardware_encoders_keep_two_frames(self):
        for encoder in ("h264_vaapi", "h264_nvenc", "libopenh264"):
            with self.subTest(encoder=encoder):
                self.assertEqual(self.bufsize(encoder), 20_000_000 * 2 // 30)
