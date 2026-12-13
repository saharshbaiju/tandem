#!/usr/bin/env python3
"""
tui.py - terminal UI for Tandem (Hyprland, GNOME or KDE Plasma, on Arch,
Fedora, Debian / Ubuntu and their derivatives).

A self-contained curses app (no third-party deps) that:
  * checks/installs required packages for your distro + desktop on first run,
  * detects your monitors, GPU encoder and any USB phone,
  * lets you configure side / resolution / fps / quality / transport,
  * launches the streaming daemon and shows a pairing QR code the phone app
    scans — no typing IP addresses.

Run:  python3 tui.py     (or tandem)
"""

import copy
import curses
import os
import re
import shutil
import signal
import subprocess
import sys
import textwrap
import threading
import time
from collections import deque

import about
import update_check
import backends
import core
import qr
from backends import gstreamer

HERE = os.path.dirname(os.path.abspath(__file__))
DAEMON = os.path.join(HERE, "tandemd.py")

TITLE = " Tandem "


# --------------------------------------------------------------------------- #
# small curses helpers
# --------------------------------------------------------------------------- #

def init_colors():
    curses.start_color()
    curses.use_default_colors()
    curses.init_pair(1, curses.COLOR_CYAN, -1)     # title / accents
    curses.init_pair(2, curses.COLOR_BLACK, curses.COLOR_CYAN)  # selection
    curses.init_pair(3, curses.COLOR_GREEN, -1)    # ok
    curses.init_pair(4, curses.COLOR_RED, -1)      # missing / stop
    curses.init_pair(5, curses.COLOR_YELLOW, -1)   # hints
    # QR code: dark glyphs on a light field, whatever the terminal theme is.
    curses.init_pair(6, curses.COLOR_BLACK, curses.COLOR_WHITE)


def addstr(win, y, x, text, attr=0):
    h, w = win.getmaxyx()
    if 0 <= y < h:
        win.addnstr(y, x, text, max(0, w - x - 1), attr)


def header(win):
    win.erase()
    addstr(win, 0, 0, TITLE, curses.color_pair(1) | curses.A_BOLD)
    h, w = win.getmaxyx()
    addstr(win, 1, 0, "─" * (w - 1), curses.color_pair(1))


def footer(win, text):
    h, w = win.getmaxyx()
    addstr(win, h - 1, 0, " " + text, curses.color_pair(5))


def show_busy(win, text):
    """Draw a one-line 'working…' screen for a blocking step."""
    header(win)
    addstr(win, 3, 2, text, curses.color_pair(5) | curses.A_BOLD)
    win.refresh()


def run_shell(win, cmd, prompt="press Enter to return"):
    """Drop out of curses, run an interactive command, come back."""
    curses.def_prog_mode()
    curses.endwin()
    print("\n$ " + " ".join(cmd) + "\n", flush=True)
    rc = 1
    try:
        rc = subprocess.run(cmd).returncode
    except Exception as e:
        print(f"error: {e}")
    input(f"\n{prompt} ")
    curses.reset_prog_mode()
    win.refresh()
    return rc


# --------------------------------------------------------------------------- #
# persistent streaming daemon controller
# --------------------------------------------------------------------------- #

# Config keys that change the capture/encode pipeline: changing any of these
# needs the daemon restarted. side/scale are applied live by the daemon itself
# (SIGUSR1 -> backend.apply_live); transport only changes the QR's host order.
RESTART_KEYS = ("backend", "output", "width", "height", "fit_device", "fps",
                "quality", "encoder", "codec", "gop", "port", "touch")
LIVE_KEYS = ("side", "scale")
# The daemon's lines saying the monitor's size changed (device_fit.py).
MONITOR_SIZE_LINE = re.compile(r"(?:virtual monitor is now|starting at the "
                               r"last device's size) (\d+)x(\d+)")
# The daemon's line saying the phones agreed on a frame rate (frame_rate.py):
# "stream fps is now 45 (max 60; 192.168.1.5's display ...)", or
# "stream fps is now 60 (the maximum)" once nothing limits it.
STREAM_FPS_LINE = re.compile(r"stream fps is now (\d+) "
                             r"\((?:max \d+; (.*)|the maximum)\)")
# Daemon log lines kept for the live view (all of them go to the log file).
LOG_LINES_KEPT = 200
ENCODING_LINE = gstreamer.ENCODING_LINE      # "encoding: x264enc on the CPU"


class Stream:
    """Owns the streaming daemon so it survives leaving the live view.

    The daemon is launched with --keep-output. Where the backend honors it
    (backend.honors_keep_output: Hyprland), the virtual monitor and the
    windows on it persist across restarts triggered by realtime config edits
    and are only removed on an explicit disconnect. Elsewhere (GNOME, KDE)
    the monitor dies with the daemon, and a restart recreates it.
    """

    def __init__(self, cfg):
        self.cfg = cfg
        self.proc = None
        self.logs = deque(maxlen=LOG_LINES_KEPT)
        self.log_file = None            # core.DAEMON_LOG_PATH while open
        self.state = {"live": 0, "ever": False}
        self.error = None
        self.touch_status = ""          # daemon's "touch input: ..." verdict
        self.monitor_size = None        # (w, h) once fitted to a phone
        self.encoding = None            # ("x264enc", "CPU") once one runs
        self.stream_fps = None          # (fps, why) once the phones lowered it
        self.notice = ""                # e.g. "port 5000 is used by …"
        self.stop = threading.Event()
        # True from start() until disconnect() removed the monitor. A daemon
        # that died (--keep-output) leaves the monitor behind, so "is the
        # daemon running" is not the same as "is there anything to clean up".
        self.needs_teardown = False

    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def start(self):
        # USB transport now rides Android USB tethering (no adb / no USB
        # debugging): the daemon binds 0.0.0.0, so it already listens on the
        # tether link — nothing to set up here. The phone connects to this PC's
        # tether IP; the pairing QR lists every reachable address.
        # Another program on our port: move to a free one (saved in cfg)
        # rather than failing with "port still in use".
        self.notice = core.choose_port(self.cfg)
        core.write_banner_file(self.cfg)        # settings shown on the phone
        args = self.cfg.tandemd_args()
        self.error = None
        # --parent-pid: if this TUI is killed outright, the daemon stops and
        # removes the monitor itself (it can't see our terminal's signals).
        cmd = [sys.executable, DAEMON, "--keep-output",
               "--parent-pid", str(os.getpid()),
               "--banner-file", core.BANNER_PATH] + args
        # stdin=DEVNULL is essential: otherwise the daemon's wf-recorder child
        # inherits this terminal's stdin and swallows our keystrokes.
        # start_new_session: terminal signals (Ctrl+C, the hangup when the
        # window closes) must not reach the daemon's encoder directly — it
        # would die while the daemon lives on. The TUI stops the daemon itself
        # (see main()), which then stops its encoder cleanly.
        self._start_log_file(cmd)
        self.proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL,
                                     stdout=subprocess.DEVNULL,
                                     stderr=subprocess.PIPE, text=True, bufsize=1,
                                     start_new_session=True)
        self.needs_teardown = True
        self.stop.clear()
        threading.Thread(target=self._reader, daemon=True).start()
        threading.Thread(target=self._keep_adb_reverse, args=(self.proc,),
                         daemon=True).start()

    def _keep_adb_reverse(self, proc, every=2.0, refresh=30.0):
        """Re-apply `adb reverse` whenever the set of USB-debugging phones
        changes (replug), and every `refresh` seconds anyway (an adb server
        restart drops the mappings without changing the list), whatever
        screen is showing, for as long as `proc` (this daemon) runs.

        The mapping is per device connection and vanishes on a replug; only
        the live screen used to refresh it, so a phone reconnecting via
        127.0.0.1 while the menu was open was refused.
        """
        if not shutil.which("adb"):
            return
        seen, applied = None, 0.0
        # Follows `proc`, not self.stop: on a restart the old reader sets
        # self.stop at EOF, possibly after the new start() cleared it.
        while proc.poll() is None:
            time.sleep(every)
            try:
                r = subprocess.run(["adb", "devices"], capture_output=True,
                                   text=True, timeout=5)
                serials = frozenset(
                    l.split()[0] for l in r.stdout.splitlines()[1:]
                    if l.strip().endswith("device"))
            except (OSError, subprocess.SubprocessError):
                continue
            if serials != seen or time.monotonic() - applied > refresh:
                seen, applied = serials, time.monotonic()
                if serials:
                    core._adb_reverse_cache.pop(self.cfg.port, None)
                    core.adb_reverse(self.cfg.port)

    def _start_log_file(self, cmd):
        """Open the log file for this daemon run and write a header naming
        the version and the exact command. The first run of this TUI starts
        a new file (the last session's is kept as .1); later runs (restarts
        after a config change, a start after the daemon stopped) append to
        it, so the run that failed is still there."""
        if self.log_file is None:
            self.log_file = core.open_daemon_log(
                new_session=not _active["log_started"])
            _active["log_started"] = True
        self._save_log_line(
            f"=== Tandem {about.VERSION}, "
            f"{time.strftime('%Y-%m-%d %H:%M:%S')}: {' '.join(cmd)}")

    def _save_log_line(self, line):
        """Append one line to the log file; a failing disk never stops the
        stream (the file is closed and the live view keeps working)."""
        if self.log_file is None:
            return
        try:
            self.log_file.write(line + "\n")
        except (OSError, ValueError):
            self.log_file = None

    def _reader(self):
        for line in self.proc.stderr:
            line = line.rstrip()
            self.logs.append(line)
            self._save_log_line(line)
            if "client connected" in line:
                self.state["live"] += 1
                self.state["ever"] = True
            elif "client disconnected" in line:
                self.state["live"] = max(0, self.state["live"] - 1)
            elif MONITOR_SIZE_LINE.search(line):
                match = MONITOR_SIZE_LINE.search(line)
                self.monitor_size = (int(match[1]), int(match[2]))
            elif ENCODING_LINE.search(line):
                self.encoding = ENCODING_LINE.search(line).groups()
            elif STREAM_FPS_LINE.search(line):
                match = STREAM_FPS_LINE.search(line)
                self.stream_fps = ((int(match[1]), match[2])
                                   if match[2] else None)
            elif "touch input:" in line:
                self.touch_status = line.split("touch input:", 1)[1].strip()
            elif "error:" in line:
                self.error = line.split("error:", 1)[1].strip()
        self.stop.set()

    def _stop_daemon(self):
        """Terminate the daemon. The virtual output stays where the backend
        honors --keep-output (Hyprland); elsewhere it goes with the daemon.

        The daemon needs up to ~3.5 s (encoder stop + touch device teardown),
        so the grace period is generous: SIGKILLing it early is what used to
        leave capture running on a monitor that disconnect then removed.
        """
        p = self.proc
        if p is None or p.poll() is not None:
            return
        try:
            p.terminate()
            p.wait(timeout=8)
        except subprocess.TimeoutExpired:
            p.kill()
            try:
                p.wait(timeout=2)
            except Exception:
                pass
        except Exception:
            pass

    def restart(self, cfg):
        """Relaunch the daemon with new cfg, keeping the monitor (and windows)."""
        self._stop_daemon()
        self.cfg = cfg
        self.logs.clear()
        self.state = {"live": 0, "ever": False}
        self.touch_status = ""
        self.encoding = None
        self.stream_fps = None
        self.start()

    def disconnect(self, win=None):
        """Full teardown: stop the daemon and remove the virtual monitor.

        Strictly in that order — remove_virtual_output also makes sure no
        capture is left on the monitor before the compositor removes it (on
        Hyprland; elsewhere the monitor went with the daemon). Takes a few
        seconds, so `win` (if given) shows progress instead of a frozen UI.
        """
        if win is not None:
            show_busy(win, "Disconnecting… stopping the stream")
        self._stop_daemon()
        if win is not None:
            show_busy(win, "Disconnecting… removing the virtual monitor")
        core.remove_virtual_output(self.cfg)
        self.needs_teardown = False

    def push_banner(self):
        """Rewrite the banner file and tell the running daemon to re-send it,
        so connected phones immediately show the new settings.

        SIGUSR1, not SIGHUP: the daemon treats SIGHUP as "the terminal went
        away" and stops."""
        core.write_banner_file(self.cfg)
        if self.running():
            try:
                self.proc.send_signal(signal.SIGUSR1)
            except Exception:
                pass


def apply_config(stream, new_cfg):
    """Push edited config onto a running stream. Returns what it did."""
    old = stream.cfg
    if any(getattr(new_cfg, k) != getattr(old, k) for k in RESTART_KEYS):
        stream.restart(new_cfg)        # restart re-sends a fresh banner too
        return "restart"
    geom_changed = any(getattr(new_cfg, k) != getattr(old, k) for k in LIVE_KEYS)
    stream.cfg = new_cfg
    # The daemon re-reads the banner on SIGUSR1, moves/rescales the monitor if
    # side/scale changed (no stream interruption) and pushes it to the phone.
    stream.push_banner()
    return "live" if geom_changed else "none"


# --------------------------------------------------------------------------- #
# main menu
# --------------------------------------------------------------------------- #


MENU = [
    ("Start Tandem", "start"),
    ("Configure", "configure"),
    ("Dependencies", "deps"),
    ("Detected hardware", "hardware"),
    ("Quit", "quit"),
]


def main_menu(win, cfg, stream, updates=None):
    sel = 0
    running = stream is not None and stream.running()
    # Redraw every half second while idle, so the update line appears as
    # soon as the background check answers.
    win.timeout(500)
    try:
        return _main_menu_loop(win, cfg, stream, updates, sel, running)
    finally:
        win.timeout(-1)


def _main_menu_loop(win, cfg, stream, updates, sel, running):
    while True:
        header(win)
        addstr(win, 3, 2, "What do you want to do?", curses.A_BOLD)
        for i, (label, key) in enumerate(MENU):
            if key == "start" and running:
                label = "Open live view (pairing QR)"
            mark = "▶ " if i == sel else "  "
            attr = curses.color_pair(2) if i == sel else 0
            addstr(win, 5 + i, 2, f"{mark}{label}".ljust(40), attr)

        row = 6 + len(MENU)
        if running:
            live = stream.state["live"]
            if live > 0:
                addstr(win, row, 2,
                       f"● Tandem running — {live} phone"
                       f"{'s' if live > 1 else ''} connected",
                       curses.color_pair(3) | curses.A_BOLD)
            else:
                addstr(win, row, 2, "● Tandem running — waiting for phone",
                       curses.color_pair(3) | curses.A_BOLD)
        else:
            addstr(win, row, 2, "○ Tandem stopped", curses.color_pair(5))

        summ = (f"{backends.describe(cfg.resolved_backend())}   "
                f"side={cfg.side}  {resolution_text(cfg)}@{cfg.fps}  "
                f"quality={cfg.quality}  port={cfg.port}")
        addstr(win, row + 1, 2, summ, curses.color_pair(5))
        if updates is not None and updates.available:
            addstr(win, row + 3, 2,
                   f"↑ Tandem {updates.available} is out (you have "
                   f"{about.VERSION}). To update, quit and run:",
                   curses.color_pair(3) | curses.A_BOLD)
            addstr(win, row + 4, 4, update_check.update_command())
            addstr(win, row + 5, 4, "Then update the phone app from the "
                   "release page (github.com/saharshbaiju/tandem/releases).",
                   curses.color_pair(5))
        footer(win, "↑/↓ move   Enter select   q quit")
        win.refresh()

        c = win.getch()
        if c in (curses.KEY_UP, ord("k")):
            sel = (sel - 1) % len(MENU)
        elif c in (curses.KEY_DOWN, ord("j")):
            sel = (sel + 1) % len(MENU)
        elif c in (ord("q"), 27):
            return "quit"
        elif c in (curses.KEY_ENTER, 10, 13):
            return MENU[sel][1]


# --------------------------------------------------------------------------- #
# dependencies screen
# --------------------------------------------------------------------------- #

def backend_notes(backend):
    """Lines shown under the Dependencies list: what the package rows alone
    can't say for this backend."""
    notes = []
    if backend == "kde":
        notes.append("KDE: the compiler and Wayland rows build Tandem's small "
                     "KWin helper (once, and after updates).")
    beta_notice = backends.beta_notice(backend)
    if beta_notice:
        notes.append(f"Note: {beta_notice}.")
    return notes


def deps_screen(win, cfg):
    backend = cfg.resolved_backend()
    dist = core.distro()
    while True:
        header(win)
        addstr(win, 3, 2, f"Dependencies — {backends.describe(backend)} "
                          f"on {dist}", curses.A_BOLD)
        row = 5
        for (label, pkg, purpose, required, present) in core.check_dependencies(backend):
            if present:
                status, attr = "[ok]     ", curses.color_pair(3)
            else:
                status, attr = "[missing]", curses.color_pair(4)
            req = "required" if required else "optional"
            addstr(win, row, 2, status, attr)
            addstr(win, row, 13, f"{label:<15} {pkg:<28} {req:<9} {purpose}")
            row += 1

        missing = core.missing_packages(backend)
        cmd = core.install_command(missing) if missing else None
        row += 1
        if missing and cmd:
            addstr(win, row, 2, "Install with:  " + " ".join(cmd),
                   curses.color_pair(4))
            addstr(win, row + 1, 2, "Press 'i' to run it now.",
                   curses.color_pair(5))
            row += 2
            if dist == "fedora":
                addstr(win, row, 2,
                       "Fedora: openh264 comes from the fedora-cisco-openh264 "
                       "repo (enabled by default on Workstation).",
                       curses.color_pair(5))
                row += 1
            elif dist == "opensuse":
                addstr(win, row, 2,
                       "openSUSE: OpenH264 needs the openh264 repo (on by "
                       "default in Tumbleweed); x264 is in Packman.",
                       curses.color_pair(5))
                row += 1
            if not core.system_python():
                addstr(win, row, 2,
                       f"Note: running under {sys.executable}; distro packages "
                       "install into /usr/bin/python3. Start with 'tandem'.",
                       curses.color_pair(4))
                row += 1
        elif missing:
            addstr(win, row, 2, f"Missing: {', '.join(missing)} "
                                "(unknown distro — install them manually)",
                   curses.color_pair(4))
            row += 1
        else:
            addstr(win, row, 2, "All dependencies satisfied.",
                   curses.color_pair(3))
            row += 1
        for note in backend_notes(backend):
            addstr(win, row, 2, note, curses.color_pair(5))
            row += 1
        footer(win, "i install missing   r refresh   Esc back")
        win.refresh()

        c = win.getch()
        if c == ord("i") and cmd:
            run_shell(win, cmd)
        elif c in (27, ord("q")):
            return


def fps_text(cfg, stream_fps):
    """The live view's frame rate: the FPS setting, or the lower rate the
    phones agreed on and why ("45 (max 60: 192.168.1.5's display shows at
    most 45 Hz)")."""
    if not stream_fps or stream_fps[0] >= cfg.fps:
        return str(cfg.fps)
    fps, why = stream_fps
    return f"{fps} (max {cfg.fps}: {why})"


def encoding_text(encoding):
    """The live view's encoder note: "  x264enc on the CPU", or "" until the
    daemon says which encoder runs."""
    if not encoding:
        return ""
    name, where = encoding
    return f"  {name} on the {where}"


# --------------------------------------------------------------------------- #
# detected hardware screen
# --------------------------------------------------------------------------- #

def hardware_screen(win, cfg):
    header(win)
    addstr(win, 2, 2, "Detecting…", curses.color_pair(5))
    win.refresh()

    backend = cfg.resolved_backend()
    mon = core.primary_monitor_desc(backend)
    if backend == "hyprland":
        from backends import hyprland as hb
        enc = hb.pick_encoder("auto", core.detect_va_device())[3]
    else:
        # Every other backend encodes a PipeWire node with gst-launch
        # (backends/gstreamer.py).
        enc = "GStreamer (best of vah264enc / x264enc / openh264enc)"
    phone = core.detect_phone_size(landscape=True)
    ip = core.lan_ip()

    header(win)
    addstr(win, 3, 2, "Detected hardware:", curses.A_BOLD)
    rows = [
        (f"Desktop         : {backends.describe(backend)}  ({core.distro()})", 0),
        (f"Primary monitor : {mon}", 0),
        (f"Encoder         : {enc}", 0),
    ]
    text, level, fix = core.usb_state(cfg.port)
    if fix:
        text = text.replace(" — press u", "") + f" — fix: {' '.join(fix)}"
    rows.append((f"USB cable       : {text}",
                 curses.color_pair(LEVEL_COLOR[level])))
    fw = core.firewall_check(cfg.port)
    rows.append((f"Firewall        : {fw['name']} "
                 f"{'blocks' if fw['blocked'] else 'may block'} port "
                 f"{cfg.port} — fix: {' '.join(fw['fix'])}"
                 if fw else "Firewall        : nothing blocking "
                 f"port {cfg.port}", curses.color_pair(4 if fw else 3)))
    if phone:
        rows.append((f"Phone panel     : {phone[0]}x{phone[1]} (landscape) — "
                     "'Match phone' available (adb)", curses.color_pair(3)))
    else:
        rows.append(("Phone panel     : auto-match needs USB debugging "
                     "(optional)", curses.color_pair(5)))
    rows.append((f"LAN IP (Wi-Fi)  : {ip or 'unknown'}", 0))
    for i, (text, attr) in enumerate(rows):
        addstr(win, 5 + i, 2, text, attr)
    addstr(win, 6 + len(rows), 2, "Press any key to return.",
           curses.color_pair(5))
    win.refresh()
    win.getch()


# --------------------------------------------------------------------------- #
# configuration editor
# --------------------------------------------------------------------------- #

def text_prompt(win, label, current):
    curses.echo()
    curses.curs_set(1)
    h, w = win.getmaxyx()
    addstr(win, h - 2, 2, f"{label}: ".ljust(w - 3), curses.color_pair(5))
    win.move(h - 2, 2 + len(label) + 2)
    try:
        raw = win.getstr(h - 2, 2 + len(label) + 2, 12).decode().strip()
    except Exception:
        raw = ""
    curses.noecho()
    curses.curs_set(0)
    return raw or str(current)


def cycle(values, current, step):
    try:
        i = values.index(current)
    except ValueError:
        i = 0
    return values[(i + step) % len(values)]


def configure_screen(win, cfg, live=False):
    """Edit a working copy of cfg.

    Returns (saved, new_cfg). On save the config is persisted to disk and the
    edited copy is returned; on cancel returns (False, None).
    """
    cfg = copy.copy(cfg)            # edit a copy so cancel truly discards
    # each entry: (label, kind, key, choices)
    rows = [
        ("Desktop backend", "choice", "backend", ["auto"] + list(backends.NAMES)),
        ("Screen side", "choice", "side", ["right", "left", "up", "down"]),
        ("Resolution", "resolution", None, None),
        # A maximum: a phone that can't show or decode that many lowers it
        # while it is connected (frame_rate.py; the live view shows the rate).
        ("Max FPS", "choice", "fps", [30, 60, 120]),
        ("Desktop scale", "choice", "scale", [1.0, 1.25, 1.5, 2.0]),
	("Quality", "choice", "quality", ["minimum", "very_low", "low", "low_plus", "medium_low", "medium", "medium_high", "high", "very_high", "ultra", "extreme", "maximum"]),
        ("Encoder", "encoder", "encoder", None),
        ("Keyframe interval", "choice", "gop", [15, 30, 60]),
        ("Preferred link", "choice", "transport", ["usb", "wifi"]),
        ("Port", "port", None, None),
        ("Touch input", "choice", "touch", [True, False]),
        ("Paired phones", "forget", None, None),
    ]
    res_idx = 0 if cfg.fit_device else next(
        (i for i, (_lbl, dims) in enumerate(core.RES_PRESETS)
         if dims == (cfg.width, cfg.height)), None)
    sel = 0
    while True:
        header(win)
        addstr(win, 3, 2, "Configuration  (←/→ to change a value)", curses.A_BOLD)
        for i, (label, kind, key, choices) in enumerate(rows):
            if kind == "resolution":
                value = (resolution_text(cfg) if cfg.fit_device
                         else f"{cfg.width}x{cfg.height}")
            elif kind == "port":
                value = str(cfg.port)
            elif key == "quality":
                value = f"{cfg.quality}  ({core.QUALITY[cfg.quality]})"
            elif kind == "encoder":
                value = ("auto  (best that works; falls back if one fails)"
                         if cfg.encoder == "auto" else
                         f"{cfg.encoder}  (tried first; falls back if it "
                         "can't start)")
            elif key == "backend":
                value = (f"auto → {cfg.resolved_backend() or 'unsupported'}"
                         if cfg.backend == "auto" else cfg.backend)
            elif key == "touch":
                value = ("on   (phones that scanned the QR can tap)"
                         if cfg.touch else "off  (view only)")
            elif kind == "forget":
                value = "Enter: forget all (new QR + code; disconnects them)"
            elif key == "transport":
                value = ("usb  (USB tethering first in the QR)"
                         if cfg.transport == "usb" else
                         "wifi (LAN address first in the QR)")
            else:
                value = str(getattr(cfg, key))
            attr = curses.color_pair(2) if i == sel else 0
            mark = "▶ " if i == sel else "  "
            addstr(win, 5 + i, 2, f"{mark}{label:<20}".ljust(24), attr)
            addstr(win, 5 + i, 28, value.ljust(40),
                   attr if i == sel else curses.color_pair(1))

        addstr(win, 6 + len(rows), 2,
               "Tip: 'Match connected phone' sizes the monitor to your phone "
               "over USB.", curses.color_pair(5))
        if live:
            addstr(win, 7 + len(rows), 2,
                   "Tandem is running — saving applies changes immediately "
                   "(side/scale instantly; others restart the stream).",
                   curses.color_pair(3))
        footer(win, "↑/↓ move   ←/→ change   Enter edit   s save & back   Esc cancel")
        win.refresh()

        c = win.getch()
        label, kind, key, choices = rows[sel]

        if c in (curses.KEY_UP, ord("k")):
            sel = (sel - 1) % len(rows)
        elif c in (curses.KEY_DOWN, ord("j")):
            sel = (sel + 1) % len(rows)
        elif c in (curses.KEY_LEFT, curses.KEY_RIGHT,
                   curses.KEY_ENTER, 10, 13):
            step = -1 if c == curses.KEY_LEFT else 1
            if kind == "choice":
                setattr(cfg, key, cycle(choices, getattr(cfg, key), step))
            elif kind == "encoder":
                # The choices depend on the backend row above, so ask anew.
                cfg.encoder = cycle(cfg.encoder_choices(), cfg.encoder, step)
            elif kind == "resolution":
                res_idx = ((res_idx if res_idx is not None else 0) + step) \
                    % len(core.RES_PRESETS)
                _apply_resolution(cfg, res_idx)
            elif kind == "port":
                raw = text_prompt(win, "Port", cfg.port)
                if raw.isdigit():
                    cfg.port = int(raw)
            elif kind == "forget" and c in (curses.KEY_ENTER, 10, 13):
                answer = text_prompt(win, "Forget all paired phones? (y/N)", "")
                if answer.strip().lower() == "y":
                    core.reset_pairing_key()
        elif c == ord("s"):
            core.save_config(cfg)
            return True, cfg
        elif c in (27, ord("q")):
            return False, None


def _apply_resolution(cfg, res_idx):
    """Set the Resolution row to preset `res_idx`. Fit to device keeps
    width x height as the size the monitor starts at."""
    dims = core.RES_PRESETS[res_idx][1]
    cfg.fit_device = dims is None
    if dims:
        cfg.width, cfg.height = dims


def resolution_text(cfg, fitted=None):
    """The Resolution setting in words; `fitted` is the size the daemon
    gave the monitor, when it says."""
    if not cfg.fit_device:
        return f"{cfg.width}x{cfg.height}"
    if fitted:
        return f"{fitted[0]}x{fitted[1]} (fit to device)"
    return "fit to device"


# --------------------------------------------------------------------------- #
# start / live status screen
# --------------------------------------------------------------------------- #

def session_problem(backend):
    """Lines saying why this session can't run `backend` (GNOME on X11), or
    None. Asked of the backend itself; a failing hook doesn't block."""
    hooks = backends.module(backend)
    try:
        return hooks.session_problem() if hooks else None
    except Exception:
        return None


def preflight(win, cfg):
    """Refuse to start (with a clear reason) when the desktop can't work."""
    backend = cfg.resolved_backend()
    problem = None
    if backend is None:
        problem = ["This desktop isn't supported.",
                   f"Run {backends.supported_desktops()}."]
    elif (unusable := session_problem(backend)):
        problem = unusable
    elif core.missing_packages(backend, required_only=True):
        deps_screen(win, cfg)
        if core.missing_packages(backend, required_only=True):
            return False
    if not problem:
        # The QR needs the pairing key and the certificate's fingerprint, and
        # the daemon must agree on both: create them before either starts.
        try:
            core.pairing_key()
            core.certificate_fingerprint()
        except (RuntimeError, OSError) as e:
            problem = ["Couldn't set up the encrypted connection.", str(e)]
    if problem:
        header(win)
        _h, w = win.getmaxyx()
        y = 3
        # Wrapped, not clipped: the list of supported desktops alone is
        # wider than an 80-column terminal.
        for i, line in enumerate(problem):
            for piece in textwrap.wrap(line, max(20, w - 4)) or [""]:
                addstr(win, y, 2, piece, curses.color_pair(4 if i == 0 else 5))
                y += 1
        addstr(win, y + 1, 2, "Press any key to return.",
               curses.color_pair(5))
        win.refresh()
        win.getch()
        return False
    return True


def draw_qr(win, y, x, lines):
    """Draw pre-rendered half-block QR lines, black on white."""
    for i, line in enumerate(lines):
        try:
            win.addstr(y + i, x, line, curses.color_pair(6))
        except curses.error:
            pass


# The live view: the QR code starts at QR_COLUMN when the terminal is wide
# enough, and the text column to its left ends QR_GAP columns before it.
QR_COLUMN = 64
QR_GAP = 3

LEVEL_COLOR = {"ok": 3, "action": 4, "hint": 5}


def draw_checks(win, y, width, fw, usb):
    """Why a phone might not reach us yet. Returns the next free row."""
    addstr(win, y, 2, "connection checks:", curses.color_pair(5))
    text, level, _fix = usb
    y += 1
    rows = [(f"USB cable : {text}", curses.color_pair(LEVEL_COLOR[level])
             | (curses.A_BOLD if level == "action" else 0))]
    if fw:
        verb = "blocks" if fw["blocked"] else "may block"
        rows.append((f"Firewall  : {fw['name']} {verb} the phone — press f",
                     curses.color_pair(4) | curses.A_BOLD))
    else:
        rows.append(("Firewall  : nothing blocking the port",
                     curses.color_pair(3)))
    rows.append(("Wi-Fi     : same network? guest/campus Wi-Fi isolates",
                 curses.color_pair(5)))
    # A row too long for `width` wraps under its value, never into the QR.
    for row, attr in rows:
        for line in textwrap.wrap(row, max(20, width),
                                  subsequent_indent=" " * 12) or [""]:
            addstr(win, y, 4, line, attr)
            y += 1
    return y


def touch_line(cfg, stream, touch_setup):
    """(text, color pair) for the live view's Touch row."""
    if not cfg.touch:
        return "off (Configure → Touch input)", 5
    if touch_setup:
        if touch_setup["fix"]:
            return (f"needs one-time setup ({touch_setup['problem']}) — "
                    "press t", 4)
        return f"needs one-time setup ({touch_setup['problem']})", 4
    status = stream.touch_status
    if status.startswith("ready"):
        return "on — paired phones can tap", 3
    if status:
        return status, 4
    return "starting…", 5


def touch_row(cfg, stream, touch_setup, width):
    """(row text, color pair, detail lines) for the Touch row in `width`
    columns. A setup problem too long for the row moves to wrapped detail
    lines, drawn lower down, so the reason and the 'press t' hint are never
    cut off."""
    text, color = touch_line(cfg, stream, touch_setup)
    row = f"Touch   : {text}"
    if len(row) <= width or not cfg.touch or not touch_setup:
        return row[:width], color, []
    short = ("needs one-time setup (see below)"
             + (" — press t" if touch_setup["fix"] else ""))
    details = textwrap.wrap(f"touch setup: {touch_setup['problem']}",
                            max(20, width))
    return f"Touch   : {short}"[:width], color, details


def log_rows(lines, width):
    """Log lines wrapped to `width` columns (continuations indented), so a
    long line is shown whole instead of cut off."""
    rows = []
    for line in lines:
        rows += textwrap.wrap(line, max(20, width), subsequent_indent="  ",
                              drop_whitespace=False) or [""]
    return rows


def draw_log(win, top, bottom, width, stream):
    """The daemon log between rows `top` and `bottom` (exclusive): a title
    naming the log file, then the newest lines that fit, wrapped to `width`.
    Returns the row after the last one drawn."""
    log_path = core.home_relative(core.DAEMON_LOG_PATH)
    title = (f"daemon log (all of it: {log_path})" if stream.log_file
             else "daemon log:")
    addstr(win, top, 2, title[:width + 2], curses.color_pair(5))
    room = max(0, bottom - top - 1)
    rows = log_rows(list(stream.logs), width) if room else []
    for i, row in enumerate(rows[-room:] if room else []):
        addstr(win, top + 1 + i, 4, row, curses.color_pair(5))
    return top + 1 + min(room, len(rows))


def live_screen(win, stream):
    """Live status + pairing QR for the already-running stream.

    q / Esc  -> return to the menu, leaving the stream running.
    d        -> disconnect: stop the daemon and remove the virtual monitor.
    """
    disconnect = False
    uri, ips, pairing_code, refreshed = "", [], "", 0.0
    qr_uri, qr_lines = None, []      # QR encoding is pure Python: redo on change
    # fw_fixed_port: the port the user opened the firewall for. A restart can
    # move the daemon to another port (core.choose_port), which needs its own.
    fw, usb, checked, fw_fixed_port = None, ("…", "hint", None), 0.0, None
    touch_setup = None
    win.nodelay(True)
    try:
        while True:
            cfg = stream.cfg                 # may change after a realtime restart
            # Addresses change when USB tethering is switched on/off; refresh
            # every couple of seconds (it shells out to `ip`).
            if time.monotonic() - refreshed > 2:
                ips = core.candidate_ips(cfg)
                uri = core.connect_uri(cfg)
                pairing_code = core.pairing_code()
                refreshed = time.monotonic()
            if time.monotonic() - checked > 5:
                fw = (None if fw_fixed_port == cfg.port
                      else core.firewall_check(cfg.port))
                usb = core.usb_state(cfg.port)
                touch_setup = core.touch_setup_check(cfg)
                checked = time.monotonic()
            live = stream.state["live"]
            exited = not stream.running()
            header(win)
            h, w = win.getmaxyx()

            # QR on the right when there's room, else below the text. Its width
            # depends on the payload (number of addresses, pairing key).
            if uri != qr_uri:
                qr_lines = qr.render_halfblocks(qr.encode(uri, "M"), quiet=2)
                qr_uri = uri
            # Once the daemon has stopped there is nothing to scan: no QR and
            # no addresses, so the log (which says why) gets the whole width.
            show_qr = not exited
            qr_x = QR_COLUMN if show_qr and w > QR_COLUMN + len(qr_lines[0]) else 2
            # The text column: everything on the left stops QR_GAP columns
            # short of the QR (or of the window edge), so no line runs under
            # the code, which is drawn last.
            text_end = (qr_x - QR_GAP) if qr_x > 2 else w - 1
            left_w = text_end - 2                # columns for text at x = 2

            def put(y, x, text, attr=0):
                addstr(win, y, x, text[:max(0, text_end - x)], attr)

            def put_row(y, label, text, attr=0):
                """A "Label   : value" row; a value too long for the text
                column wraps onto lines lined up under it. Returns the next
                free row."""
                lines = textwrap.wrap(f"{label:<8}: {text}",
                                      max(20, text_end - 2),
                                      subsequent_indent=" " * 10)
                for i, line in enumerate(lines or [""]):
                    put(y + i, 2, line, attr)
                return y + max(1, len(lines))

            if exited:
                put(3, 2, "■ DAEMON STOPPED",
                    curses.color_pair(4) | curses.A_BOLD)
            elif live > 0:
                put(3, 2,
                    f"● LIVE  ({live} phone{'s' if live > 1 else ''})",
                       curses.color_pair(3) | curses.A_BOLD)
            elif stream.state["ever"]:
                put(3, 2, "○ PHONE DISCONNECTED — it reconnects by itself",
                    curses.color_pair(4) | curses.A_BOLD)
            else:
                put(3, 2, "◌ WAITING FOR PHONE",
                    curses.color_pair(5) | curses.A_BOLD)

            y = put_row(5, "Desktop", backends.describe(cfg.resolved_backend()))
            size = resolution_text(cfg, stream.monitor_size)
            y = put_row(y, "Monitor",
                        f"{size}@{fps_text(cfg, stream.stream_fps)}  "
                        f"side={cfg.side}  scale={cfg.scale}")
            y = put_row(y, "Stream", f"h264 @ {cfg.bitrate()}  port {cfg.port}")
            y = put_row(y, "Encoder", encoding_text(stream.encoding).strip()
                        or "starting…")
            touch_text, touch_color, touch_details = touch_row(
                cfg, stream, touch_setup, left_w)
            put(y, 2, touch_text, curses.color_pair(touch_color))
            status_end = y + 2                   # a blank row after Touch
            qr_y = 3 if qr_x > 2 else status_end + 1
            size = None
            if show_qr:
                if qr_x > 2:
                    put(status_end, 2, "Scan the QR code with the phone app  →",
                        curses.A_BOLD)
                else:
                    put(qr_y - 1, 2, "Scan with the phone app:", curses.A_BOLD)
                fits = (qr_y + len(qr_lines) < h - 1
                        and qr_x + len(qr_lines[0]) < w)
                size = (len(qr_lines), len(qr_lines[0])) if fits else None
            text_y = (status_end + 1 if qr_x > 2
                      else status_end if not show_qr
                      else qr_y + (size[0] if size else 0) + 1)
            if show_qr and not size:
                put(text_y, 4, "(enlarge the terminal to show the QR code)",
                    curses.color_pair(5))
                text_y += 1
            y = text_y
            if show_qr:
                put(y, 2, "…or type an address and the code in the app:",
                    curses.color_pair(5))
                for i, ip in enumerate(ips or ["<no network — enable USB "
                                               "tethering or join Wi-Fi>"]):
                    tag = ("USB tethering" if ip == core.usb_tether_ip()
                           else "network")
                    put(y + 1 + i, 4, f"{ip}:{cfg.port}   ({tag})",
                        curses.color_pair(1) | curses.A_BOLD)
                code_y = y + 1 + max(1, len(ips))
                put(code_y, 4, f"pairing code  {pairing_code}",
                    curses.color_pair(1) | curses.A_BOLD)
                y = code_y + 2
            if not live and not exited:
                y = draw_checks(win, y, left_w - 2, fw, usb) + 1
            for line in touch_details:
                put(y, 2, line, curses.color_pair(4))
                y += 1

            for line in textwrap.wrap(stream.notice, max(20, left_w)):
                put(y, 2, line, curses.color_pair(5))
                y += 1
            if exited and stream.error:
                for line in textwrap.wrap(f"error: {stream.error}",
                                          max(20, left_w)):
                    put(y, 2, line, curses.color_pair(4))
                    y += 1
            y = draw_log(win, y + 1, h - 2, left_w - 2, stream)
            if size:
                draw_qr(win, qr_y, qr_x, qr_lines)   # last, so nothing overlaps it

            footer(win, "q/Esc back (keeps streaming)   d disconnect & remove "
                        "monitor" + ("   f open firewall" if fw and not live
                                     else "")
                        + ("   u fix USB link" if usb[2] and not live else "")
                        + ("   t set up touch"
                           if touch_setup and touch_setup["fix"] else "")
                        + ("   — daemon stopped, any key" if exited else ""))
            win.refresh()

            c = win.getch()
            if c in (ord("d"), ord("D")):
                disconnect = True
                break
            if c in (ord("f"), ord("F")) and fw:
                if run_shell(win, fw["fix"]) == 0:
                    # nft/iptables: not re-detectable, so remember it
                    fw_fixed_port, fw = cfg.port, None
                continue
            if c in (ord("t"), ord("T")) and touch_setup and touch_setup["fix"]:
                # run_shell shows the command (and any sudo) as it runs.
                if run_shell(win, touch_setup["fix"]) == 0:
                    stream.restart(cfg)           # daemon re-creates the device
                checked = 0.0
                continue
            if c in (ord("u"), ord("U")) and usb[2]:
                run_shell(win, usb[2], "done — rescan the QR on the phone; "
                                       "press Enter")
                checked = refreshed = 0.0         # new address -> new QR
                continue
            if c in (ord("q"), 27) or (exited and c != -1):
                disconnect = disconnect or exited
                break
            curses.napms(150)
    finally:
        win.nodelay(False)
        if disconnect:
            stream.disconnect(win)


# --------------------------------------------------------------------------- #
# entry
# --------------------------------------------------------------------------- #

class TerminalGone(Exception):
    """SIGHUP / SIGTERM: the terminal closed or someone stopped the TUI."""


def _raise_terminal_gone(*_):
    _active["gone"] = True
    raise TerminalGone()


# The running stream, so main() can stop it however app() exits.
# log_started: this TUI already began a new log file (core.open_daemon_log);
# every later daemon run, in any Stream, appends to it.
_active = {"stream": None, "gone": False, "log_started": False}


def app(stdscr):
    curses.curs_set(0)
    curses.set_escdelay(25)        # snappy, unambiguous ESC vs. arrow keys
    stdscr.keypad(True)            # translate arrow/function keys to KEY_*
    init_colors()
    cfg = core.load_config()
    stream = None
    updates = update_check.UpdateCheck()   # on every start, in the background

    # first run: go straight to dependencies if anything required is missing
    if core.missing_packages(cfg.resolved_backend(), required_only=True):
        deps_screen(stdscr, cfg)

    while True:
        choice = main_menu(stdscr, cfg, stream, updates)
        if choice == "quit":
            # Also after the daemon died: its monitor (--keep-output) is
            # still there. `stream` is None by then; _active still has it.
            last = _active["stream"]
            if last is not None and last.needs_teardown:
                last.disconnect(stdscr)
            break
        elif choice == "configure":
            running = stream is not None and stream.running()
            saved, new_cfg = configure_screen(stdscr, cfg, live=running)
            if saved:
                cfg = new_cfg
                if running:
                    apply_config(stream, cfg)   # realtime: live or restart
        elif choice == "deps":
            deps_screen(stdscr, cfg)
        elif choice == "hardware":
            hardware_screen(stdscr, cfg)
        elif choice == "start":
            if stream is None or not stream.running():
                if not preflight(stdscr, cfg):
                    continue
                prev = _active["stream"]
                if (prev is not None and prev.needs_teardown
                        and prev.cfg.output != cfg.output):
                    # A dead daemon's monitor under the old name: the new
                    # daemon won't reuse it, so nothing else would remove it.
                    prev.disconnect(stdscr)
                stream = Stream(cfg)
                _active["stream"] = stream
                stream.start()
            live_screen(stdscr, stream)
            if not stream.running():        # disconnected / died
                stream = None


# Where distros keep the terminfo database. An interpreter that bundles its own
# ncurses (conda/miniconda) only looks in its own prefix and can't find it.
SYSTEM_TERMINFO_DIRS = ("/usr/share/terminfo", "/usr/lib/terminfo",
                        "/etc/terminfo", "/lib/terminfo")


def setup_terminal():
    """Make sure curses can load a terminfo entry for this terminal.

    `tandem` runs the system Python, whose curses finds the system database.
    Run directly under conda (`python3 tui.py`), setupterm fails with "could
    not find terminfo database": point it at the system directories, and if
    the terminal's entry (e.g. xterm-kitty) still isn't there, fall back to
    xterm-256color, which every terminal emulator understands well enough.
    """
    def loads():
        try:
            curses.setupterm(os.environ.get("TERM", "unknown"),
                             sys.stdout.fileno())
            return True
        except curses.error:
            return False

    if loads():
        return
    dirs = [d for d in SYSTEM_TERMINFO_DIRS if os.path.isdir(d)]
    if os.environ.get("TERMINFO_DIRS"):
        dirs.insert(0, os.environ["TERMINFO_DIRS"])
    os.environ["TERMINFO_DIRS"] = ":".join(dirs)
    if loads():
        return
    os.environ["TERM"] = "xterm-256color"
    loads()   # if even this fails, curses.wrapper reports the real error


def main():
    if sys.argv[1:] in (["--version"], ["-V"]):
        print(about.version_text())   # includes the credit NOTICE asks forks to keep
        return
    setup_terminal()
    # The daemon runs in its own session (no terminal signals reach it), so
    # a closed terminal, a SIGTERM or Ctrl+C must stop it here — otherwise it
    # would keep streaming with nobody left to remove the virtual monitor.
    signal.signal(signal.SIGHUP, _raise_terminal_gone)
    signal.signal(signal.SIGTERM, _raise_terminal_gone)
    try:
        curses.wrapper(app)
    except (KeyboardInterrupt, TerminalGone):
        pass
    except curses.error:
        if not _active["gone"]:
            raise
        # else: curses failed restoring a terminal that hung up
    finally:
        # Don't let a second signal interrupt the cleanup itself.
        for sig in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, signal.SIG_IGN)
        stream = _active["stream"]
        if stream is not None and stream.needs_teardown:
            stream.disconnect()          # no window: the terminal may be gone
        if _active["log_started"]:
            try:                         # the terminal may be gone
                print("Tandem's log of this session: "
                      + core.home_relative(core.DAEMON_LOG_PATH))
            except (OSError, ValueError):
                pass


if __name__ == "__main__":
    main()
