"""
gnome.py - GNOME (Mutter, Wayland) backend: Ubuntu, Fedora, any GNOME 40+.

Mutter has no "create a headless output" command like Hyprland, but its private
ScreenCast D-Bus API can create a *virtual monitor* (the same mechanism GNOME
Remote Desktop uses for "extend" sessions):

    org.gnome.Mutter.ScreenCast.CreateSession()
      -> Session.RecordVirtual({cursor-mode: embedded, is-platform: true})
      -> Session.Start()  -> Stream emits PipeWireStreamAdded(node_id)

The monitor only comes into existence once a PipeWire consumer negotiates a
format, and it takes the *size the consumer asks for*. So the width/height in
our GStreamer caps literally decide the virtual monitor's resolution:

    gst-launch-1.0 pipewiresrc path=<node> ! video/x-raw,width=W,height=H
        ! <H.264 encoder> ! h264parse ! byte-stream AU ! fdsink fd=3
        -> raw Annex-B on a pipe -> tandemd's parser (same as Hyprland)

The pipeline itself (encoder choice, gst-launch, its log) is shared with the
other PipeWire backends and lives in gstreamer.py.

The virtual monitor lives exactly as long as our D-Bus connection: when the
daemon exits, Mutter removes it and moves its windows back automatically.

Side and scale are applied through org.gnome.Mutter.DisplayConfig
(ApplyMonitorsConfig, method "temporary" so nothing is written to
monitors.xml and no "keep these settings?" dialog appears).

Touch input uses Mutter's RemoteDesktop API (what GNOME Remote Desktop uses).
A RemoteDesktop session is created first and the ScreenCast session is linked
to it (`remote-desktop-session-id`); the linked pair is then started through
the RemoteDesktop session. Touches are sent with NotifyTouchDown/Motion/Up
against our virtual-monitor stream, so they land on the phone's monitor and the
mouse pointer doesn't move. No root, no uinput. If the RemoteDesktop session
can't be created, the backend falls back to a plain ScreenCast session (video
works, touch is reported as unavailable).
"""

import os
import sys
import threading
import time

try:
    from gi.repository import Gio, GLib
except Exception:              # reported via missing()
    Gio = GLib = None

# The GStreamer and layout helpers started out in this module and moved out
# so the other PipeWire backends share them. They are re-exported by name:
# xdph.py, hyprland.py, core.py and testsrc.py use them as gnome.<name>.
from .gstreamer import (  # noqa: F401  (re-exported)
    ENCODERS,
    LEAKY_QUEUE,
    VBV_FRAMES,
    _inspect_cache,
    _with_props,
    bitrate_kbps,
    build_pipeline,
    encoder_chain,
    gst_inspect,
    gst_launch,
    has_prop,
    pick_encoder,
    pipewiresrc,
    spawn_pipeline,
    stop_pipeline,
    vbv_kbits,
    vbv_ms,
    videoconvert,
)
from .gstreamer import (VIRTUAL_MONITOR_FPS, EncoderSelector,
                        installed_encoders, missing_pipeline_tools)
from .layout import _overlaps, place_beside  # noqa: F401  (re-exported)

SC_BUS = "org.gnome.Mutter.ScreenCast"
SC_PATH = "/org/gnome/Mutter/ScreenCast"
SC_IFACE = "org.gnome.Mutter.ScreenCast"
RD_BUS = "org.gnome.Mutter.RemoteDesktop"
RD_PATH = "/org/gnome/Mutter/RemoteDesktop"
RD_IFACE = "org.gnome.Mutter.RemoteDesktop"
RD_SESSION_IFACE = RD_IFACE + ".Session"
DC_BUS = "org.gnome.Mutter.DisplayConfig"
DC_PATH = "/org/gnome/Mutter/DisplayConfig"
DC_IFACE = "org.gnome.Mutter.DisplayConfig"

CURSOR_EMBEDDED = 1            # draw the pointer into the frames
APPLY_TEMPORARY = 1            # DisplayConfig method: don't persist, no dialog


def log(*a):
    # Never raise: once the terminal or the TUI reading our stderr is gone,
    # a print would throw, and in a helper thread (placement, touch replies)
    # that would end the thread with the work half done.
    try:
        print("[tandemd]", *a, file=sys.stderr, flush=True)
    except (OSError, ValueError):
        pass


def is_gnome_wayland():
    desk = os.environ.get("XDG_CURRENT_DESKTOP", "").upper()
    return "GNOME" in desk and bool(os.environ.get("WAYLAND_DISPLAY"))


# --------------------------------------------------------------------------- #
# Module hooks (see backends/__init__.py): used without a backend instance
# --------------------------------------------------------------------------- #

def session_confidence():
    """2 in a GNOME Wayland session; 1 when XDG_CURRENT_DESKTOP names GNOME
    without Wayland (X11: setup fails, session_problem() explains); else 0."""
    if is_gnome_wayland():
        return 2
    if "gnome" in os.environ.get("XDG_CURRENT_DESKTOP", "").lower():
        return 1
    return 0


def session_problem():
    """Why this session can't host a virtual monitor (lines for the TUI)."""
    if is_gnome_wayland():
        return None
    return ["GNOME is running on X11 — virtual monitors need Wayland.",
            "Log out, click the gear on the login screen and pick "
            "'Ubuntu' / 'GNOME' (not 'on Xorg')."]


def describe_primary_monitor():
    """'<connector>  at x,y  scale s' for the primary monitor, or None."""
    if Gio is None:
        return None
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        _serial, _monitors, logicals, _props = display_state(bus)
        for x, y, scale, _transform, primary, specs, _lprops in logicals:
            if primary:
                return f"{specs[0][0]}  at {x},{y}  scale {scale:g}"
    except Exception:
        pass
    return None


def remove_leftover_output(output_name):
    """Nothing to do: Mutter removes the virtual monitor (and moves its
    windows back) as soon as the daemon's D-Bus connection closes, so none
    can outlive the daemon."""
    return None


def touch_setup_problem():
    """None: touches go through Mutter's RemoteDesktop API, which needs no
    permissions or one-time setup."""
    return None


def encoder_choices():
    """The GStreamer encoders installed here, hardware first: what the user
    can ask for (tandemd --encoder) on GNOME. Never raises."""
    try:
        return tuple(installed_encoders())
    except Exception:
        return ()


# --------------------------------------------------------------------------- #
# Mutter D-Bus helpers
# --------------------------------------------------------------------------- #

def _call(bus, name, path, iface, method, args=None, timeout=5000):
    return bus.call_sync(name, path, iface, method, args, None,
                         Gio.DBusCallFlags.NONE, timeout, None).unpack()


def display_state(bus):
    """(serial, monitors, logical_monitors, properties) from DisplayConfig."""
    return _call(bus, DC_BUS, DC_PATH, DC_IFACE, "GetCurrentState")


def connectors(bus):
    try:
        return {spec[0] for spec, _modes, _props in display_state(bus)[1]}
    except Exception:
        return set()


# Per-monitor settings GetCurrentState reports (monitor properties) and the
# key ApplyMonitorsConfig takes them back under. A key Mutter doesn't report
# is left out, so its default never overrides what the user chose; an older
# Mutter ignores keys it doesn't know.
MONITOR_PROPS = (("is-underscanning", "underscanning", "b"),
                 ("color-mode", "color-mode", "u"),         # HDR, GNOME 47+
                 ("rgb-range", "rgb-range", "u"))           # GNOME 47+


def _apply_props(mprops):
    """The apply-side properties that keep a monitor exactly as it is."""
    out = {}
    for reported, key, sig in MONITOR_PROPS:
        if reported in mprops:
            value = mprops[reported]
            out[key] = GLib.Variant(sig, bool(value) if sig == "b" else value)
    return out


class SavedLayout:
    """The user's own monitor layout, kept so it can be put back (issue #13).

    When a monitor appears that no configuration in monitors.xml covers, and
    Tandem's virtual monitor is such a monitor every time, Mutter replaces
    the whole layout with its default "linear" one
    (meta_monitor_manager_ensure_configured -> create_linear): every monitor
    at its preferred mode (often 60 Hz), a computed default scale, no
    rotation, lined up left to right from the primary. The user's layout is
    gone before Tandem places anything, so it is saved before the virtual
    monitor is created and place_monitor() restores it.

    `logical_monitors` is a tuple of (x, y, scale, transform, primary,
    connectors), `modes` maps each connector to its mode id, and
    `layout_mode` is Mutter's layout mode the coordinates are in (or None).
    """

    def __init__(self, logical_monitors, modes, layout_mode):
        self.logical_monitors = tuple(logical_monitors)
        self.modes = dict(modes)
        self.layout_mode = layout_mode

    @classmethod
    def from_state(cls, state, leave_out=()):
        """The layout GetCurrentState reports, without the connectors in
        `leave_out` (Tandem's own monitor)."""
        _serial, monitors, logicals, props = state
        modes = {}
        for spec, monitor_modes, _mprops in monitors:
            for mode_id, *_details, mode_props in monitor_modes:
                if mode_props.get("is-current"):
                    modes[spec[0]] = mode_id
        kept = []
        for x, y, scale, transform, primary, specs, _lprops in logicals:
            conns = tuple(s[0] for s in specs if s[0] not in leave_out)
            if conns:
                kept.append((x, y, scale, transform, bool(primary), conns))
        modes = {c: m for c, m in modes.items() if c not in leave_out}
        return cls(kept, modes, props.get("layout-mode"))

    def __eq__(self, other):
        return (isinstance(other, SavedLayout)
                and (self.logical_monitors, self.modes, self.layout_mode)
                == (other.logical_monitors, other.modes, other.layout_mode))

    def __repr__(self):
        return (f"SavedLayout({self.logical_monitors!r}, {self.modes!r}, "
                f"{self.layout_mode!r})")


def _restore_saved(lms, current, available, saved, ours=()):
    """`lms` with every monitor but `ours` laid out as saved, or None.

    All or nothing: mixing saved positions with Mutter's would overlap or
    leave gaps, which Mutter rejects. So None (keep Mutter's layout) unless
    exactly the saved monitors are connected, besides ours, and each still
    offers its saved mode. `current` is updated with the saved modes; pass
    a copy when None is possible.
    """
    others = {c for lm in lms for c in lm["conns"]} - set(ours)
    if others != {c for *_, conns in saved.logical_monitors for c in conns}:
        return None                     # a monitor came or went since
    if any(saved.modes.get(c) not in available[c] for c in others):
        return None                     # a saved mode is no longer offered
    for c in others:
        mode_id = saved.modes[c]
        current[c] = (mode_id, *available[c][mode_id], current[c][4])
    restored = [{"x": x, "y": y, "scale": scale, "transform": transform,
                 "primary": primary, "conns": list(conns)}
                for x, y, scale, transform, primary, conns
                in saved.logical_monitors]
    return restored + [lm for lm in lms if not others & set(lm["conns"])]


def _read_layout(state):
    """GetCurrentState as working values: (current, available, lms).

    current:   connector -> (mode_id, w, h, scales, apply props)
    available: connector -> {mode_id: (w, h, scales)}
    lms:       logical monitors as dicts (x, y, scale, transform, primary,
               conns), ready to be changed and sent back
    """
    _serial, monitors, logicals, _props = state
    current, available = {}, {}
    for spec, modes, mprops in monitors:
        available[spec[0]] = {}
        for mid, w, h, _rate, _pref, scales, modeprops in modes:
            available[spec[0]][mid] = (w, h, scales)
            if modeprops.get("is-current"):
                current[spec[0]] = (mid, w, h, scales, _apply_props(mprops))
    lms = [{"x": x, "y": y, "scale": sc, "transform": transform,
            "primary": primary, "conns": [s[0] for s in specs]}
           for x, y, sc, transform, primary, specs, _lp in logicals]
    if any(c not in current for lm in lms for c in lm["conns"]):
        raise RuntimeError("a monitor has no current mode (layout changing)")
    return current, available, lms


def _rect(lm, current, physical):
    """(x, y, w, h) of a logical monitor, in layout coordinates."""
    _mid, w, h, _sc, _p = current[lm["conns"][0]]
    if lm["transform"] % 2:                       # 90 / 270 degrees
        w, h = h, w
    if not physical:
        w, h = int(round(w / lm["scale"])), int(round(h / lm["scale"]))
    return lm["x"], lm["y"], w, h


def _touching(a, b):
    """True if rectangles a and b share a stretch of edge."""
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    side_by_side = ((ax + aw == bx or bx + bw == ax)
                    and ay < by + bh and by < ay + ah)
    stacked = ((ay + ah == by or by + bh == ay)
               and ax < bx + bw and bx < ax + aw)
    return side_by_side or stacked


def _acceptable(rects):
    """What Mutter accepts: no two monitors overlap, and every monitor is
    connected to the rest through shared edges."""
    if any(_overlaps(a, b) for i, a in enumerate(rects)
           for b in rects[i + 1:]):
        return False
    reached, todo = {0}, [0]
    while todo:
        i = todo.pop()
        for j, r in enumerate(rects):
            if j not in reached and _touching(rects[i], r):
                reached.add(j)
                todo.append(j)
    return len(reached) == len(rects)


def _layout_values(lms, current):
    """The layout as plain values, shifted to start at 0,0 (Mutter requires
    it), in a fixed order: to compare, and to send."""
    minx = min(lm["x"] for lm in lms)
    miny = min(lm["y"] for lm in lms)
    return sorted((lm["x"] - minx, lm["y"] - miny, float(lm["scale"]),
                   lm["transform"], bool(lm["primary"]),
                   tuple((c, current[c][0]) for c in lm["conns"]))
                  for lm in lms)


def _send_layout(bus, state, values, current, layout_mode):
    """ApplyMonitorsConfig with `values` (from _layout_values), temporary:
    nothing is written to monitors.xml and no dialog is shown."""
    serial, _monitors, _logicals, props = state
    config = [(x, y, sc, transform, primary,
               [(c, mode, current[c][4]) for c, mode in conns])
              for x, y, sc, transform, primary, conns in values]
    global_props = {}
    if props.get("supports-changing-layout-mode") and "layout-mode" in props:
        # Without it Mutter falls back to its *default* layout mode, which
        # may not be the one our coordinates were computed in.
        global_props["layout-mode"] = GLib.Variant("u", layout_mode)
    _call(bus, DC_BUS, DC_PATH, DC_IFACE, "ApplyMonitorsConfig",
          GLib.Variant("(uua(iiduba(ssa{sv}))a{sv})",
                       (serial, APPLY_TEMPORARY, config, global_props)))


def _saved_layout_mode(state, saved):
    """The layout mode the saved positions can be sent in, or None when
    they can't: they are in another mode and this Mutter can't switch."""
    props = state[3]
    current = props.get("layout-mode", 1)
    wanted = current if saved.layout_mode is None else saved.layout_mode
    if wanted != current and not props.get("supports-changing-layout-mode"):
        return None
    return wanted


def _with_saved(state, lms, current, available, saved, ours=()):
    """(lms, current, layout mode) with the saved layout put back, or None
    when it can't be (see _restore_saved). Works on copies."""
    layout_mode = _saved_layout_mode(state, saved)
    if layout_mode is None:
        return None
    current = dict(current)
    restored = _restore_saved([dict(lm) for lm in lms], current, available,
                              saved, ours)
    if restored is None:
        return None
    return restored, current, layout_mode


def _arrange(lms, current, connector, side, scale, state, physical):
    """Put the logical monitor holding `connector` on `side` of the anchor
    and give it `scale`; changes `lms` in place."""
    props = state[3]
    ext = next(lm for lm in lms if connector in lm["conns"])
    others = [lm for lm in lms if lm is not ext]
    if scale:
        supported = current[connector][3] or [1.0]
        if props.get("global-scale-required") and others:
            # This Mutter can only use one scale for all monitors.
            ext["scale"] = others[0]["scale"]
        else:
            ext["scale"] = min(supported, key=lambda s: abs(s - scale))
    if others:
        # The primary is the anchor (deterministic); if there's none, the
        # top-left-most monitor.
        anchor = next((lm for lm in others if lm["primary"]),
                      min(others, key=lambda lm: (lm["x"], lm["y"])))
        rect = lambda lm: _rect(lm, current, physical)  # noqa: E731
        ext["x"], ext["y"] = place_beside(rect(anchor),
                                          [rect(lm) for lm in others],
                                          rect(ext)[2:], side)
        if ext["primary"] or not any(lm["primary"] for lm in others):
            # Never leave the primary on the phone, and never leave the
            # layout without one (Mutter rejects a config with no primary).
            ext["primary"] = False
            anchor["primary"] = True


def place_monitor(bus, connector, side, scale, saved=None):
    """Put `connector` on `side` of the primary monitor and set its scale.

    Mutter applies a whole layout at once, so every other monitor is re-sent
    too. With `saved` (a SavedLayout), they get the user's layout back: mode
    (so refresh rate), scale, rotation, primary flag and position, when the
    saved layout still fits (_restore_saved) and the result is one Mutter
    accepts. Otherwise they are re-sent exactly as GetCurrentState reports
    them. Per-monitor settings such as underscan and HDR colour mode are
    always kept. Nothing is sent if every monitor is already where it should
    be. Returns True if a change was sent.
    """
    state = display_state(bus)
    current, available, lms = _read_layout(state)
    if not any(connector in lm["conns"] for lm in lms):
        raise RuntimeError(f"virtual monitor {connector} not in layout yet")
    before = _layout_values(lms, current)

    arranged = None
    restored = saved and _with_saved(state, lms, current, available, saved,
                                     ours={connector})
    if restored:
        r_lms, r_current, r_mode = restored
        _arrange(r_lms, r_current, connector, side, scale, state, r_mode == 2)
        if _acceptable([_rect(lm, r_current, r_mode == 2) for lm in r_lms]):
            arranged = restored
    if arranged is None:                # no saved layout, or it didn't fit
        mode = state[3].get("layout-mode", 1)
        _arrange(lms, current, connector, side, scale, state, mode == 2)
        arranged = lms, current, mode
    lms, current, layout_mode = arranged

    after = _layout_values(lms, current)
    if after == before:
        return False
    _send_layout(bus, state, after, current, layout_mode)
    return True


def restore_layout(bus, saved):
    """Put the saved layout back after our monitor is gone.

    Mutter lays out the remaining monitors from monitors.xml, which doesn't
    have a change the user made in Settings while Tandem ran: that was
    stored for a set of monitors that included ours. Only done when the
    saved layout still fits (_restore_saved) and is one Mutter accepts;
    otherwise Mutter's choice stands. Returns True if a change was sent.
    """
    state = display_state(bus)
    current, available, lms = _read_layout(state)
    restored = _with_saved(state, lms, current, available, saved)
    if restored is None:
        return False
    r_lms, r_current, r_mode = restored
    if not _acceptable([_rect(lm, r_current, r_mode == 2) for lm in r_lms]):
        return False
    before = _layout_values(lms, current)
    after = _layout_values(r_lms, r_current)
    if after == before:
        return False
    _send_layout(bus, state, after, r_current, r_mode)
    return True


# --------------------------------------------------------------------------- #
# Touch input (Mutter RemoteDesktop)
# --------------------------------------------------------------------------- #

class _DBusWorker:
    """A thread with its own GLib main loop, for asynchronous D-Bus calls.

    An async Gio call delivers its reply on the main context it was made
    from, and nothing iterates the default context during a session. So the
    calls are made from here: run(fn) queues fn onto this loop (in order) and
    returns at once, and the replies are handled here too.
    """

    def __init__(self, name):
        self._ctx = GLib.MainContext.new()
        self._loop = GLib.MainLoop.new(self._ctx, False)
        self._thread = threading.Thread(target=self._main, name=name,
                                        daemon=True)
        self._thread.start()

    def _main(self):
        self._ctx.push_thread_default()   # async replies come back here
        try:
            self._loop.run()
        finally:
            self._ctx.pop_thread_default()

    def run(self, fn):
        """Run fn() on the worker thread, after everything queued before."""
        def once(*_user_data):
            # PyGObject before 3.56 passes the (unset) user data, None;
            # later versions pass nothing.
            fn()
            return False                   # one-shot source
        source = GLib.idle_source_new()
        source.set_callback(once)
        source.attach(self._ctx)           # thread-safe; wakes the loop

    def drain(self, timeout):
        """Wait (up to `timeout` s) until everything queued so far has run."""
        done = threading.Event()
        self.run(done.set)
        return done.wait(timeout)

    def stop(self):
        self.run(self._loop.quit)


class MutterTouchscreen:
    """Touches injected through a RemoteDesktop session onto our stream.

    Mutter takes coordinates in the stream's own pixel space (the virtual
    monitor's width x height), so fractions from the phone are scaled by the
    monitor size we asked for.

    Calls never block the caller: gnome-shell answers on its main loop,
    which is busiest exactly while a drag is being composited, and a
    synchronous round-trip per event would stall the thread that also sends
    the video. Each call is sent asynchronously from a _DBusWorker. Down and
    up are always sent, in order; motion is coalesced per finger while
    MAX_IN_FLIGHT calls are unanswered, so a slow gnome-shell sees fewer,
    newer positions instead of a growing backlog.
    """

    slot_count = 10
    MAX_IN_FLIGHT = 4

    def __init__(self, bus, rd_session, stream_path, width, height):
        self.description = "Mutter RemoteDesktop touch on the virtual monitor"
        self._bus = bus
        self._session = rd_session
        self._stream = stream_path
        self._width = width
        self._height = height
        self._active_slots = set()
        self._warned = False
        self._worker = _DBusWorker("tandem-mutter-touch")
        # Worker-thread state only (no lock needed):
        self._in_flight = 0
        self._pending_motion = {}         # slot -> (px, py), newest only

    def down(self, slot, x, y):
        self._active_slots.add(slot)
        px, py = self._to_pixels(x, y)
        self._worker.run(lambda: self._send_now(
            slot, "NotifyTouchDown", "(sudd)", (self._stream, slot, px, py)))

    def move(self, slot, x, y):
        if slot in self._active_slots:
            px, py = self._to_pixels(x, y)
            self._worker.run(lambda: self._send_motion(slot, px, py))

    def up(self, slot):
        if slot in self._active_slots:
            self._active_slots.discard(slot)
            self._worker.run(lambda: self._send_now(
                slot, "NotifyTouchUp", "(u)", (slot,)))

    def release_all(self):
        for slot in sorted(self._active_slots):
            self.up(slot)

    def retarget(self, rd_session, stream_path, width, height):
        """Send touches to a new session and stream from now on: the monitor
        was created anew at another size (GnomeBackend.resize). Fingers
        still down belonged to the old monitor and are forgotten; a later
        move of one is dropped like any move without a down."""
        self._active_slots.clear()
        self._width, self._height = width, height

        def switch():               # on the worker, after calls already queued
            self._pending_motion.clear()
            self._session, self._stream = rd_session, stream_path
        self._worker.run(switch)

    def close(self):
        """Lift every finger and let the calls go out before the session is
        stopped in teardown(), then end the worker thread."""
        self.release_all()
        self._worker.drain(1.0)
        self._worker.stop()

    def _to_pixels(self, x, y):
        x = min(max(x, 0.0), 1.0)
        y = min(max(y, 0.0), 1.0)
        return x * (self._width - 1), y * (self._height - 1)

    # -- worker thread ------------------------------------------------------ #

    def _send_motion(self, slot, px, py):
        if self._in_flight >= self.MAX_IN_FLIGHT:
            self._pending_motion[slot] = (px, py)  # replaced by newer ones
            return
        self._pending_motion.pop(slot, None)
        self._call("NotifyTouchMotion", "(sudd)", (self._stream, slot, px, py))

    def _send_now(self, slot, method, signature, values):
        """Down / up: never coalesced or dropped. A finger's held-back
        motion goes first so its last position isn't lost."""
        held = self._pending_motion.pop(slot, None)
        if held:
            self._call("NotifyTouchMotion", "(sudd)",
                       (self._stream, slot, *held))
        self._call(method, signature, values)

    def _call(self, method, signature, values):
        if not self._session:       # touch refused on a re-created monitor
            return
        self._bus.call(RD_BUS, self._session, RD_SESSION_IFACE, method,
                       GLib.Variant(signature, values), None,
                       Gio.DBusCallFlags.NO_AUTO_START, 1000, None,
                       self._on_reply, None)
        self._in_flight += 1               # only once a reply is owed

    def _on_reply(self, bus, result, *_user_data):
        self._in_flight -= 1
        try:
            bus.call_finish(result)
        except Exception as e:
            if not self._warned:          # once, not at 120 events/s
                self._warned = True
                log(f"warning: touch event rejected by Mutter ({e})")
        # A reply frees a slot: send the newest held-back motion, if any.
        if self._pending_motion and self._in_flight < self.MAX_IN_FLIGHT:
            slot, (px, py) = next(iter(self._pending_motion.items()))
            self._send_motion(slot, px, py)


class MutterPointer:
    """Pointer mode through the RemoteDesktop session: absolute motion on
    our stream, buttons, and scrolling as whole wheel steps (the discrete
    axis call every Mutter version has). Asynchronous like the touchscreen;
    motion is coalesced while calls are unanswered."""

    MAX_IN_FLIGHT = 4
    NOTCH = 120                       # PNTR scroll units per wheel step

    def __init__(self, bus, rd_session, stream_path, width, height):
        self.description = "Mutter RemoteDesktop pointer on the virtual monitor"
        self._bus = bus
        self._session = rd_session
        self._stream = stream_path
        self._width = width
        self._height = height
        self._buttons = set()
        self._wheel_rest = [0, 0]         # vertical, horizontal
        self._warned = False
        self._worker = _DBusWorker("tandem-mutter-pointer")
        self._in_flight = 0               # worker-thread state
        self._pending_motion = None

    def move(self, x, y):
        px = min(max(x, 0.0), 1.0) * (self._width - 1)
        py = min(max(y, 0.0), 1.0) * (self._height - 1)
        self._worker.run(lambda: self._send_motion(px, py))

    def button(self, code, pressed):
        if pressed:
            self._buttons.add(code)
        elif code in self._buttons:
            self._buttons.discard(code)
        else:
            return
        self._worker.run(lambda: self._send_now(
            "NotifyPointerButton", "(ib)", (code, pressed)))

    def scroll(self, dx, dy):
        for axis, value in ((0, dy), (1, dx)):
            if not value:
                continue
            self._wheel_rest[axis] += value
            steps = int(self._wheel_rest[axis] / self.NOTCH)
            if steps:
                self._wheel_rest[axis] -= steps * self.NOTCH
                self._worker.run(lambda a=axis, s=steps: self._send_now(
                    "NotifyPointerAxisDiscrete", "(ui)", (a, s)))

    def release_all(self):
        for code in sorted(self._buttons):
            self.button(code, False)

    def retarget(self, rd_session, stream_path, width, height):
        """Send to a new session and stream from now on: the monitor was
        created anew at another size (GnomeBackend.resize). Buttons still
        down went with the old session and are forgotten."""
        self._buttons.clear()
        self._wheel_rest = [0, 0]
        self._width, self._height = width, height

        def switch():               # on the worker, after calls already queued
            self._pending_motion = None
            self._session, self._stream = rd_session, stream_path
        self._worker.run(switch)

    def close(self):
        self.release_all()
        self._worker.drain(1.0)
        self._worker.stop()

    # -- worker thread ------------------------------------------------------ #

    def _send_motion(self, px, py):
        if self._in_flight >= self.MAX_IN_FLIGHT:
            self._pending_motion = (px, py)
            return
        self._pending_motion = None
        self._call("NotifyPointerMotionAbsolute", "(sdd)",
                   (self._stream, px, py))

    def _send_now(self, method, signature, values):
        held, self._pending_motion = self._pending_motion, None
        if held:                           # the click lands where it should
            self._call("NotifyPointerMotionAbsolute", "(sdd)",
                       (self._stream, *held))
        self._call(method, signature, values)

    def _call(self, method, signature, values):
        self._bus.call(RD_BUS, self._session, RD_SESSION_IFACE, method,
                       GLib.Variant(signature, values), None,
                       Gio.DBusCallFlags.NO_AUTO_START, 1000, None,
                       self._on_reply, None)
        self._in_flight += 1

    def _on_reply(self, bus, result, *_user_data):
        self._in_flight -= 1
        try:
            bus.call_finish(result)
        except Exception as e:
            if not self._warned:
                self._warned = True
                log(f"warning: pointer event rejected by Mutter ({e})")
        if self._pending_motion and self._in_flight < self.MAX_IN_FLIGHT:
            self._send_motion(*self._pending_motion)


class MutterKeyboard:
    """Typing through the same RemoteDesktop session as touch.

    Mutter takes keysyms (NotifyKeyboardKeysym) and finds the key in the
    user's layout itself, so any character the phone sends can be typed.
    Calls go out asynchronously, in order, from their own D-Bus worker.
    """

    def __init__(self, bus, rd_session):
        self.description = "Mutter RemoteDesktop keyboard"
        self._bus = bus
        self._session = rd_session
        self._down = set()
        self._warned = False
        self._worker = _DBusWorker("tandem-mutter-keys")

    def key(self, keysym, pressed):
        if pressed:
            self._down.add(keysym)
        elif keysym in self._down:
            self._down.discard(keysym)
        else:
            return
        self._worker.run(lambda: self._bus.call(
            RD_BUS, self._session, RD_SESSION_IFACE, "NotifyKeyboardKeysym",
            GLib.Variant("(ub)", (keysym, pressed)), None,
            Gio.DBusCallFlags.NO_AUTO_START, 1000, None, self._on_reply, None))

    def release_all(self):
        for keysym in sorted(self._down):
            self.key(keysym, False)

    def retarget(self, rd_session):
        """Type into a new session from now on: the monitor was created
        anew at another size (GnomeBackend.resize), which ended the session
        this keyboard used. Keys still down went with it and are forgotten."""
        self._down.clear()

        def switch():               # on the worker, after calls already queued
            self._session = rd_session
        self._worker.run(switch)

    def close(self):
        self.release_all()
        self._worker.drain(1.0)
        self._worker.stop()

    def _on_reply(self, bus, result, *_user_data):
        try:
            bus.call_finish(result)
        except Exception as e:
            if not self._warned:
                self._warned = True
                log(f"warning: key press rejected by Mutter ({e})")


# --------------------------------------------------------------------------- #
# backend
# --------------------------------------------------------------------------- #

class GnomeBackend:
    name = "gnome"
    # The virtual monitor dies with our D-Bus connection, so --keep-output
    # can't keep it: teardown() always runs.
    honors_keep_output = False
    # The capture never gets more frames a second than this (gstreamer.py).
    max_fps = VIRTUAL_MONITOR_FPS

    def __init__(self, args):
        self.a = args
        self.bus = None
        self.session = None             # ScreenCast session path
        self.remote_desktop = None      # linked RemoteDesktop session, or None
        self.touch_problem = ""         # why remote_desktop is None
        self.stream = None              # ScreenCast stream path (touch target)
        self.node = None
        self.proc = None
        # Picks the first encoder that works and falls back to the next.
        self.encoders = EncoderSelector(args, "GNOME")
        self.connector = None
        self._before = set()
        self._touch = None              # MutterTouchscreen, once created
        self._pointer = None            # MutterPointer, once created
        self._keyboard = None           # MutterKeyboard, once created
        # apply_live (control thread) and the placement watcher can run at
        # once; two ApplyMonitorsConfig calls on one serial would fail.
        self._place_lock = threading.Lock()
        # The user's layout, restored around our monitor (issue #13).
        self._saved_layout = None
        self._layout_watch = None       # (_DBusWorker, [subscription id])
        # Every connector once our monitor is placed; None while placing.
        self._placed_connectors = None
        # The whole layout (ours included) as last placed or seen, to tell
        # a real change from the echo of our own ApplyMonitorsConfig.
        self._last_layout = None
        # Set by tandemd: restarts the encoder (see _on_monitors_changed).
        self.request_capture_restart = None
        # A restart after our own placement was asked for and no placement
        # since found the layout already right (_restart_after_own_change).
        self._own_change_restart_used = False

    @staticmethod
    def missing():
        miss = missing_pipeline_tools()
        if Gio is None:
            miss.append("python-gobject (gi)")
        return miss

    def setup(self):
        """Open a Mutter screencast session with a virtual-monitor stream.

        With touch enabled, the screencast session is linked to a new
        RemoteDesktop session, and the pair is started through the latter.
        """
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        self._before = connectors(self.bus)
        if self._saved_layout is None:      # kept across resize()
            self._saved_layout = SavedLayout.from_state(
                display_state(self.bus))
        self._own_change_restart_used = False   # a new monitor is placed
        if getattr(self.a, "touch", False):
            self._open_remote_desktop()

        session_options = {}
        if self.remote_desktop:
            session_id = _call(self.bus, RD_BUS, self.remote_desktop,
                               "org.freedesktop.DBus.Properties", "Get",
                               GLib.Variant("(ss)", (RD_SESSION_IFACE,
                                                     "SessionId")))[0]
            session_options["remote-desktop-session-id"] = GLib.Variant(
                "s", session_id)
        (self.session,) = _call(self.bus, SC_BUS, SC_PATH, SC_IFACE,
                                "CreateSession",
                                GLib.Variant("(a{sv})", (session_options,)))
        props = {"cursor-mode": GLib.Variant("u", CURSOR_EMBEDDED),
                 "is-platform": GLib.Variant("b", True)}
        (self.stream,) = _call(self.bus, SC_BUS, self.session,
                               SC_IFACE + ".Session", "RecordVirtual",
                               GLib.Variant("(a{sv})", (props,)))

        got = {}

        def on_added(_c, _s, _p, _i, _sig, params):
            got["node"] = params.unpack()[0]

        sub = self.bus.signal_subscribe(SC_BUS, SC_IFACE + ".Stream",
                                        "PipeWireStreamAdded", self.stream,
                                        None, Gio.DBusSignalFlags.NONE,
                                        on_added)
        if self.remote_desktop:
            # A linked screencast session is started through its
            # RemoteDesktop session (as gnome-remote-desktop does).
            _call(self.bus, RD_BUS, self.remote_desktop, RD_SESSION_IFACE,
                  "Start")
        else:
            _call(self.bus, SC_BUS, self.session, SC_IFACE + ".Session",
                  "Start")
        ctx = GLib.MainContext.default()
        deadline = time.monotonic() + 10
        while "node" not in got and time.monotonic() < deadline:
            ctx.iteration(False)
            time.sleep(0.01)
        self.bus.signal_unsubscribe(sub)
        if "node" not in got:
            raise RuntimeError("Mutter never announced the PipeWire stream")
        self.node = got["node"]
        log(f"mutter virtual monitor stream on pipewire node {self.node}")
        self._watch_layout_changes()

    def _watch_layout_changes(self):
        """Follow changes the user makes to the layout while we run.

        Without this, a layout chosen in Settings after Tandem started would
        be undone the next time our monitor is placed (a capture restart or
        a live side/scale change), back to the one saved in setup().
        """
        worker, subscription, bus = (_DBusWorker("tandem-monitor-layout"),
                                     [], self.bus)

        def subscribe():   # on the worker: signals arrive on its main loop
            subscription.append(bus.signal_subscribe(
                DC_BUS, DC_IFACE, "MonitorsChanged", DC_PATH, None,
                Gio.DBusSignalFlags.NONE, self._on_monitors_changed))
        worker.run(subscribe)
        self._layout_watch = (worker, subscription)

    def _stop_watching_layout(self):
        """Unsubscribe and end the worker. Both run on the worker, after its
        subscribe(), so the subscription is never missed; each watch keeps
        its own id, so a resize's new watch is never the one removed."""
        if self._layout_watch is None:
            return
        (worker, subscription), self._layout_watch = self._layout_watch, None
        bus = self.bus
        worker.run(lambda: [bus.signal_unsubscribe(s) for s in subscription])
        worker.stop()

    def _on_monitors_changed(self, *_signal):
        """The display settings changed while we stream.

        Two things follow, once our monitor is placed (changes while it is
        being placed are Mutter's and ours) and only for a real change (not
        the echo of our own placement):

        * When no monitor came or went, the change is the user's, made in
          Settings, so it becomes the saved layout and later placements
          keep it. A monitor appearing or leaving is when Mutter puts in its
          default layout, which must never be saved as the user's.
        * The encoder is restarted. Mutter renegotiates every screen-cast
          stream after a change, and from GNOME 50 a virtual monitor's
          stream sends no frame after that: the phone stays connected but
          its picture freezes. A new pipeline on the same stream gets frames
          again.
        """
        placed = self._placed_connectors
        if placed is None:
            return
        try:
            state = display_state(self.bus)
        except Exception:
            return
        with self._place_lock:
            seen = SavedLayout.from_state(state)
            if seen == self._last_layout:
                return
            self._last_layout = seen
            if {spec[0] for spec, _modes, _props in state[1]} == placed:
                self._saved_layout = SavedLayout.from_state(
                    state, leave_out={self.connector})
        if self.request_capture_restart:
            log("display settings changed; restarting capture so the phone "
                "keeps getting frames")
            self.request_capture_restart()

    def _open_remote_desktop(self):
        """Create the RemoteDesktop session touch input needs (best effort)."""
        try:
            (self.remote_desktop,) = _call(self.bus, RD_BUS, RD_PATH, RD_IFACE,
                                           "CreateSession")
        except Exception as e:
            self.remote_desktop = None
            self.touch_problem = ("GNOME refused a remote-desktop session "
                                  f"({e})")
            log(f"touch input: {self.touch_problem}; streaming without it")

    def create_touch_surface(self):
        if not self.remote_desktop:
            raise RuntimeError(self.touch_problem
                               or "touch input is turned off on the computer")
        self._touch = MutterTouchscreen(self.bus, self.remote_desktop,
                                        self.stream, self.a.width,
                                        self.a.height)
        return self._touch

    def resize(self, width, height):
        """Create the virtual monitor anew at width x height (device_fit.py);
        the encoder is stopped, and tandemd has set args.width/height.

        A new monitor rather than new caps on the old one: whether a running
        Mutter virtual monitor follows a renegotiated size differs between
        GNOME versions, and a new one gets the size it is asked for on every
        version. Mutter moves the windows that were on it to the other
        monitors.

        Touch, the pointer and the keyboard all go through the remote-desktop
        session, which ends with the old monitor, so each is pointed at the
        new session. Without this, typing and pointer mode stopped working
        after the phone turned the monitor to portrait.
        """
        self._stop_session()
        self.connector = None
        self.setup()
        if self._touch:
            self._touch.retarget(self.remote_desktop, self.stream,
                                 width, height)
        if self._pointer:
            self._pointer.retarget(self.remote_desktop, self.stream,
                                   width, height)
        if self._keyboard:
            self._keyboard.retarget(self.remote_desktop)

    def create_pointer(self):
        if not self.remote_desktop:
            raise RuntimeError(self.touch_problem
                               or "GNOME gave no remote-desktop session")
        self._pointer = MutterPointer(self.bus, self.remote_desktop,
                                      self.stream, self.a.width, self.a.height)
        return self._pointer

    def create_keyboard(self):
        if not self.remote_desktop:
            raise RuntimeError(self.touch_problem
                               or "GNOME gave no remote-desktop session")
        self._keyboard = MutterKeyboard(self.bus, self.remote_desktop)
        return self._keyboard

    def start_capture(self):
        """Start the encoder on our PipeWire node; returns its H.264 stream.

        Safe to call again after stop_capture() (or after gst-launch exited
        on its own, e.g. a renegotiation) within one session: the virtual
        monitor and touch session belong to setup()/teardown(), not to this.
        """
        self.stop_capture()                 # never two encoders on one node
        with self._place_lock:              # placed anew below
            self._placed_connectors = None
        proc, stream = self.encoders.start(self.node)
        self.proc = proc
        # The placement thread gets *this* process: after a restart,
        # self.proc is the next one and the old thread must finish with the
        # old one.
        threading.Thread(target=self._place_when_ready, args=(proc,),
                         daemon=True).start()
        return stream

    def _place_when_ready(self, proc):
        """Wait for Mutter to add the monitor (after caps negotiate), place it.

        Keeps watching for a few seconds after that: on a capture restart
        Mutter may drop the old virtual monitor and add a new one (possibly
        under a new connector name, at its default spot) once the new
        pipeline negotiates. place_monitor sends nothing when the monitor is
        already in place, so re-checking is free of flicker. The placement
        counts as done (_settled) only when that window ends.

        Everything here belongs to `proc`: once the encoder was restarted,
        self.proc is the next one and this thread stops without touching
        anything shared.
        """
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        deadline = time.monotonic() + 15
        settle_until = None
        sent_change = False
        error = None
        while time.monotonic() < deadline and proc.poll() is None:
            if proc is not self.proc:
                return
            if settle_until and time.monotonic() > settle_until:
                self._settled(proc, bus, sent_change)
                return
            new = connectors(bus) - self._before
            if new:
                connector = (self.connector if self.connector in new
                             else sorted(new)[0])
                if connector != self.connector:
                    self.connector = connector
                    log(f"virtual monitor appeared as {connector}")
                # Errors are expected while Mutter is still adding it to
                # the layout; only the last one is worth reporting.
                changed, error = self._place(self.a.side, self.a.scale, bus)
                if error is None:
                    settle_until = settle_until or time.monotonic() + 5
                    if changed:
                        sent_change = True
                        self._restart_after_own_change()
            time.sleep(0.25)
        if settle_until is None and proc.poll() is None:
            log("warning: could not place virtual monitor "
                f"({error or 'it never appeared in DisplayConfig'})")

    def _settled(self, proc, bus, sent_change):
        """Placement for `proc` is done: from now on display changes are
        handled (_on_monitors_changed). A pipeline that sent no change at
        all found the layout right, so a later change of ours may restart
        the encoder again (_restart_after_own_change)."""
        state = display_state(bus)
        with self._place_lock:
            if proc is not self.proc:       # restarted meanwhile
                return
            if not sent_change:
                self._own_change_restart_used = False
            self._last_layout = SavedLayout.from_state(state)
            self._placed_connectors = {spec[0] for spec, _m, _p in state[1]}

    def apply_live(self, side, scale, bus=None):
        if not self.connector:
            return False
        changed, error = self._place(side, scale, bus)
        if error:
            log(f"warning: could not place virtual monitor ({error})")
        elif changed:
            self._own_change_restart_used = False  # asked for by the user
            self._restart_after_own_change()
        return error is None

    def _restart_after_own_change(self):
        """Restart the encoder after our own ApplyMonitorsConfig.

        It is a display change like any other: on GNOME 50 the stream then
        loses frames (a third of them in testing) or stops, exactly as after
        a change in Settings (_on_monitors_changed). Asked for once: if the
        restarted capture has to change the layout again (a Mutter that makes
        a new monitor for a new pipeline), there is no second restart, so
        restarts can't loop. Allowed again once a whole placement window
        passes without a change (_settled), or by a live change (apply_live).
        """
        if self._own_change_restart_used or not self.request_capture_restart:
            return
        self._own_change_restart_used = True
        log("restarting capture after placing the monitor, so the phone "
            "gets every frame")
        self.request_capture_restart()

    def _place(self, side, scale, bus=None):
        """place_monitor under the lock: (True if it sent a change, None),
        or (False, the error)."""
        try:
            with self._place_lock:
                bus = bus or Gio.bus_get_sync(Gio.BusType.SESSION, None)
                changed = place_monitor(bus, self.connector, side, scale,
                                        self._saved_layout)
                self._last_layout = SavedLayout.from_state(display_state(bus))
        except Exception as e:
            return False, e
        if changed:
            log(f"placed {self.connector} side={side} scale={scale}")
        return changed, None

    def stop_capture(self):
        """Stop the encoder only (the virtual monitor stays). Idempotent."""
        proc, self.proc = self.proc, None
        stop_pipeline(proc)

    def teardown(self):
        """Stop the session, then put the user's layout back (issue #13)."""
        connector = self.connector
        self._stop_session()
        if self.bus and self._saved_layout:
            self._restore_users_layout(connector)

    def _restore_users_layout(self, connector):
        """Once Mutter has removed our monitor, give the others the layout
        the user last chose (restore_layout says why that's needed)."""
        deadline = time.monotonic() + 3
        while connector in connectors(self.bus):
            if time.monotonic() > deadline:
                return                      # still there: leave it to Mutter
            time.sleep(0.1)
        try:
            if restore_layout(self.bus, self._saved_layout):
                log("put your monitor layout back")
        except Exception as e:
            log(f"warning: could not put your monitor layout back ({e})")

    def _stop_session(self):
        """Stop the session: Mutter removes the monitor and rehomes windows.

        A linked pair is stopped through the RemoteDesktop session.
        """
        self._placed_connectors = None
        self._stop_watching_layout()
        if self.bus and self.session:
            try:
                if self.remote_desktop:
                    _call(self.bus, RD_BUS, self.remote_desktop,
                          RD_SESSION_IFACE, "Stop")
                else:
                    _call(self.bus, SC_BUS, self.session,
                          SC_IFACE + ".Session", "Stop")
            except Exception:
                pass
            self.session = self.remote_desktop = None
            log("stopped mutter screencast session (virtual monitor removed)")
