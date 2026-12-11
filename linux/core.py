"""
core.py - shared config, detection and dependency logic for Tandem.

Used by the TUI (tui.py). The streaming engine (tandemd.py) stays a standalone
CLI that the TUI launches with explicit flags built from a Config here.

Supported desktops (see backends/), on Arch, Fedora, Debian / Ubuntu,
openSUSE and their derivatives (package names for each in DEPS):
    Hyprland                      -> hyprland backend
    GNOME on Wayland              -> gnome backend
    KDE Plasma on Wayland         -> kde backend

Anything that differs per desktop is asked of the backend's module hooks
(backends.module(name), documented in backends/__init__.py), never decided
here by backend name.
"""

import glob
import importlib.util
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from urllib.parse import quote

import backends
import secure_link
from backends import gstreamer
from backends import kwin_helper
from backends import hyprland as hypr_backend

CONFIG_DIR = secure_link.CONFIG_DIR
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")
# Everything the daemon logs while the TUI runs it, so it can be read (and
# attached to a bug report) after the live view has moved on. Each TUI
# session starts a new file; the previous session's stays as tandemd.log.1.
STATE_DIR = os.path.join(os.environ.get("XDG_STATE_HOME")
                         or os.path.expanduser("~/.local/state"), "tandem")
DAEMON_LOG_PATH = os.path.join(STATE_DIR, "tandemd.log")
# Shared secret a phone must prove it knows to connect at all (see
# secure_link.py); it travels only inside the QR code.
PAIRING_KEY_PATH = secure_link.PAIRING_KEY_PATH

# Quality preset -> CBR bitrate handed to the encoder.
QUALITY = {"minimum": "500K", "very_low": "750K", "low": "1M", "low_plus": "1.5M", "medium_low": "2M", "medium": "3M", "medium_high": "4M", "high": "6M", "very_high": "8M", "ultra": "12M", "extreme": "16M", "maximum": "20M"}

# Android USB tethering (RNDIS/NCM) is the wired transport: it needs NO USB
# debugging. The phone becomes a USB network gadget, runs a DHCP server, and
# hands the PC an address on this subnet.
USB_TETHER_PREFIX = "192.168.42."

# None = fit to device: the monitor takes the size of the phone watching it
# (tandemd --fit-device, device_fit.py).
RES_PRESETS = [
    ("Fit to device", None),
    ("1280x720", (1280, 720)),
    ("1920x1080", (1920, 1080)),
    ("2560x1440", (2560, 1440)),
    ("3840x2160", (3840, 2160)),
]


@dataclass
class Config:
    backend: str = "auto"          # auto or a name in backends.NAMES
    output: str = "EXT-1"
    side: str = "left"            # right / left / up / down
    width: int = 1280
    height: int = 720
    # Size the monitor to the phone or tablet watching it (no black bars).
    # width x height is then only the size before the first phone connects.
    fit_device: bool = False
    fps: int = 30
    scale: float = 1.0             # desktop scale of the virtual monitor
    quality: str = "low"          # low / medium / high / ultra
    # "auto" (the best one that works) or one of encoder_choices() to try
    # first. Either way the backend falls back to another encoder if that
    # one can't start.
    encoder: str = "auto"
    codec: str = "h264"            # the app decodes h264
    gop: int = 30                  # keyframe interval (frames)
    transport: str = "wifi"         # usb / wifi (preferred address in the QR)
    port: int = 5000
    va_device: str = "/dev/dri/renderD128"
    touch: bool = True             # let paired phones control the monitor

    def bitrate(self) -> str:
        return QUALITY.get(self.quality, "12M")

    def resolved_backend(self):
        return backends.detect() if self.backend == "auto" else self.backend

    def encoder_choices(self) -> list:
        """What the Encoder setting can be for this config's backend: "auto",
        then the encoders that backend can be asked for. A saved choice
        another backend doesn't know is kept too, so switching the backend
        back and forth doesn't lose it (that backend logs it and uses auto).
        """
        module = backends.module(self.resolved_backend())
        choices = ["auto"] + list(module.encoder_choices() if module else ())
        if self.encoder not in choices:
            choices.append(self.encoder)
        return choices

    def tandemd_args(self) -> list:
        """Build the explicit CLI for tandemd.py from this config."""
        return [
            "--backend", self.resolved_backend() or "auto",
            "--output", self.output,
            "--width", str(self.width),
            "--height", str(self.height),
            "--fps", str(self.fps),
            "--scale", str(self.scale),
            "--bitrate", self.bitrate(),
            "--codec", self.codec,
            "--side", self.side,
            "--gop", str(self.gop),
            "--device", self.va_device,
            "--port", str(self.port),
            "--quality", self.quality,
            "--encoder", self.encoder,
            "--pairing-key-file", PAIRING_KEY_PATH,
        ] + ([] if self.touch else ["--no-touch"]) \
          + (["--fit-device"] if self.fit_device else [])


# --------------------------------------------------------------------------- #
# Persistence
# --------------------------------------------------------------------------- #

def home_relative(path: str) -> str:
    """`path` with the home directory written as ~ (for showing it)."""
    home = os.path.expanduser("~")
    return "~" + path[len(home):] if path.startswith(home + os.sep) else path


def open_daemon_log(new_session: bool):
    """DAEMON_LOG_PATH opened for appending (line buffered), or None if it
    can't be written. `new_session` first moves the previous session's log
    to DAEMON_LOG_PATH + ".1", so the file holds this session only."""
    try:
        os.makedirs(STATE_DIR, exist_ok=True)
        if new_session and os.path.exists(DAEMON_LOG_PATH):
            os.replace(DAEMON_LOG_PATH, DAEMON_LOG_PATH + ".1")
        return open(DAEMON_LOG_PATH, "a", buffering=1, encoding="utf-8")
    except OSError:
        return None


def load_config() -> Config:
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH) as f:
                data = json.load(f)
            fields = Config.__dataclass_fields__
            return Config(**{k: v for k, v in data.items() if k in fields})
        except Exception:
            pass
    return Config()


def save_config(cfg: Config) -> None:
    os.makedirs(CONFIG_DIR, exist_ok=True)
    with open(CONFIG_PATH, "w") as f:
        json.dump(asdict(cfg), f, indent=2)


# Settings advertised to the phone. Keys must match build_banner_payload() in
# tandemd.py; the daemon also reads side/scale from here on SIGHUP and moves
# the monitor live.
BANNER_PATH = os.path.join(CONFIG_DIR, "daemon-banner.json")


def banner_payload(cfg: Config) -> dict:
    return {
        "side": cfg.side,
        "width": cfg.width,
        "height": cfg.height,
        "fps": cfg.fps,
        "scale": cfg.scale,
        "quality": cfg.quality,
        "bitrate": cfg.bitrate(),
        "codec": cfg.codec,
        "gop": cfg.gop,
        "host": socket.gethostname(),
        "backend": cfg.resolved_backend() or "",
    }


def write_banner_file(cfg: Config, path: str = BANNER_PATH) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(banner_payload(cfg), f)
    os.replace(tmp, path)          # atomic: the daemon never reads half a file


# --------------------------------------------------------------------------- #
# Distro + dependencies
# --------------------------------------------------------------------------- #

def distro() -> str:
    """'arch' / 'debian' (Ubuntu, Mint, Pop…) / 'fedora' / 'opensuse'
    (Tumbleweed, Leap, Slowroll) / 'unknown'."""
    ids = ""
    try:
        with open("/etc/os-release") as f:
            for line in f:
                if line.startswith(("ID=", "ID_LIKE=")):
                    ids += " " + line.split("=", 1)[1].strip().strip('"').lower()
    except OSError:
        pass
    for key, name in (("arch", "arch"), ("fedora", "fedora"), ("rhel", "fedora"),
                      ("ubuntu", "debian"), ("debian", "debian"),
                      ("opensuse", "opensuse"), ("suse", "opensuse")):
        if key in ids.split():
            return name
    return "unknown"


INSTALL_CMD = {
    "arch": ["sudo", "pacman", "-S", "--needed"],
    "debian": ["sudo", "apt", "install", "-y"],
    "fedora": ["sudo", "dnf", "install", "-y"],
    "opensuse": ["sudo", "zypper", "install", "-y"],
}


def _bin(name):
    return lambda: shutil.which(name) is not None


def _gst(element):
    return lambda: bool(shutil.which("gst-inspect-1.0")
                        and gstreamer.gst_inspect(element))


def _va_encode_driver(any_gpu=False):
    """(VA driver name, {distro: package}) to encode with, or None.

    Only for Intel/AMD GPUs; NVIDIA uses NVENC from its driver. Hyprland
    encodes on the GPU it renders on (zero-copy), so by default only that
    one counts; GNOME and KDE (any_gpu) can encode on any GPU, so the first
    Intel/AMD one counts, also on a laptop whose desktop runs on NVIDIA.
    """
    cards = ([os.path.basename(c) for c in sorted(glob.glob(
                 "/sys/class/drm/card[0-9]*")) if "-" not in os.path.basename(c)]
             if any_gpu else [hypr_backend.compositor_card()])
    va = None
    for card in filter(None, cards):
        node = hypr_backend.render_node(card)
        va = hypr_backend.va_driver_for(node) if node else None
        if va:
            break
    pkgs = {"iHD": {"arch": "intel-media-driver",
                    "debian": "intel-media-va-driver",
                    "fedora": "libva-intel-media-driver",
                    "opensuse": "intel-media-driver"},
            "i965": {"arch": "libva-intel-driver", "debian": "i965-va-driver",
                     "fedora": "libva-intel-driver",
                     "opensuse": "intel-vaapi-driver"},
            "radeonsi": {"arch": "libva-mesa-driver",
                         "debian": "mesa-va-drivers",
                         "fedora": "mesa-va-drivers",
                         "opensuse": "Mesa-libva"}}.get(va)
    return (va, pkgs) if pkgs else None


def _hyprland_on_nvidia():
    card = hypr_backend.compositor_card()
    return bool(card) and hypr_backend.gpu_driver(card) == "nvidia"


def _xdph_installed():
    return any(os.path.exists(f"{d}/xdg-desktop-portal-hyprland")
               for d in ("/usr/lib", "/usr/libexec", "/usr/lib64"))


# Zero-copy capture when Hyprland renders on NVIDIA (backends/xdph.py). Without
# these it still works through wf-recorder, but Hyprland pays a copy per frame.
_NVIDIA_ZERO_COPY = [
    ("xdg-desktop-portal-hyprland", _xdph_installed,
     {"arch": "xdg-desktop-portal-hyprland",
      "debian": "xdg-desktop-portal-hyprland",
      "fedora": "xdg-desktop-portal-hyprland",
      "opensuse": "xdg-desktop-portal-hyprland"}, False,
     "NVIDIA: hands frames over on the GPU (no main-screen stutter)"),
    ("python gi", lambda: importlib.util.find_spec("gi") is not None,
     {"arch": "python-gobject", "debian": "python3-gi",
      "fedora": "python3-gobject",
      "opensuse": "python3-gobject"}, False, "NVIDIA: talks to the portal"),
    ("pipewiresrc", _gst("pipewiresrc"),
     {"arch": "gst-plugin-pipewire", "debian": "gstreamer1.0-pipewire",
      "fedora": "pipewire-gstreamer",
      "opensuse": "gstreamer-plugin-pipewire"}, False, "NVIDIA: reads the portal stream"),
    ("glupload", _gst("glupload"),
     {"arch": "gst-plugins-base", "debian": "gstreamer1.0-gl",
      "fedora": "gstreamer1-plugins-base",
      "opensuse": "gstreamer-plugins-base"}, False,
     "NVIDIA: imports frames into the GPU colour converter"),
    ("nvh264enc", _gst("nvh264enc"),
     {"arch": "gst-plugins-bad", "debian": "gstreamer1.0-plugins-bad",
      "fedora": "gstreamer1-plugins-bad-free",
      "opensuse": "gstreamer-plugins-bad"}, False,
     "NVIDIA: NVENC encoder for GPU frames"),
]


def _va_driver_present(name):
    return lambda: hypr_backend.va_installed(name)


def _any_h264_encoder():
    return bool(shutil.which("gst-inspect-1.0") and gstreamer.pick_encoder())


def _python_gi(purpose, required=True):
    return ("python gi", lambda: importlib.util.find_spec("gi") is not None,
            {"arch": "python-gobject", "debian": "python3-gi",
             "fedora": "python3-gobject",
             "opensuse": "python3-gobject"}, required, purpose)


# What every PipeWire backend needs to encode its virtual monitor with
# gst-launch (backends/gstreamer.py): the launcher, then the elements.
_GST_LAUNCH_ROW = (
    "gst-launch-1.0", _bin("gst-launch-1.0"),
    {"arch": "gstreamer", "debian": "gstreamer1.0-tools",
     "fedora": "gstreamer1",
     "opensuse": "gstreamer-utils"}, True, "runs the capture/encode pipeline")
_GSTREAMER_ELEMENT_ROWS = [
    ("pipewiresrc", _gst("pipewiresrc"),
     {"arch": "gst-plugin-pipewire", "debian": "gstreamer1.0-pipewire",
      "fedora": "pipewire-gstreamer",
      "opensuse": "gstreamer-plugin-pipewire"}, True, "reads the virtual monitor"),
    ("videoconvert", _gst("videoconvert"),
     {"arch": "gst-plugins-base", "debian": "gstreamer1.0-plugins-base",
      "fedora": "gstreamer1-plugins-base",
      "opensuse": "gstreamer-plugins-base"}, True, "pixel format conversion"),
    ("h264parse", _gst("h264parse"),
     {"arch": "gst-plugins-bad", "debian": "gstreamer1.0-plugins-bad",
      "fedora": "gstreamer1-plugins-bad-free",
      "opensuse": "gstreamer-plugins-bad"}, True,
     "H.264 framing (+ VA-API encoders)"),
    ("H.264 encoder", _any_h264_encoder,
     {"arch": "gst-plugins-ugly", "debian": "gstreamer1.0-plugins-ugly",
      "fedora": "gstreamer1-plugin-openh264",
      "opensuse": "gstreamer-plugins-bad"}, True,
     "x264 / openh264 (VA-API used automatically if present)"),
]
_GSTREAMER_PIPELINE_ROWS = [_GST_LAUNCH_ROW] + _GSTREAMER_ELEMENT_ROWS


def _gst_software_encoder():
    return bool(shutil.which("gst-inspect-1.0")
                and (gstreamer.gst_inspect("x264enc")
                     or gstreamer.gst_inspect("openh264enc")))


# The GPU encoder can be missing, refuse the session, or (on some drivers)
# misbehave; a CPU encoder is what keeps the phone streaming then. The
# "H.264 encoder" row above is satisfied by a GPU encoder alone, so this one
# makes sure the fallback is there too.
_GST_SOFTWARE_ENCODER_ROW = (
    "CPU encoder (fallback)", _gst_software_encoder,
    {"arch": "gst-plugins-ugly", "debian": "gstreamer1.0-plugins-ugly",
     "fedora": "gstreamer1-plugin-openh264",
     "opensuse": "gstreamer-plugins-bad"}, False,
    "x264 / OpenH264: keeps streaming if the GPU encoder can't")


def _va_driver_rows(any_gpu=True):
    """The VA-API driver row for an AMD or Intel GPU, for every desktop:
    hardware H.264 encoding, without which the CPU encodes. any_gpu: see
    _va_encode_driver (False for Hyprland on AMD/Intel, which encodes on
    the GPU it renders on; True on NVIDIA, where the iGPU's VA-API is a
    fallback through xdph + GStreamer)."""
    va = _va_encode_driver(any_gpu)
    if not va:
        return []
    purpose = "hardware H.264 encode on Intel/AMD (else the CPU encodes)"
    if va[0] == "radeonsi" and distro() == "fedora":
        purpose += ("; Fedora's driver can't encode H.264: install "
                    "mesa-va-drivers-freeworld from RPM Fusion")
    elif va[0] == "radeonsi" and distro() == "opensuse":
        purpose += ("; openSUSE's driver can't encode H.264: install "
                    "Mesa-libva from Packman")
    return [("VA-API driver", _va_driver_present(va[0]), va[1], False, purpose)]


def _nvenc_rows():
    """NVENC through GStreamer for GNOME and KDE on an NVIDIA GPU."""
    if "nvidia" not in gstreamer.gpu_kernel_drivers():
        return []
    return [("NVENC (GStreamer)", _gst("nvh264enc"),
             {"arch": "gst-plugins-bad", "debian": "gstreamer1.0-plugins-bad",
              "fedora": "gstreamer1-plugins-bad-free",
              "opensuse": "gstreamer-plugins-bad"}, False,
             "hardware H.264 encode on NVIDIA (else the CPU encodes)")]


def _gst_va_encoder():
    return bool(shutil.which("gst-inspect-1.0") and any(
        gstreamer.gst_inspect(e) for e in ("vah264enc", "vah264lpenc")))


def _gst_va_rows():
    """GStreamer's VA-API encoders (vah264enc) for an AMD or Intel GPU: what
    GNOME and KDE encode with, and Hyprland on a hybrid laptop (Hyprland
    renders on NVIDIA, and wf-recorder can't hand frames to the AMD/Intel
    GPU with FFmpeg 8+, so its VA-API goes through xdph + GStreamer). Arch
    packages them apart from gst-plugins-bad, and nothing pulls them in."""
    if not _va_encode_driver(any_gpu=True):
        return []
    return [("VA-API (GStreamer)", _gst_va_encoder,
             {"arch": "gst-plugin-va", "debian": "gstreamer1.0-plugins-bad",
              "fedora": "gstreamer1-plugins-bad-free",
              "opensuse": "gstreamer-plugins-bad"}, False,
             "GStreamer's VA-API H.264 encoder for Intel/AMD")]


def _kscreen_doctor_debian_package():
    """The Debian / Ubuntu package with kscreen-doctor: libkscreen-bin for
    Plasma 6 (Debian 13, Ubuntu 25.04 and later), libkf5screen-bin for
    Plasma 5.27 (Ubuntu 24.04). Picked by which libkscreen is installed,
    since Plasma itself depends on it."""
    if (glob.glob("/usr/lib/*/libKF5Screen.so.*")
            and not glob.glob("/usr/lib/*/libKF6Screen.so.*")):
        return "libkf5screen-bin"
    return "libkscreen-bin"


def _kwin_helper_tool(tool):
    """Check for one tool that builds tandem-kwin-helper. Also passes when
    the helper is already built from the current sources: then nothing
    needs compiling."""
    return lambda: (kwin_helper.is_current()
                    or kwin_helper.has_build_tool(tool))


# KDE: the KWin helper is compiled on first use (backends/kwin_helper.py).
_KWIN_HELPER_BUILD_ROWS = [
    ("C compiler", _kwin_helper_tool("cc"),
     {"arch": "gcc", "debian": "gcc", "fedora": "gcc",
                                      "opensuse": "gcc"}, True,
     "builds the KWin helper (once, and after updates)"),
    ("pkg-config", _kwin_helper_tool("pkg-config"),
     {"arch": "pkgconf", "debian": "pkgconf", "fedora": "pkgconf-pkg-config",
                                              "opensuse": "pkgconf-pkg-config"},
     True, "finds libwayland-client for the KWin helper build"),
    ("wayland-scanner", _kwin_helper_tool("wayland-scanner"),
     {"arch": "wayland", "debian": "libwayland-bin", "fedora": "wayland-devel",
                                                     "opensuse": "wayland-devel"},
     True, "generates the KWin helper's Wayland protocol code"),
    ("wayland-client headers", _kwin_helper_tool("wayland-client"),
     {"arch": "wayland", "debian": "libwayland-dev", "fedora": "wayland-devel",
                                                     "opensuse": "wayland-devel"},
     True, "libwayland-client for the KWin helper build"),
]

# (label, check, {distro: package}, required, purpose)
DEPS = {
    "hyprland": [
        ("hyprctl", _bin("hyprctl"), {"arch": "hyprland", "opensuse": "hyprland"}, True,
         "Hyprland compositor (must be running)"),
        ("wf-recorder", _bin("wf-recorder"),
         {"arch": "wf-recorder", "debian": "wf-recorder", "fedora": "wf-recorder",
                                                          "opensuse": "wf-recorder"},
         True, "headless capture + VA-API H.264 encode"),
        ("vainfo", _bin("vainfo"),
         {"arch": "libva-utils", "debian": "vainfo", "fedora": "libva-utils",
                                                     "opensuse": "libva-utils"},
         False, "VA-API capability detection"),
    ] + _va_driver_rows(any_gpu=_hyprland_on_nvidia())
      + (_NVIDIA_ZERO_COPY + _gst_va_rows() if _hyprland_on_nvidia() else []),
    "gnome": [_GST_LAUNCH_ROW, _python_gi("talks to Mutter over D-Bus")]
             + _GSTREAMER_ELEMENT_ROWS + [_GST_SOFTWARE_ENCODER_ROW]
             + _va_driver_rows() + _gst_va_rows() + _nvenc_rows(),
    "kde": [("kscreen-doctor", _bin("kscreen-doctor"),
             {"arch": "libkscreen", "debian": _kscreen_doctor_debian_package(),
              "fedora": "libkscreen",
              "opensuse": "libkscreen6-plugin"}, True,
             "places and scales the phone's monitor")]
           + _KWIN_HELPER_BUILD_ROWS + _GSTREAMER_PIPELINE_ROWS
           + [_GST_SOFTWARE_ENCODER_ROW] + _va_driver_rows() + _gst_va_rows()
           + _nvenc_rows(),
    "common": [
        ("openssl", _bin("openssl"),
         {"arch": "openssl", "debian": "openssl", "fedora": "openssl",
                                                  "opensuse": "openssl"}, True,
         "creates the certificate that encrypts the stream"),
        ("adb", _bin("adb"),
         {"arch": "android-tools", "debian": "adb", "fedora": "android-tools",
                                                    "opensuse": "android-tools"},
         False, "phone size auto-match (needs USB debugging)"),
    ],
}


def system_python() -> bool:
    """True when running under the distro's /usr/bin/python3 — the interpreter
    the Python packages above (PyGObject) are installed into. False under
    conda / pyenv / a venv, where they stay "missing" however often they're
    installed; the `tandem` launcher (python.sh) always picks the system one."""
    try:
        return (os.path.samefile(sys.executable, "/usr/bin/python3")
                and sys.prefix == sys.base_prefix)   # not a venv
    except OSError:
        return True   # no /usr/bin/python3: nothing better to point at


def check_dependencies(backend=None) -> list:
    """[(label, package, purpose, required, present), ...] for this backend.

    A distro without a package name of its own gets the first one listed.
    """
    d = distro()
    rows = []
    for label, check, pkgs, req, purpose in (DEPS.get(backend, [])
                                             + DEPS["common"]):
        try:
            present = bool(check())
        except Exception:
            present = False
        package = pkgs[d] if d in pkgs else next(iter(pkgs.values()))
        rows.append((label, package, purpose, req, present))
    return rows


def missing_packages(backend=None, required_only=False) -> list:
    """Packages to install for what's missing."""
    pkgs = []
    for _l, pkg, _p, req, present in check_dependencies(backend):
        if not present and (req or not required_only) and pkg not in pkgs:
            pkgs.append(pkg)
    return pkgs


def install_command(packages) -> list:
    base = INSTALL_CMD.get(distro())
    return base + packages if base else None


# --------------------------------------------------------------------------- #
# Detection
# --------------------------------------------------------------------------- #

def primary_monitor_desc(backend) -> str:
    """One-line description of the main display, for the hardware screen."""
    hooks = backends.module(backend)
    description = None
    if hooks:
        try:
            description = hooks.describe_primary_monitor()
        except Exception:
            description = None
    return description or "(none found)"


def remove_virtual_output(cfg: Config) -> None:
    """Remove a virtual monitor the daemon left behind.

    The TUI launches the daemon with --keep-output, so on Hyprland the
    headless output survives a restart and this removes it (windows moved to
    the main monitor first). Where the monitor dies with the daemon (GNOME,
    KDE) the backend's hook does nothing.
    """
    hooks = backends.module(cfg.resolved_backend())
    if hooks:
        try:
            hooks.remove_leftover_output(cfg.output)
        except Exception:
            pass


def detect_va_device() -> str:
    """Find a render node that advertises H.264 VA-API *encode*."""
    if not shutil.which("vainfo"):
        return "/dev/dri/renderD128"
    for node in sorted(glob.glob("/dev/dri/renderD*")):
        try:
            r = subprocess.run(["vainfo", "--display", "drm", "--device", node],
                               capture_output=True, text=True, timeout=5)
            if "VAEntrypointEncSlice" in r.stdout and "VAProfileH264" in r.stdout:
                return node
        except Exception:
            continue
    return "/dev/dri/renderD128"


def adb_device_present() -> bool:
    if not shutil.which("adb"):
        return False
    try:
        r = subprocess.run(["adb", "devices"], capture_output=True,
                           text=True, timeout=5)
        return any(l.strip().endswith("device")
                   for l in r.stdout.splitlines()[1:])
    except Exception:
        return False


def adb_status() -> str:
    """'missing' (no adb), 'none' (nothing plugged in / debugging off),
    'unauthorized' (phone hasn't accepted this PC's key yet) or 'ok'."""
    if not shutil.which("adb"):
        return "missing"
    try:
        r = subprocess.run(["adb", "devices"], capture_output=True,
                           text=True, timeout=5)
    except Exception:
        return "none"
    states = [l.split()[-1] for l in r.stdout.splitlines()[1:] if l.strip()]
    if "device" in states:
        return "ok"
    return "unauthorized" if "unauthorized" in states else "none"


def _read(path):
    try:
        with open(path) as f:
            return f.read()
    except OSError:
        return None


def _active(unit):
    try:
        return subprocess.run(["systemctl", "is-active", "--quiet", unit],
                              timeout=5).returncode == 0
    except Exception:
        return False


def _port_in_ranges(port, items):
    """True if `port`/tcp is covered by firewalld-style '5000/tcp' or
    '1025-65535/tcp' entries."""
    for it in items:
        rng, _, proto = it.partition("/")
        if proto and proto != "tcp":
            continue
        lo, _, hi = rng.partition("-")
        try:
            if int(lo) <= port <= int(hi or lo):
                return True
        except ValueError:
            pass
    return False


# firewalld guards its D-Bus API with polkit and always lets polkit ask for a
# password. Fedora lets a desktop session read the firewall freely; openSUSE
# (and anyone with stricter rules) asks for the admin password on every
# query, which would pop up a dialog each time the TUI starts and every few
# seconds in the live view (issue #14). So: ask polkit first with pkcheck,
# which never prompts, and only query firewalld when no password is needed.
# Otherwise read the zone files, which are world-readable on every distro.
FIREWALLD_READ_ACTIONS = ("org.fedoraproject.FirewallD1.info",         # default zone
                          "org.fedoraproject.FirewallD1.config.info")  # its ports
FIREWALLD_DIRS = ("/etc/firewalld", "/usr/lib/firewalld")


def polkit_allows_silently(action: str) -> bool:
    """True if polkit lets this process do `action` without asking for a
    password. pkcheck without --allow-user-interaction never shows a dialog;
    exit code 0 means authorized."""
    if not shutil.which("pkcheck"):
        return False
    try:
        return subprocess.run(
            ["pkcheck", "--action-id", action, "--process", str(os.getpid())],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=5).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _firewalld_fix(port):
    return ["sudo", "sh", "-c",
            f"firewall-cmd --add-port={port}/tcp && "
            f"firewall-cmd --permanent --add-port={port}/tcp"]


def _firewalld_check(port):
    """firewalld is running: is `port` open in the default zone?"""
    fix = _firewalld_fix(port)
    if all(polkit_allows_silently(a) for a in FIREWALLD_READ_ACTIONS):
        try:
            r = subprocess.run(["firewall-cmd", "--list-ports"],
                               capture_output=True, text=True, timeout=5)
        except (OSError, subprocess.SubprocessError):
            r = None
        if r is not None and r.returncode == 0:
            if _port_in_ranges(port, r.stdout.split()):
                return None     # e.g. Fedora Workstation opens 1025-65535
            return {"name": "firewalld", "blocked": True, "fix": fix}
    if _firewalld_zone_allows(port, FIREWALLD_DIRS):
        return None
    # The saved zone doesn't open the port (or couldn't be read). A port
    # opened only until reboot doesn't show there, so: "may block".
    return {"name": "firewalld", "blocked": None, "fix": fix}


def _firewalld_zone_allows(port, dirs):
    """True if firewalld's saved default zone opens `port`/tcp or accepts
    everything (the trusted zone). Reads the config files, no D-Bus."""
    zone = "public"
    for d in dirs:
        m = re.search(r"^\s*DefaultZone\s*=\s*(\S+)",
                      _read(f"{d}/firewalld.conf") or "", re.M)
        if m:
            zone = m.group(1)
            break
    for d in dirs:
        xml = _read(f"{d}/zones/{zone}.xml")
        if xml is None:
            continue
        if re.search(r'<zone[^>]*\btarget="ACCEPT"', xml):
            return True
        ports = [f"{m.group(2)}/{m.group(1)}" for m in re.finditer(
                     r'<port\s+protocol="(\w+)"\s+port="([\d-]+)"', xml)]
        ports += [f"{m.group(1)}/{m.group(2)}" for m in re.finditer(
                      r'<port\s+port="([\d-]+)"\s+protocol="(\w+)"', xml)]
        return _port_in_ranges(port, ports)   # /etc overrides /usr/lib
    return False


def firewall_check(port: int):
    """A host firewall that may stop the phone reaching `port` over Wi-Fi /
    USB tethering, or None. Works without root and never asks for a password
    (reads configs; asks firewalld only where polkit allows that silently).
    Returns {"name", "blocked": True|None (unknown), "fix": argv to open the
    port (run with sudo)}. adb (127.0.0.1) is never
    affected: firewalls accept loopback."""
    conf = _read("/etc/ufw/ufw.conf") or ""
    if re.search(r"^\s*ENABLED\s*=\s*yes", conf, re.M):
        rules = _read("/etc/ufw/user.rules")
        if rules is not None and re.search(rf"--dport {port}\b.*ACCEPT", rules):
            return None
        return {"name": "ufw", "blocked": True if rules is not None else None,
                "fix": ["sudo", "ufw", "allow", f"{port}/tcp"]}
    if shutil.which("firewall-cmd") and _active("firewalld"):
        return _firewalld_check(port)
    rule = f"tcp dport {port} accept"
    if _active("nftables"):
        conf = _read("/etc/nftables.conf") or ""
        if "policy drop" in conf and not re.search(rf"dport\s+{{?[^}}]*\b{port}\b", conf):
            return {"name": "nftables", "blocked": True,
                    "fix": ["sudo", "nft", "insert", "rule", "inet", "filter",
                            "input"] + rule.split()}
    for unit, path in (("iptables", "/etc/iptables/iptables.rules"),
                       ("netfilter-persistent", "/etc/iptables/rules.v4")):
        if _active(unit):
            conf = _read(path) or ""
            if re.search(r":INPUT (DROP|REJECT)|-P INPUT (DROP|REJECT)", conf) \
                    and f"--dport {port}" not in conf:
                return {"name": "iptables", "blocked": True,
                        "fix": ["sudo", "iptables", "-I", "INPUT", "-p", "tcp",
                                "--dport", str(port), "-j", "ACCEPT"]}
    return None


# --------------------------------------------------------------------------- #
# Port selection: never fight another program for the port
# --------------------------------------------------------------------------- #

PORT_SEARCH = 50          # how far past the configured port to look


def port_free(port: int) -> bool:
    """True if the daemon could listen on `port` on every interface right now.

    Binds like tandemd's listener: dual-stack [::] (IPv4 + IPv6) when the
    kernel has IPv6, else 0.0.0.0, with SO_REUSEADDR. So a program on only
    127.0.0.1 (Flask's default) or only [::1] counts as taking the port.
    """
    attempts = []
    if socket.has_ipv6:
        attempts.append((socket.AF_INET6, "::"))
    attempts.append((socket.AF_INET, "0.0.0.0"))
    for family, host in attempts:
        try:
            s = socket.socket(family, socket.SOCK_STREAM)
        except OSError:
            continue                    # IPv6 disabled: try the IPv4 bind
        try:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if family == socket.AF_INET6:
                s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
            s.bind((host, port))
            return True
        except OSError:
            return False
        finally:
            s.close()
    return False


def port_owner(port: int):
    """(pid, argv) of the process listening on TCP `port`, or (None, []).

    `ss -p` only names processes of the current user (without root), which
    covers the usual case: another of your own programs on the port.
    """
    try:
        out = subprocess.run(["ss", "-ltnpH", f"sport = :{port}"],
                             capture_output=True, text=True, timeout=3).stdout
    except (OSError, subprocess.SubprocessError):
        return None, []
    m = re.search(r"pid=(\d+)", out)
    if not m:
        return None, []
    pid = int(m.group(1))
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            argv = [a.decode("utf-8", "replace")
                    for a in f.read().split(b"\x00") if a]
    except OSError:
        argv = []
    return pid, argv


def tandemd_running() -> bool:
    """True if a Tandem daemon of this user is running (same test as
    tandemd.kill_stale: a python process whose argv ends in tandemd.py)."""
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            if os.stat(f"/proc/{entry}").st_uid != os.getuid():
                continue                # another user's: we can't stop it
            with open(f"/proc/{entry}/cmdline", "rb") as f:
                args = [a.decode("utf-8", "replace")
                        for a in f.read().split(b"\x00") if a]
        except OSError:
            continue
        if (any(a.endswith("tandemd.py") for a in args)
                and any("python" in a for a in args)):
            return True
    return False


def describe_process(pid, argv) -> str:
    """'python app.py (pid 123, in ~/project)' for messages."""
    if pid is None:
        return "another program"
    name = " ".join([os.path.basename(argv[0])] + argv[1:3]) if argv else "?"
    try:
        cwd = os.readlink(f"/proc/{pid}/cwd").replace(os.path.expanduser("~"),
                                                      "~", 1)
        return f"{name} (pid {pid}, in {cwd})"
    except OSError:
        return f"{name} (pid {pid})"


def choose_port(cfg: Config) -> str:
    """Make sure the daemon can listen on cfg.port; returns a note or "".

    A leftover Tandem daemon on the port is fine: the new daemon stops it
    (tandemd.kill_stale). Any other program keeps its port, and Tandem moves to
    the next free one instead. The new port is saved, so the QR code stays the
    same from then on and phones only rescan once.
    """
    if port_free(cfg.port):
        return ""
    pid, argv = port_owner(cfg.port)
    if any(a.endswith("tandemd.py") for a in argv):
        return ""
    if pid is None and tandemd_running():
        # `ss` is missing or couldn't name the owner, but one of our daemons
        # is running: almost certainly the holder, and the new daemon stops
        # it. Moving the port would break every paired phone for nothing.
        return ""
    owner = describe_process(pid, argv)
    for port in range(cfg.port + 1, min(cfg.port + PORT_SEARCH, 65535) + 1):
        if port_free(port):
            old, cfg.port = cfg.port, port
            saved = load_config()         # persist the port, nothing else
            saved.port = port
            save_config(saved)
            return (f"port {old} is used by {owner}; Tandem now uses port "
                    f"{port} — rescan the QR code on the phone")
    return (f"port {cfg.port} is used by {owner} and no free port was found "
            "near it; pick another one in Configure → Port")


_adb_reverse_cache = {}


def adb_reverse(port: int) -> bool:
    """Forward the phone's 127.0.0.1:port to ours over the USB cable via adb.

    Works whenever the phone is plugged in with USB debugging on, even when it
    is on mobile data and can't see the PC on Wi-Fi. Re-run at most every 10 s
    (it's cheap, but the TUI asks often); True if at least one phone has it.
    """
    now = time.time()
    hit = _adb_reverse_cache.get(port)
    if hit and now - hit[0] < 10:
        return hit[1]
    ok = False
    if shutil.which("adb"):
        try:
            r = subprocess.run(["adb", "devices"], capture_output=True,
                               text=True, timeout=5)
            serials = [l.split()[0] for l in r.stdout.splitlines()[1:]
                       if l.strip().endswith("device")]
            for sn in serials:
                rr = subprocess.run(["adb", "-s", sn, "reverse",
                                     f"tcp:{port}", f"tcp:{port}"],
                                    capture_output=True, timeout=5)
                ok = ok or rr.returncode == 0
        except Exception:
            ok = False
    _adb_reverse_cache[port] = (now, ok)
    return ok


def detect_phone_size(landscape: bool = True):
    """(w, h) of a USB phone's panel, oriented for the (landscape) app."""
    if not adb_device_present():
        return None
    try:
        r = subprocess.run(["adb", "shell", "wm", "size"],
                           capture_output=True, text=True, timeout=5)
        m = re.search(r"(\d+)x(\d+)", r.stdout)
        if not m:
            return None
        a, b = int(m.group(1)), int(m.group(2))
        w, h = (max(a, b), min(a, b)) if landscape else (min(a, b), max(a, b))
        return (w - w % 2, h - h % 2)   # encoders want even dimensions
    except Exception:
        return None


# Interfaces that are never a path to the phone (containers, VMs, VPN tunnels).
_VIRTUAL_IF = re.compile(r"^(docker|br-|veth|virbr|vboxnet|vmnet|tun|tap|wg|"
                         r"lxc|lxd|podman|cni|flannel|zt)")


def _ip_addrs():
    """[(ifname, ipv4), ...] for every up, non-loopback, non-virtual interface."""
    try:
        out = subprocess.run(["ip", "-j", "addr"], capture_output=True,
                             text=True, timeout=5).stdout
        links = json.loads(out)
    except Exception:
        return []
    res = []
    for link in links:
        name = link.get("ifname", "")
        if name == "lo" or _VIRTUAL_IF.match(name):
            continue
        if "UP" not in link.get("flags", []):
            continue
        for a in link.get("addr_info", []):
            if a.get("family") == "inet" and a.get("local"):
                res.append((name, a["local"]))
    return res


def lan_ip():
    try:
        r = subprocess.run(["ip", "route", "get", "1.1.1.1"],
                           capture_output=True, text=True, timeout=5)
        m = re.search(r"src (\d+\.\d+\.\d+\.\d+)", r.stdout)
        return m.group(1) if m else None
    except Exception:
        return None


# Kernel drivers of a phone's USB-tethering network gadget (Android RNDIS/NCM/
# ECM, iPhone).
TETHER_DRIVERS = ("rndis_host", "cdc_ncm", "cdc_ether", "cdc_eem", "ipheth")


def usb_tether_links():
    """[(ifname, ipv4 or None), ...] for phones tethering over USB right now.

    Matched by kernel driver, so it works whatever the interface is called
    (usb0, enp0s20f0u2, enx…) and whatever subnet the phone picked.
    """
    addrs = {}
    for name, ip in _ip_addrs():
        addrs.setdefault(name, ip)
    links = []
    for path in sorted(glob.glob("/sys/class/net/*")):
        name = os.path.basename(path)
        try:
            drv = os.path.basename(os.readlink(f"{path}/device/driver"))
        except OSError:
            continue
        if drv in TETHER_DRIVERS:
            links.append((name, addrs.get(name)))
    return links


def usb_tether_ip():
    """This PC's IPv4 on the USB-tether link, or None if no phone is tethered.

    By driver first (see usb_tether_links); failing that Android's classic
    192.168.42.0/24 subnet or a USB-gadget-looking interface name.
    """
    for _name, ip in usb_tether_links():
        if ip:
            return ip
    addrs = _ip_addrs()
    for _name, ip in addrs:
        if ip.startswith(USB_TETHER_PREFIX):
            return ip
    for name, ip in addrs:
        if name.startswith(("usb", "rndis", "ncm")) or re.search(r"u\d", name):
            return ip
    return None


TETHER_NETWORK = "/etc/systemd/network/90-tandem-usb-tether.network"


def tether_fix(ifname):
    """argv that gets `ifname` (a USB-tether link with no address) an IP from
    the phone's DHCP server, or None if we don't know how on this system.

    GNOME/KDE run NetworkManager, which does this by itself; minimal setups
    (Hyprland with iwd or systemd-networkd only) leave the link unconfigured.
    """
    if shutil.which("nmcli") and _active("NetworkManager"):
        return ["nmcli", "device", "connect", ifname]
    if _active("systemd-networkd") and shutil.which("networkctl"):
        # Persistent: every future tether link gets DHCP too.
        unit = ("[Match]\nDriver=" + " ".join(TETHER_DRIVERS) +
                "\n\n[Network]\nDHCP=ipv4\n")
        return ["sudo", "sh", "-c",
                f"printf '{unit}' > {TETHER_NETWORK} && networkctl reload "
                f"&& networkctl reconfigure {ifname}"]
    for tool, args in (("dhcpcd", ["-1"]), ("dhclient", ["-1"]),
                       ("udhcpc", ["-n", "-q", "-i"])):
        if shutil.which(tool):
            return ["sudo", "sh", "-c", f"ip link set {ifname} up && "
                    + " ".join([tool] + args + [ifname])]
    return None


def usb_state(port: int):
    """(summary, level, fix argv or None) for the wired paths, level being
    'ok' / 'action' / 'hint'. Either path works on its own: USB tethering
    (no developer options) or USB debugging (adb reverse)."""
    if adb_reverse(port):
        return "ready via USB debugging (127.0.0.1)", "ok", None
    links = usb_tether_links()
    ip = next((ip for _n, ip in links if ip), None) or usb_tether_ip()
    if ip:
        return f"USB tethering ready ({ip})", "ok", None
    if links:
        name = links[0][0]
        fix = tether_fix(name)
        return (("tethering on but no IP yet — press u", "action", fix)
                if fix else (f"tethering on but {name} has no IP (no DHCP "
                             "client)", "action", None))
    if adb_status() == "unauthorized":
        return "tap 'Allow USB debugging' on the phone", "action", None
    return "turn on USB tethering (or USB debugging)", "hint", None


def candidate_ips(cfg: Config) -> list:
    """Every address the phone might reach us on, preferred transport first."""
    tether, lan = usb_tether_ip(), lan_ip()
    adb = "127.0.0.1" if adb_reverse(cfg.port) else None
    first = ([adb, tether, lan] if cfg.transport == "usb"
             else [lan, tether, adb])
    ips = []
    for ip in first + [ip for _n, ip in _ip_addrs()]:
        if ip and ip not in ips:
            ips.append(ip)
    return ips[:5]


def connect_uri(cfg: Config) -> str:
    """What the pairing QR encodes. The app tries every host in parallel and
    keeps the first that answers, so USB and Wi-Fi both just work:

        tandem://c?h=192.168.42.129,10.0.0.5&p=5000&n=archbox&k=<key>&f=<fp>&v=2

    `k` is the pairing key: the phone proves it knows it before the computer
    sends anything (see secure_link.py). `f` is the SHA-256 fingerprint of this
    computer's TLS certificate, so the phone can tell it's talking to *this*
    computer. Creates the key and the certificate on first use.
    """
    hosts = ",".join(candidate_ips(cfg)) or "0.0.0.0"
    name = quote(socket.gethostname()[:24], safe="")
    return (f"tandem://c?h={hosts}&p={cfg.port}&n={name}"
            f"&k={pairing_key()}&f={certificate_fingerprint()}"
            f"&v={secure_link.PROTOCOL_VERSION}")


# --------------------------------------------------------------------------- #
# Pairing
# --------------------------------------------------------------------------- #

def pairing_key() -> str:
    """This computer's pairing key, created on first use (mode 0600)."""
    return secure_link.ensure_pairing_key(PAIRING_KEY_PATH)


def pairing_code() -> str:
    """The pairing key as shown for typing it in: 'xxxxx-xxxxx-xxxxx-xxxxx'."""
    return secure_link.display_key(pairing_key())


def certificate_fingerprint() -> str:
    """base64url SHA-256 of the TLS certificate (created on first use)."""
    cert, _key = secure_link.ensure_certificate()
    return secure_link.b64url(secure_link.certificate_fingerprint(cert))


def reset_pairing_key() -> str:
    """Forget every paired phone: each must scan the new QR code to connect."""
    return secure_link.reset_pairing_key(PAIRING_KEY_PATH)


# --------------------------------------------------------------------------- #
# Touch input
# --------------------------------------------------------------------------- #

def touch_setup_check(cfg: Config):
    """What stops touch input from working on this computer, or None.

    Returns {"problem": text, "fix": argv or None}, as the backend's
    touch_setup_problem() hook reports it. Hyprland needs a one-time udev
    rule for its uinput device (the fix runs with sudo). GNOME and KDE
    inject touches through the compositor's own API and need nothing.
    Callers show the fix as given and must not assume it uses sudo.
    """
    if not cfg.touch:
        return None
    hooks = backends.module(cfg.resolved_backend())
    if not hooks:
        return None
    try:
        return hooks.touch_setup_problem()
    except Exception:
        return None
