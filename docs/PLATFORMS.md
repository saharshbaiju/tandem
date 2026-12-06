# Tandem on each desktop and distribution

The daemon picks a **backend** based on the running session:

| Session | Detected by | Backend |
| --- | --- | --- |
| Hyprland | `$HYPRLAND_INSTANCE_SIGNATURE` | `hyprland` |
| KDE Plasma on Wayland (Arch, CachyOS, Fedora KDE, Kubuntu, KDE neon, Debian and others) | `$XDG_CURRENT_DESKTOP` contains `KDE`, and `$WAYLAND_DISPLAY` is set | `kde` (see [below](#kde-plasma)) |
| GNOME on Wayland (Ubuntu, Fedora Workstation and similar) | `$XDG_CURRENT_DESKTOP` contains `GNOME`, and `$WAYLAND_DISPLAY` is set | `gnome` |
| KDE Plasma or GNOME on X11 | `$XDG_CURRENT_DESKTOP` alone | Not supported, because virtual monitors need Wayland. The TUI says so and explains how to switch |
| Sway and others | None | Not yet. See the roadmap in the README |

Hyprland's own IPC variable (`HYPRLAND_INSTANCE_SIGNATURE`) counts for more
than the desktop name. When only `$XDG_CURRENT_DESKTOP` names Hyprland (from
ssh, say), the Hyprland backend is still picked.

To override the detected backend, use *Configure → Desktop backend* in the TUI,
or the `--backend` option on the daemon. The TUI's **Dependencies** screen shows
exactly what is missing for your distribution and backend. Press `i` to install
it with pacman, apt, dnf or zypper. CachyOS, EndeavourOS, Manjaro and other
Arch derivatives use the Arch package names, Kubuntu, KDE neon and Linux Mint
the Debian ones, and openSUSE Tumbleweed, Slowroll and Leap their own. On other
distributions the screen lists the packages and you install them yourself.

---

## Arch Linux with Hyprland

```bash
sudo pacman -S --needed hyprland wf-recorder python
# Hardware encoding, chosen by the GPU Hyprland renders on (x264 on the CPU otherwise):
sudo pacman -S --needed intel-media-driver   # Intel (Broadwell and newer); libva-intel-driver for older
sudo pacman -S --needed libva-mesa-driver    # AMD. NVIDIA: nvidia-utils provides NVENC
sudo pacman -S --needed libva-utils android-tools   # optional: VA-API probe, phone size via adb
```

- Hyprland 0.55 and later (Lua config parser) and older versions are both
  supported. The daemon detects which one is running (`hyprctl eval`, or the
  legacy `hyprctl keyword` and `hyprctl dispatch`) and logs `Hyprland config
  dialect: …`.
- **Tandem never modifies your existing monitors.** It only writes rules for its
  own output, `EXT-1`. The phone is placed with `auto-right` (or `auto-left`,
  `auto-up`, `auto-down`), which Hyprland lays out after your monitors, so your
  laptop screen and any external monitors keep their mode, scale and position.
  When that leaves the phone touching no monitor, `auto-center-<side>` is tried.
  On Hyprland older than 0.46, a phone below the main screen would overlap it,
  so it goes to the right instead, with a warning in the log.
- Saving your Hyprland config, or plugging in a monitor, is handled while
  streaming. The daemon follows Hyprland's event socket and re-applies the
  phone's mode, scale, side, workspace and touch mapping (`re-applied … after a
  Hyprland config reload or monitor change` in the log).
- Started from ssh or a systemd user service without
  `HYPRLAND_INSTANCE_SIGNATURE`, Tandem uses the one running Hyprland session.
  With several sessions it warns and asks you to run it inside the session.
- The encoder runs on the GPU that Hyprland renders on, which is the first entry
  of `AQ_DRM_DEVICES` (else the boot GPU). The daemon logs one `encoder: …` line
  for each one it tries, in this order:

  | Hyprland renders on | Encoders tried, best first |
  | --- | --- |
  | NVIDIA | NVENC through xdg-desktop-portal-hyprland + GStreamer (zero-copy) → NVENC through wf-recorder → on a hybrid laptop, the AMD or Intel GPU's VA-API through xdph + GStreamer → x264 → OpenH264 |
  | AMD or Intel (laptops without a dedicated GPU, desktops) | VA-API through wf-recorder, zero-copy (DMA-BUF) on that GPU → VA-API through xdph + GStreamer → x264 → OpenH264 |

  NVENC needs the proprietary NVIDIA driver, because NVIDIA's VA-API driver
  cannot encode. The xdph paths need
  `xdg-desktop-portal-hyprland gst-plugin-pipewire gst-plugins-base gst-plugins-bad python-gobject`
  (and `gst-plugin-va` for VA-API where the distribution splits it out). The
  installer adds them. Without them, NVIDIA capture falls back to wf-recorder,
  which makes the main screen stutter. VA-API uses the GPU's render node with
  the matching `LIBVA_DRIVER_NAME`, whatever the session exports. Every hardware
  encoder comes before the CPU: at the same bitrate it gives a sharper picture
  and costs no CPU.

  To force a choice, use `--encoder h264_nvenc`, `--encoder h264_vaapi`,
  `--encoder libx264` or `--encoder libopenh264` (the TUI's Configure →
  Encoder offers OpenH264 only when your ffmpeg has it; many distribution
  builds leave it out, and asking for it then logs `this ffmpeg has no
  libopenh264 … using libx264`). Choosing `h264_nvenc` (NVENC in the TUI's
  settings) still takes the zero-copy path first and uses wf-recorder only
  when the portal is missing. Before this, NVENC chosen by name always went
  through wf-recorder, and Hyprland copied every frame on its render thread:
  measured at 2772×1280, 120 Hz, its CPU use climbed from 61 % to 93 % within
  5 minutes, and the stream fell from 47 to 29 Mbit/s. `--device` names the
  GPU for VA-API: any of its nodes works (`/dev/dri/card1`,
  `/dev/dri/renderD128`, a `/dev/dri/by-path/…` link); Tandem uses its render
  node, because wf-recorder only shares frames zero-copy when it gets exactly
  the compositor's render node path. If `--device` is a GPU without VA-API
  encode (for example the NVIDIA one), the first AMD or Intel GPU is used.

  **VA-API on a hybrid laptop.** When Hyprland renders on NVIDIA and VA-API is
  on the AMD or Intel iGPU, wf-recorder can't share frames with it
  (`compositor running on different device, disabling DMA-BUF`) and would
  have to upload them with ffmpeg's `hwupload`. wf-recorder 0.6 only gives
  its filters a GPU after the filter graph is parsed, and FFmpeg 8 and newer
  refuse `hwupload` without one while parsing (`A hardware device reference
  is required to upload frames to`), so this never works with FFmpeg 8+.
  Tandem logs `VA-API on … isn't the GPU Hyprland renders on …; … so VA-API
  runs through xdph + GStreamer` and encodes with GStreamer's `vah264enc` on
  that GPU instead (frames go through system memory, the same copy
  wf-recorder's NVENC path costs). With FFmpeg 7.1 or older, wf-recorder with
  `hwupload` is kept as the next fallback.

  Not offered: `h264_amf` needs AMD's proprietary AMF runtime
  (`libamfrt64.so.1`), which Mesa systems don't have; `h264_vulkan` and
  `h264_qsv` can't get a device from wf-recorder (`Failed to configure graph
  filter: Function not implemented`).

  If the hardware encoder fails to start, meaning it exits or produces nothing
  for 4 s, the daemon moves to the next one. On Intel with
  `intel-media-driver`, the older `i965` driver (`libva-intel-driver`) is tried
  next if it is installed, for GPUs older than Broadwell. The TUI's
  Dependencies screen lists the VA-API driver your GPU needs
  (`intel-media-driver` or `libva-mesa-driver`) as optional.
- **Frame rate follows the phone on Hyprland.** The headless output's mode is
  `WxH@fps`, and Hyprland renders it at that refresh rate, which is the rate
  capture gets frames at. When the phones agree on a lower rate than the FPS
  setting (the frame-rate agreement, `frame_rate.py`), the output gets the new
  mode before the encoder starts again, in the same mode change as a *Fit to
  device* resize when both happen together.
- **Frame rate and bitrate on Hyprland.** wf-recorder opens every encoder with
  a 1/1000000 time base and no frame rate. x264, VA-API and OpenH264 take the
  frame rate from the time base, so they believed the stream was 1,000,000
  fps and gave each frame about bitrate / 1,000,000 bits (x264 logs `MB rate
  (13920000000) > level limit`). wf-recorder's `-B` flag only labels its own
  input and never reaches the encoder. Tandem now adds
  `settb=1/<fps>,setpts=…` to wf-recorder's `-F` filter for every encoder, so
  the encoder budgets bitrate / fps per frame; `setpts` keeps every timestamp
  strictly increasing, since the muxer drops a frame whose timestamp repeats.
  Measured on a 2772×1280 desktop at 20 Mbit/s and 30 fps with x264:

  | | Before | After |
  | --- | --- | --- |
  | H.264 level x264 chose | 6.2 | 5.0 |
  | Keyframes | 263 KB, then 10.5 KB each | 256-286 KB each |
  | Bitrate with a scrolling terminal | 0.21 Mbit/s | 2.87 Mbit/s over the same 20 s run |

  The bitrate depends on how much moves on the screen: a separate 10 s run
  (the retry without the BT.709 setting) reached 10.3 Mbit/s. The level and
  the keyframe sizes are what show the fix.

  NVENC was not affected (it ignores the time base). The xdph + GStreamer
  paths had the same kind of problem: xdph announces `framerate=0/1`, so
  NVENC budgeted for a guessed rate; it now gets the stream's rate too
  (average frame 39 → 83 KB at 30 fps and 20 Mbit/s: twice the detail).
- If the encoder exits mid-session (a driver hiccup, a GPU reset), the daemon
  restarts it and the phone stays connected. The log shows `the encoder exited;
  restarting capture`, then `capture restarted`.
- Scales are snapped to the nearest value Hyprland accepts for the resolution, in
  whole logical pixels. For example, 1.5 becomes 1.333 at 2772×1280.
- The phone gets one workspace of its own, and your workspaces and workspace
  rules are left alone. Its number is chosen at start, above every workspace and
  numeric workspace rule you have, and 11 or higher. The log shows it
  (`workspace 11 -> EXT-1`). To move a window to the phone, send it to that
  workspace, or drag it across the edge. Any workspace you move onto the phone
  works too. On disconnect, the phone's workspaces move back to your main
  monitor.
- **Touch input** needs a one-time setup. The phone's touches are replayed through
  a virtual touchscreen in `/dev/uinput`, which is root-only on a standard Arch
  install. The installer offers to add a udev rule that gives access to the user
  logged in at the seat. Alternatively, start Tandem from `tandem` and press **t**
  when the live view says *Touch: needs one-time setup*. This is what it runs,
  with sudo:

  ```bash
  echo 'KERNEL=="uinput", SUBSYSTEM=="misc", TAG+="uaccess", OPTIONS+="static_node=uinput"' \
      > /etc/udev/rules.d/70-tandem-uinput.rules
  echo uinput > /etc/modules-load.d/tandem-uinput.conf
  modprobe uinput && udevadm control --reload \
      && udevadm trigger --name-match=/dev/uinput && udevadm settle
  ```

  If you are already in the `input` group and `/dev/uinput` is writable by that
  group (ydotool's package sets this up), nothing is needed. The device is called
  `tandem-touch`. `hyprctl devices` lists it under touch while streaming. It is
  mapped onto `EXT-1` with `hl.device({ name = "tandem-touch", output = "EXT-1" })`.
- **Typing and pointer mode** use the same `/dev/uinput` access, so the setup
  above covers them. While streaming, `hyprctl devices` also lists a keyboard
  called `tandem-keyboard` and a mouse called `tandem-pointer`. The keyboard
  types in your Hyprland layout: the daemon reads `input:kb_layout`,
  `kb_variant`, `kb_options` and `kb_model` with `hyprctl getoption` when it
  starts and looks each character up in the first layout (libxkbcommon). A
  character that layout has no key for is skipped, and the log says so once.
  The pointer is not mapped to `EXT-1`: it spans your whole layout, and the
  daemon turns a point on the phone into the matching point in it, so the
  pointer lands on the phone's monitor.

## Ubuntu (22.04 and newer, GNOME)

```bash
sudo apt install python3-gi gstreamer1.0-tools gstreamer1.0-pipewire \
    gstreamer1.0-plugins-base gstreamer1.0-plugins-bad gstreamer1.0-plugins-ugly
# Optional hardware encoding (Intel or AMD):
sudo apt install gstreamer1.0-vaapi        # or, on 24.04 and newer, the va plugin in plugins-bad
sudo apt install adb                       # optional: the USB link through adb
```

- Log in with the **"Ubuntu"** session, which runs Wayland. Do not use "Ubuntu on
  Xorg". The option is the gear icon on the login screen. NVIDIA machines
  sometimes default to Xorg, and the TUI tells you when that happens.
- `gstreamer1.0-plugins-ugly` provides `x264enc`. When a working VA-API driver is
  present, `vah264enc` is used instead.

## Fedora Workstation (36 and newer, GNOME)

```bash
sudo dnf install python3-gobject gstreamer1 pipewire-gstreamer \
    gstreamer1-plugins-base gstreamer1-plugins-bad-free gstreamer1-plugin-openh264
sudo dnf install android-tools             # optional
```

- `gstreamer1-plugin-openh264` comes from the **fedora-cisco-openh264** repository,
  which is enabled by default on Workstation. Cisco hosts those RPMs itself, and
  its mirror is sometimes slow or unreachable. If the download fails, retry with
  `sudo dnf install --setopt=retries=20 …`.
- Fedora's Mesa ships with H.264 *encoding* disabled, for patent reasons. The
  VA-API path is therefore not available out of the box. For hardware encoding, or
  for x264, enable **RPM Fusion** and install `mesa-va-drivers-freeworld` (AMD or
  Intel) or `gstreamer1-plugins-ugly` (x264). The backend picks the best encoder
  that is available, and moves on to the next one if it can't start.

## KDE Plasma

KDE Plasma support is stable since **0.7.0** (it was a beta in 0.7.0-beta.1).
It passes the automated tests against real KWin 6.7.5 and 6.8.2 (see *How the
KDE backend works*) and runs on real Plasma desktops. Report problems in
[GitHub issues](https://github.com/saharshbaiju/tandem/issues), with your
distribution and the output of `kwin_wayland --version`.

The default install command works on every distribution below:

```bash
curl -fsSL https://raw.githubusercontent.com/saharshbaiju/tandem/main/install.sh | bash
```

The sections below list the packages it installs, for installing by hand.

## KDE Plasma on Arch, CachyOS, EndeavourOS and Manjaro

```bash
sudo pacman -S --needed libkscreen gcc pkgconf wayland gstreamer gst-plugin-pipewire \
    gst-plugins-base gst-plugins-bad gst-plugins-ugly openssl
sudo pacman -S --needed android-tools    # optional: "Match connected phone"
```

- Log in to the **Plasma (Wayland)** session, the default on Plasma 6.
- `libkscreen` provides `kscreen-doctor`, which places and scales the phone's
  monitor. It is already installed with Plasma.
- `gcc`, `pkgconf` and `wayland` build Tandem's small KWin helper (see *How the
  KDE backend works*). The installer and the first start build it, which takes
  a second or two, and it is rebuilt only when Tandem's copy of its sources
  changes. Once it is built, the compiler is no longer needed.
- `gst-plugins-ugly` provides `x264enc`. With a working VA-API driver
  (`intel-media-driver` or `libva-mesa-driver`), `vah264enc` from
  `gst-plugins-bad` is used instead.
- CachyOS, EndeavourOS and Manjaro need nothing special: they are detected as
  Arch.

## Fedora KDE (Plasma 6)

```bash
sudo dnf install libkscreen gcc pkgconf-pkg-config wayland-devel gstreamer1 \
    pipewire-gstreamer gstreamer1-plugins-base gstreamer1-plugins-bad-free \
    gstreamer1-plugin-openh264 openssl
sudo dnf install android-tools             # optional
```

- The H.264 encoder is OpenH264, as on Fedora Workstation: the plugin needs
  `libopenh264` from the **fedora-cisco-openh264** repository, which is
  enabled by default. For x264 or VA-API encoding, see the RPM Fusion note
  under *Fedora Workstation*.
- Fedora 43 ships Plasma 6.7 (tested with KWin 6.7.5), which needs the helper's
  desktop entry and has KDE bug 527747. Both are handled by Tandem; see
  *How the KDE backend works*.

## Kubuntu, KDE neon and Debian with KDE Plasma

```bash
sudo apt install libkscreen-bin gcc pkgconf libwayland-dev libwayland-bin \
    gstreamer1.0-tools gstreamer1.0-pipewire gstreamer1.0-plugins-base \
    gstreamer1.0-plugins-bad gstreamer1.0-plugins-ugly openssl
sudo apt install adb                       # optional
```

- `kscreen-doctor` is in `libkscreen-bin` on Plasma 6 (Debian 13, Kubuntu 25.04
  and newer, KDE neon) and in `libkf5screen-bin` on Plasma 5.27 (Kubuntu 24.04).
  The Dependencies screen picks the right one by which libkscreen is installed.
- Tandem is tested on Plasma 6 (KWin 6.7 and 6.8). Plasma 5.27
  should work, and the helper builds there, but it has not been tested.
- Choose the **Plasma (Wayland)** session on the login screen. Kubuntu 24.04
  still offers *Plasma (X11)*, which does not work: the TUI says so.

## openSUSE (Tumbleweed, Slowroll and Leap)

openSUSE is detected (from `ID_LIKE=suse` in `/etc/os-release`), so the
installer and the Dependencies screen install with `zypper` and use
openSUSE's package names. By hand, for KDE Plasma 6:

```bash
sudo zypper install libkscreen6-plugin gcc pkgconf-pkg-config wayland-devel \
    gstreamer-utils gstreamer-plugin-pipewire gstreamer-plugins-base \
    gstreamer-plugins-bad openssl
sudo zypper install android-tools          # optional
```

For GNOME, `python3-gobject` instead of the first four (`libkscreen6-plugin`
to `wayland-devel`). For Hyprland, `hyprland wf-recorder`.

- `kscreen-doctor` is in `libkscreen6-plugin`, and `gst-launch-1.0` in
  `gstreamer-utils`.
- The CPU encoder is OpenH264. It is built into `gstreamer-plugins-bad`, and
  its library comes from the **openh264** repository
  (`codecs.opensuse.org/openh264`), which Tumbleweed enables by default.
  openSUSE's own repositories have no x264; it is in Packman.
- openSUSE's Mesa has H.264 *encoding* switched off, like Fedora's. For
  hardware encoding on AMD or Intel, install Mesa (with `Mesa-libva`) from
  Packman. Tandem's log says so when it falls back to the CPU. NVIDIA GPUs use
  NVENC from `gstreamer-plugins-bad`.
- **Firewall:** firewalld is on by default and its `public` zone doesn't open
  port 5000, so Wi-Fi and USB tethering need it opened: press `f` in the live
  view (it runs `firewall-cmd` with sudo). openSUSE's polkit rules ask for the
  root password for every firewalld query, even a read-only one. Tandem
  therefore never asks firewalld when polkit would want a password (it checks
  first with `pkcheck`, which never prompts) and reads the saved zone in
  `/etc/firewalld` instead. Tandem 0.9.2 and older put up a password dialog
  each time the TUI started (issue #14). A USB cable with USB debugging doesn't go
  through the firewall.

## Other distributions

The installer and the Dependencies screen know the package names for Arch,
Fedora, Debian/Ubuntu, openSUSE and their derivatives. Elsewhere they list what
is missing by its Arch name, and you install the equivalent yourself. For KDE
Plasma that is `kscreen-doctor`, a C compiler, `pkg-config`, `wayland-scanner`
and the libwayland-client headers, `gst-launch-1.0` with the PipeWire, base,
bad and an H.264 encoder plugin (x264 or OpenH264), and `openssl`.

---

## How the GNOME backend works

1. It opens a session on Mutter's private ScreenCast D-Bus API and calls
   `RecordVirtual` with `cursor-mode = embedded`, which draws the pointer into the
   frames, and `is-platform = true`, which makes it a real extended monitor rather
   than a mirror.
2. It calls `Start` on the session. Mutter then announces a PipeWire node.
3. `gst-launch-1.0 pipewiresrc path=<node> ! video/x-raw,width=W,height=H ! …`
   connects. The **caps set the monitor's resolution**. Mutter creates a W×H
   monitor, with a connector such as `Meta-0`, as soon as the format is negotiated.
4. The daemon notices the new connector in `DisplayConfig.GetCurrentState` and
   calls `ApplyMonitorsConfig` with the *temporary* method, to place it on the
   configured side of the primary monitor and set its scale. Adding a monitor
   makes GNOME reset every other monitor to its default layout (preferred mode,
   often 60 Hz, default scale, no rotation, side by side). So the daemon saves
   your layout before step 1 and sends it back here: mode and refresh rate,
   scale, rotation, primary flag and position, plus underscanning, HDR
   (`color-mode`) and RGB range. If the spot beside the primary is taken, the
   phone goes to the outer edge of the layout on that side. Nothing is sent
   when the layout is already right. The daemon keeps checking for a few
   seconds, because Mutter sometimes re-creates the monitor under a new
   connector name. Live side or scale changes from the TUI repeat this step
   without restarting the stream.
5. H.264 from the encoder goes through `h264parse`, which puts SPS and PPS before
   every keyframe, into a pipe. From there it is the same daemon as on Hyprland.

**Touch input** needs no setup on GNOME. Before step 1, the daemon creates a
session on Mutter's RemoteDesktop D-Bus API and links the ScreenCast session to
it with `remote-desktop-session-id`. In step 2, the pair is started through the
RemoteDesktop session. Touches are injected with `NotifyTouchDown`, `NotifyTouchMotion`
and `NotifyTouchUp` on the virtual monitor's stream, in its pixel coordinates.
Mutter creates its virtual touchscreen on the first touch, so the seat advertises
touch only from then on. The first tap itself is still delivered. If the
RemoteDesktop session cannot be created, video still works, and the phone shows
why touch is off.

**Typing and pointer mode** use the same RemoteDesktop session, so they need no
setup either. Keys go to `NotifyKeyboardKeysym`: Mutter finds the key in your
keyboard layout itself, so any character the phone sends can be typed. Pointer
mode uses `NotifyPointerMotionAbsolute` on the virtual monitor's stream,
`NotifyPointerButton` and `NotifyPointerAxisDiscrete` (whole wheel steps).
Without a RemoteDesktop session there is no typing or pointer mode. Both are
implemented but not yet tested on real hardware.

**Tested.** On Ubuntu 24.04 (Mutter 46, headless, in Docker), the virtual monitor
appears as `Meta-1`. It is placed on the configured side, and H.264 from x264enc
reaches the client and decodes. Fedora 42 (Mutter 48) passes the same run with
openh264. On 2026-10-16, touch was tested on both: taps and drags from a paired
client reach a Wayland window on the virtual monitor (`wev` shows `wl_touch`
down, motion and up at the expected positions). Two fingers get separate IDs. A
finger left down when the client disconnects is lifted. A client with the wrong key
injects nothing.

On 2026-12-01, issue #13 was tested on Fedora 44 (Mutter 50.6) and Fedora 43
(Mutter 49.8), headless in Docker with two monitors, the real daemon and
OpenH264. The test set one monitor to scale 1.25, the other rotated, on the left
and primary. Before the fix, starting Tandem undid the rotation and moved the
monitors, and on Mutter 50 a layout change in the middle of a session froze the
stream (54 KB of video while the pointer moved, then 41 bytes). With the fix, the
layout is the same before, during and after Tandem. A change made during the
session is kept, and stays after Tandem stops. The stream keeps every frame (33
of 33 a second while the pointer moves), with exactly one capture restart after
placing and one after the change. The same run found that on PyGObject 3.54
(Fedora 43) every touch, key and pointer event was dropped, because the D-Bus
worker's callback raised `TypeError`. That is fixed too.

When the daemon exits for any reason, its D-Bus connection closes. Mutter then
removes the monitor and moves its windows back. Nothing needs cleaning up.

`pipewiresrc keepalive-time=1000` resends the last frame every second when the
desktop is idle, because Mutter only sends frames when something changes. It is
only set where the installed PipeWire plugin has the property.

Each encoder gets a rate-control buffer of two frames where its GStreamer element
has one, with a minimum of 250 ms so keyframes stay sharp (Hyprland uses the
same minimum). NVENC gets a minimum of 100 ms instead: it already looked right
with two frames, and a shorter keyframe burst is less delay on Wi-Fi. `vah264enc` and `vah264lpenc` get at least 500 ms: they reject
anything smaller and silently used their own 2 s instead before 0.9.3. This
limits bursts while allowing sharp keyframes; the buffer setting is a
rate-control budget, not a measured end-to-end delay. Every encoder is also
told the stream's frame rate (`capssetter`), because PipeWire announces a
variable rate: before 0.9.3, `vah264enc` (AMD, Intel) and `nvh264enc` assumed
30 fps and so sent twice the bitrate chosen in Configure at 60 fps, and four
times at 120, which can fill a Wi-Fi link and delay the picture. OpenH264 now
runs in its sharper camera mode, which needs that rate. A keyframe comes every
`max(gop, fps)` frames, at least once a second, as on Hyprland.

The capture itself follows the rate too. Mutter and KWin send frames at their
own rate (KWin's virtual output runs at 60 Hz whatever the FPS setting), so a
30 fps stream used to get 60 frames a second, each budgeted at bitrate/30:
twice the chosen bitrate, which backed the link up until the daemon dropped
video and resynced, every few seconds. Below 60 fps the capture caps now carry
`max-framerate=<fps>/1`, which PipeWire hands the compositor as the stream's
maximum rate (both compositors implement it; not yet checked on a real GNOME
or KDE session). At 60 and above it is left out, because compositors offer at
least 60 and a higher cap than one offers would fail to negotiate. If a
compositor refuses the cap anyway, the retry without the BT.709 colour setting
drops it too (the log says *… with the BT.709 colour setting and the
frame-rate cap; retrying it without*). Above 60 there is nothing to gain:
the virtual monitors send at most 60 frames a second, so the daemon streams at
most 60 fps on GNOME and KDE (`VIRTUAL_MONITOR_FPS`) and says so in the log.
Labelling the encoder 120 fps while 60 frames come would spend half the
chosen bitrate. The FPS is also the most the stream runs
at: a phone whose display or decoder can't use that many lowers it (see
*The stream runs below the FPS I set* in Troubleshooting).
The encoder runs in its own process session, so Ctrl+C in the terminal cannot
stop capture behind the daemon's back. Touches go to Mutter on their own thread
and never hold up the video. The daemon's GOP replay gives a phone that connects
to an idle desktop a picture at
once.

**Display settings.** While Tandem runs, the virtual monitor appears in *Settings
→ Displays* like any other monitor. You can drag it there too. Placement made by
Tandem is temporary. It never changes `~/.config/monitors.xml`.

Changes you make in *Settings → Displays* while Tandem runs are kept: Tandem
follows them, and when it stops it puts your latest layout back (GNOME itself
would go back to the layout saved before Tandem started). After any display
change, the daemon restarts its capture, which the phone sees as a short
pause. From GNOME 50 the virtual monitor's stream sends no new frames after a
display change, and a new capture is the way to get them again. The log says
`display settings changed; restarting capture …`. See
[ARCHITECTURE.md](ARCHITECTURE.md) for the details.

---

## How the KDE backend works

KWin can create a *virtual output* and stream it to PipeWire through its
`zkde_screencast_unstable_v1` Wayland protocol, and it injects touches through
`org_kde_kwin_fake_input`. Both are Wayland requests, which Python cannot make
without extra libraries, so Tandem ships a small C client for them,
`tandem-kwin-helper` (`linux/kwin-helper/`). The daemon drives it over its
standard input and output.

1. **Build.** On first start (or from the installer), `backends/kwin_helper.py`
   runs `wayland-scanner` on the protocol XML files Tandem ships and compiles the
   helper with `cc` into `~/.local/share/tandem/kwin-helper/`. It is rebuilt only
   when a hash of its sources changes. That path stays the same whether Tandem
   runs from a checkout or an install.
2. **Permission.** KWin 6.0 to 6.7 offer those two protocols only to a program
   named in a desktop entry with `X-KDE-Wayland-Interfaces`. Tandem writes
   `~/.local/share/applications/tandem-kwin-helper.desktop` (hidden from menus,
   `Exec=` the helper's absolute path). KWin notices it without a restart.
   KWin 6.8 no longer asks, and ignores the entry.
3. **Create.** `tandem-kwin-helper --name Tandem --width W --height H` asks KWin
   for the output at scale 1 with the pointer drawn into the frames. KWin calls
   it `Virtual-Tandem` and reports its PipeWire node (`created <node>`). The
   scale is set afterwards, because KWin's virtual backend multiplies the
   requested size by the scale, and KWin re-applies a scale it saved for that
   name anyway.
4. **Place.** The daemon reads `kscreen-doctor -j` and sets the phone's scale
   and position beside the primary monitor in one `kscreen-doctor` call
   (`output.Virtual-Tandem.scale.1.5 output.Virtual-Tandem.position.1920,0`).
   The scale is snapped so the logical size is whole pixels. The phone is never
   made primary. Nothing is sent when the layout is already right, and live side
   or scale changes repeat this step.
5. **Capture.** `gst-launch-1.0 pipewiresrc path=<node> ! video/x-raw,width=W,height=H ! …`,
   the same pipeline as GNOME. The encoder input is pinned to I420/NV12, since
   x264 would otherwise pick a 4:4:4 profile that phone decoders refuse.
6. **Touch.** Touches go to the helper as lines (`down 0 0.25 0.5`), and it sends
   them to KWin with fake input at that point of the phone's monitor. No
   setup is needed.
7. **Typing and pointer mode** go through the same fake input, with no setup.
   On Plasma 6.2 and later (fake input v6) keys are sent as keysyms
   (`keysym 97 1`), and KWin finds the key in your layout. On older Plasma
   (v4, v5) only key codes can be sent (`key 30 1`), so the daemon looks each
   character up in the first layout of `~/.config/kxkbrc` (*System Settings →
   Keyboard → Layouts*); a character that layout can't type is skipped. Pointer
   mode sends `pmove`, `button` and `axis` lines, which need fake input v3.
   Both are implemented but not yet tested on real hardware.

**Left and up.** KWin refuses negative positions. To put the phone left of or
above the main monitor, Tandem moves your monitors right or down by the phone's
size, in the same `kscreen-doctor` call. Their modes, scales, rotations and
arrangement are kept, and the log says `note: moving your other monitors by …`.
The layout's top-left corner stays at 0,0, so moving the phone back to the right
or below, or stopping Tandem, undoes the shift. This is the one case where
Tandem changes your monitors.

**Stopping.** The output exists exactly as long as the helper's Wayland
connection. When the daemon stops, or is killed (the helper gets SIGTERM from the
kernel, and end of input), KWin removes the output and moves its windows back.
`--keep-output` does not apply.

**Your layout (issue #13).** Tandem never changes your other monitors' modes,
refresh rates, scales or rotations, and moves them only for the left and up
case above. KWin keeps one saved layout per set of connected monitors, though,
so a change you make in *System Settings → Display & Monitor* while Tandem runs
is saved for the set that includes the phone. When the phone's output goes,
KWin brings back the layout from before Tandem started. So on a clean stop the
daemon reads your layout just before removing the output, and once KWin has
removed it, sets back whatever KWin changed: mode (by size and refresh rate,
since kscreen-doctor's mode ids change), scale, rotation, position (with the
room made for the phone taken out) and the primary monitor. The log says
`put your monitor layout back`. If a monitor was plugged in or out meanwhile,
KWin's own layout is kept. A display change during a session doesn't interrupt
the stream on KWin, so no capture restart is needed there.

**KWin 6.7 and KDE bug 527747.** After the phone's monitor is disabled (Meta+P
*Built-in only*, or the display settings), KWin 6.7 closes it, and every later
output with that name fails with `Could not find output` (in your session's
language: KWin translates it). The daemon stops when its output is closed. On
the next start it tries `Tandem-2`, then `Tandem-3`, up to `Tandem-5`, and logs
why, whatever language KWin answers in.

**Idle desktop.** KWin sends frames only when something on the output changes.
KWin 6.8 with PipeWire 1.6 re-sends the last frame through `pipewiresrc
keepalive-time`. On KWin 6.7 with PipeWire 1.4 an idle phone monitor gets almost
no frames. A phone that connects still gets the current picture at once from the
daemon's GOP replay.

**Tested.** In Docker, with the real daemon at 2400×1080 and scale 1.5: KWin 6.8.2
(Arch, x264, 60 fps) and KWin 6.7.5 (Fedora 43, OpenH264, without bypassing
KWin's permission check). Placement on the right, a live move to the left and
back, taps landing at the exact point, encoder restarts, SIGTERM and SIGKILL cleanup, and the
bug 527747 recovery all passed.

On 2026-12-02, issue #13 was tested in the same containers with two monitors
(one rotated and primary, the other at scale 1.25). Starting Tandem left both
exactly as they were on both KWin versions, and a layout change in the middle
of a session did not slow the stream (41 fps before and after on KWin 6.8.2).
Before the fix, stopping Tandem brought back the layout from before that
change. With the fix, the latest layout stays.

---

## Typing and pointer mode on each desktop

The phone can type on the computer (its on-screen keyboard, a key bar with Esc,
Tab, Ctrl, Alt, Super, Del and the arrows, or a keyboard plugged into the
phone), and in *Pointer* mode it works as a mouse for apps that only drag with
one. Both need touch input on (*Configure → Touch input*); with touch off, the
computer offers neither. The phone sends characters, not key positions, so the
computer types them in its own layout. Details are in
[`ARCHITECTURE.md`](./ARCHITECTURE.md) (stages 5b and 5c).

| Desktop | Typing | Pointer mode | Setup | Tested on real hardware |
| --- | --- | --- | --- | --- |
| Hyprland | uinput keyboard `tandem-keyboard`, in your Hyprland layout (first layout) | uinput absolute mouse `tandem-pointer` over the whole layout | The `/dev/uinput` access touch needs (press **t**) | Yes |
| GNOME | Mutter RemoteDesktop, keysyms (any character) | Mutter RemoteDesktop, absolute motion on the phone's monitor | None | Not yet |
| KDE Plasma 6.2 and later | KWin fake input v6, keysyms (any character) | KWin fake input | None | Not yet |
| KDE Plasma before 6.2 | KWin fake input v4 or v5, key codes in the first layout from `kxkbrc` (no typing below v4) | KWin fake input (needs v3) | None | Not yet |

Pointer mode moves the computer's own mouse pointer; touch mode does not.
When a phone disconnects, any key or mouse button it still held is released.

## USB cable with USB debugging (all distributions)

If the phone has **USB debugging** on and `adb` is installed, plugging in the cable
is enough. The TUI and `start-tandem.sh` run `adb reverse tcp:5000 tcp:5000` for
each connected phone, and put `127.0.0.1` first in the QR code. The phone then
reaches the PC over the cable, even on mobile data and off your Wi-Fi.

## USB tethering (all distributions)

The wired path uses **Android USB tethering**, not `adb`. That means no developer
mode or USB debugging is needed. Turn it on under *Settings → Connections → Mobile
Hotspot and Tethering → USB tethering*. The phone becomes a USB network adapter
and gives the PC an address on `192.168.42.0/24`. The exact range depends on the
phone's vendor. The pairing QR code then includes that address.

> While tethering is on, NetworkManager may route internet traffic through the
> phone. If you don't want that, lower the priority of that connection, or turn off
> mobile data on the phone. The stream needs only the local link.

---

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| Picture lags behind, and the lag grows then snaps back every few seconds (phone log: *decoder fell more than 250 ms behind*) | The stream is faster than the phone's decoder handles at that size, so frames wait inside the decoder. Lower **Max FPS** in Configure (60 instead of 120), or the resolution. Since 0.9.3 the app reports this itself and the computer lowers the rate after a few seconds; update both sides. On GNOME and KDE before 0.9.3, a 30 fps setting also sent twice the bitrate (see *How the GNOME backend works*) |
| The stream runs below the FPS I set (live view: `Monitor : …@45 (max 60: …)`) | A connected phone can't use that many: its display's fastest refresh rate is lower, its decoder claims less at this size, or its decoder was measured falling behind. The text after *max* says which phone and why. The rate goes back up when that phone disconnects while others stay; if it was the last phone, the rate is kept until the next phone connects and is then set for that phone. With nothing limiting it the log says `stream fps is now 60 (the maximum)`. Older apps never lower it. On GNOME and KDE a Max FPS above 60 always runs at 60: their virtual monitors send no more frames than that |
| Phone: the side sheet says *45 Hz (max 60, decoder)* | The same, seen from the phone: this phone (or another one watching) asked for less than the computer's FPS. *display*: the panel's fastest refresh rate; *decoder*: what the hardware decoder can take at this size |
| The phone shows two apps, *Screen Extender* and *Tandem* | Screen Extender (`com.archextender`, amVD 0.4 or older) is a separate app from Tandem (`io.github.saharshbaiju.tandem`, 0.5 and later), so one cannot replace the other. Uninstall Screen Extender. See [RELEASING.md](RELEASING.md#names) |
| Phone: *"reachable, but Tandem isn't running"* | Start it in the TUI (`tandem`, then Start Tandem). Check the daemon log in the live view |
| Live view: *"port 5000 is used by …; Tandem now uses port 5001"* | Another program, often a Flask or development server whose default is port 5000, already listens on Tandem's port. Tandem never stops other programs. It moves to the next free port, saves the choice in `~/.config/tandem/config.json`, and puts the new port in the QR code. Scan the QR code once more. The port then stays the same. A leftover Tandem daemon on the port is stopped instead, so the port does not change. To pick a port yourself, use Configure → Port |
| Phone: *"Couldn't reach …"* | The live view's **connection checks** explain why. *Firewall … press f* opens TCP 5000. Detection works without root, and without a password prompt, for ufw, firewalld, nftables and iptables. Where polkit would ask for a password to read firewalld (openSUSE), Tandem reads the saved zone instead and says *may block* when the port isn't in it. On Arch, the stock `/etc/nftables.conf` drops everything except SSH once `nftables.service` is enabled. Pressing `f` adds a runtime rule. To keep it, add `tcp dport 5000 accept` to the file. For *USB cable*, use either **USB tethering**, which needs no developer options, or **USB debugging**, which needs adb installed and "Allow USB debugging" accepted. With tethering, the PC must get an IP address from the phone. NetworkManager does this. Minimal Hyprland setups that use only iwd or systemd-networkd may not, so the check offers **u**. That runs `nmcli device connect`, writes a persistent systemd-networkd `.network` file that matches the tether drivers, or uses `dhcpcd`. Tethering goes through the firewall like Wi-Fi does. adb does not. Rescan the QR code after fixing the problem. If you are on the same Wi-Fi and still cannot connect, guest, campus and hotel networks often isolate clients. Use the cable, or the phone's hotspot |
| Phone: *"Connected, but no video arrived"* | The encoder failed. The daemon log in the live view shows `gst:` or wf-recorder errors. The whole log of the session is in `~/.local/state/tandem/tandemd.log` (the previous session's in `tandemd.log.1`); attach it to a bug report. Running `python3 tandemd.py … </dev/null` prints everything |
| Daemon log: `encoder vah264lpenc can't be used: … offers no bitrate control (rate-control: cqp)` | The Intel GPU's VA driver can't limit the bitrate, usually because its HuC firmware isn't loaded (check `sudo dmesg \| grep -i huc`). Tandem uses the next encoder (`vaapih264enc`, then x264 or OpenH264 on the CPU), so the stream still works. For hardware encoding, make sure the HuC firmware loads: install your distribution's `linux-firmware`, and on Intel generations before Tiger Lake add `i915.enable_guc=2` to the kernel command line |
| Picture soft while things move, high CPU use, or daemon log: `note: no hardware H.264 encoder on your AMD GPU …` | The CPU is encoding: the live view's *Stream* line says `… on the CPU`. The log line says why it couldn't use the GPU. Check `vainfo` (it should list `VAProfileH264Main : VAEntrypointEncSlice`), and install the VA-API driver the Dependencies screen lists. Fedora and openSUSE ship Mesa with H.264 encoding switched off: install `mesa-va-drivers-freeworld` from RPM Fusion (Fedora) or Mesa from Packman (openSUSE). After 0.9.2 a session-wide `LIBVA_DRIVER_NAME=nvidia` no longer hides the AMD or Intel encoder on GNOME and KDE, and NVIDIA GPUs encode with NVENC there too. On a slow CPU, a lower resolution in Configure or 30 fps lowers the load |
| A password dialog for the firewall each time `tandem` starts (Tandem 0.9.2 and older, openSUSE) | polkit asked for the root password for Tandem's firewalld check. Update Tandem: it no longer queries firewalld when that needs a password (issue #14) |
| Daemon log: `encoder … failed right after starting (exit code 1); trying the next one` | That encoder can't run on this system; the `gst:` line above says why. Tandem continues with the next one. To always start with a particular encoder, pick it in Configure → Encoder |
| TUI: *"python gi [missing]"* even after installing `python3-gobject` or `python-gobject` | Another `python3`, from conda, miniconda, pyenv, a venv or Homebrew, comes first on `PATH`. Distribution packages go only into `/usr/bin/python3`. The launchers `tandem`, `start-tandem.sh` and `install.sh` always use `/usr/bin/python3`. To override this, set `TANDEM_PYTHON=…`. The Dependencies screen shows which interpreter it is running under |
| `tandem`: `_curses.error: setupterm: could not find terminfo database` | The same cause. Conda's Python bundles its own ncurses, which does not look in `/usr/share/terminfo`. The launchers use the system Python, which avoids this. When you start the TUI directly with `python3 tui.py`, it also retries with the system terminfo directories, and then with `TERM=xterm-256color` |
| TUI: *"GNOME is running on X11"* or *"Plasma is running on X11"* | Log in to the Wayland session (*Ubuntu* / *GNOME*, or *Plasma (Wayland)*) |
| KDE: `KWin refused the screen-cast protocol to …` | KWin 6.7 or older has not read the helper's desktop entry (`tandem-kwin-helper.desktop` in the `applications` folder of KWin's own data directory, usually `~/.local/share`; the message names the path). If the daemon wrote the entry on this start, it already waited 2 s and tried once more. Log out and back in so KWin reads it |
| KDE: *"KWin refused touch input (org_kde_kwin_fake_input)"* | The same cause, for touch. Log out and back in |
| KDE: `could not build tandem-kwin-helper: …` | A build tool is missing. The Dependencies screen lists the C compiler, pkg-config, wayland-scanner and the wayland-client headers with your distribution's package names. By hand: `make -C ~/.local/share/tandem/linux/kwin-helper` shows the full compiler output |
| KDE: the daemon stops with `KWin closed Virtual-Tandem` | The phone's monitor was disabled (Meta+P, or the display settings). Start Tandem again. On KWin 6.7 the next one is called `Virtual-Tandem-2`, because of KDE bug 527747 |
| KDE: `KWin refused the virtual monitor under every name Tandem tried (…)` | KWin 6.7 refused all five names Tandem tries; when KWin's reason is `Could not find output` (or its translation), that is bug 527747. Remove the `Virtual-Tandem` entries from `~/.config/kwinoutputconfig.json` and log out and back in, or update Plasma |
| KDE: my monitors moved right or down | The phone is on the left or above, and KWin does not allow negative positions, so the other monitors moved by the phone's size (the log has `note: moving your other monitors …`). They move back when the phone goes right or below, or Tandem stops |
| KDE: monitor on the wrong side, `warning: could not place virtual monitor` | `kscreen-doctor` failed (it is in `libkscreen` / `libkscreen-bin`). The stream keeps working; drag the monitor in *System Settings → Display & Monitor* |
| GNOME: `could not create the virtual monitor` | GNOME is older than 40, or Mutter's ScreenCast interface is unavailable. Check with `gdbus introspect --session -d org.gnome.Mutter.ScreenCast -o /org/gnome/Mutter/ScreenCast` |
| GNOME: monitor appears on the wrong side | The log shows `could not place virtual monitor (…)`. Drag it in *Settings → Displays*. The stream keeps working |
| GNOME: my other monitors moved, changed scale or dropped to 60 Hz when Tandem started | GNOME resets every monitor when one is added, and Tandem puts your layout back right after (the log says `placed …`). If it stays changed, the log shows `could not place virtual monitor (…)`; attach `~/.local/state/tandem/tandemd.log` to a bug report |
| GNOME: the phone's picture froze after I changed display settings | GNOME 50 stops sending frames to a virtual monitor after a display change, so the daemon restarts its capture (the log says `display settings changed; restarting capture …`). If the picture stays frozen and that line is missing, attach `~/.local/state/tandem/tandemd.log` to a bug report |
| KDE: after Tandem stopped, my monitors went back to an older arrangement | KWin restores the layout it saved before Tandem started; Tandem now puts your latest one back (the log says `put your monitor layout back`). A `could not put your monitor layout back (…)` line says what kscreen-doctor refused |
| GNOME: touch, typing or pointer mode do nothing (Fedora 43 and other distributions with PyGObject older than 3.56) | Versions before this fix dropped every input event there. Update Tandem |
| Hyprland: the desktop gets slower over a long session | On NVIDIA, capture is going through wf-recorder, which costs Hyprland a copy of every frame. The daemon's `encoder:` line should say `via xdph + GStreamer (zero-copy)`. If it says `zero-copy NVIDIA capture unavailable (…)`, install what that line names |
| Hyprland: pressing `d` leaves an empty extra monitor and the log says `not removing … while it is still being captured` | A capture process could not be stopped within 4 s, so Tandem kept the monitor rather than risk freezing Hyprland. Remove it with `hyprctl output remove EXT-1` once `pgrep wf-recorder` shows nothing |
| Hyprland: resolution or scale ignored | Hyprland 0.55 and later need `hyprctl eval`. The daemon uses it automatically. Check that `hyprctl eval 'return 1'` prints `ok` |
| Hyprland: `Unsupported format: bgra` or `Cannot create hw frames context` | The encoder is on a different GPU from Hyprland. With `--encoder auto`, Tandem follows the compositor, so check the daemon's `encoder:` log line |
| Hyprland with x264 or VA-API (Tandem 0.9.2 and older): the phone shows a flat grey screen with only the cursor, or a very blurry picture | wf-recorder told the encoder the stream was 1,000,000 fps, so it got almost no bits per frame; a phone that joined at one of those starved keyframes stayed grey. Update Tandem. The daemon's `capture cmd:` line should contain `settb=1/<fps>`. NVENC was not affected |
| Hyprland on a hybrid laptop, VA-API chosen: daemon log says `VA-API on … isn't the GPU Hyprland renders on …` | Expected: Hyprland renders on NVIDIA, and wf-recorder can't hand frames to the AMD or Intel GPU with FFmpeg 8+. The stream uses VA-API through xdph + GStreamer (`encoder: VA-API on … via xdph + GStreamer`). If that line is followed by `GStreamer has no VA-API H.264 encoder on …`, install `gst-plugin-va` (or `gst-plugins-bad`) and the GPU's VA driver; Tandem then uses NVENC |
| Hyprland on an AMD or Intel laptop without a dedicated GPU: the stream uses x264 | The `encoder: VA-API on /dev/dri/renderD… (radeonsi)` attempt failed; the `wf:` lines after it say why. `vainfo` should list `VAProfileH264… VAEntrypointEncSlice`. Fedora and openSUSE ship Mesa with H.264 encoding off (see the row about the CPU encoding above). Tandem also tries VA-API through xdph + GStreamer before the CPU, which needs `xdg-desktop-portal-hyprland` and `gst-plugin-va` |
| Hyprland: `h264_amf`, `h264_vulkan` or `h264_qsv` | Not supported: AMF needs AMD's proprietary runtime, and wf-recorder can't give Vulkan or QSV encoders a device. Use `h264_vaapi` on AMD and Intel |
| Hyprland: *"invalid scale"* or *"EXT-1 overlaps"* popup | Tandem snaps the scale to a value Hyprland accepts. If you still see the popup, two daemons are running. The new one waits for the old one to exit |
| Hyprland on Intel: connects, but the screen stays black | Install `intel-media-driver`. `vainfo` should list `VAProfileH264… VAEntrypointEncSlice*`. Without it, the daemon falls back to x264 after 4 s. The log shows an `encoder: …` line for each attempt |
| Stutter on Wi-Fi | Connect the computer to the phone's own mobile hotspot. It is a direct link with no router, no other devices competing for airtime and no client isolation. The computer then uses the phone's mobile data for the internet. Otherwise use 5 GHz, lower *Quality*, or use USB tethering |
| Phone sheet: *Touch Off, scan the QR code…* | The phone connected with a typed address, or with a QR code from before touch existed. Scan the current QR code |
| Phone: *"Wrong pairing code, scan the QR code on the computer again"* | *Paired phones → forget all* was used, or the key file was deleted. Alternatively, the typed code is wrong. Scan the current QR code, or check the code under it |
| Phone: *"This isn't the computer you paired with…"* | The computer's certificate differs from the one in the scanned QR code. Either another machine answered on that address, or `~/.config/tandem/tls/` was recreated. Scan the computer's current QR code |
| Phone: *"Couldn't set up an encrypted connection. Update Tandem…"* or *"This QR code is from an older version…"* | The computer runs a version before 0.5, which has no encryption. Re-run the install command, then scan the new QR code |
| Daemon log: `client … rejected: … (locked out for a minute)`. Phone: *"too many failed pairing attempts from this phone; try again in a minute"* | Five failed pairings from that address within a minute. It is refused for 60 s, and the phone retries on its own ([SECURITY.md](./SECURITY.md) §4.5). Dropped connections and timeouts do not count, only wrong keys |
| Phone: *"already 4 phones connected to this computer"* | Four phones are streaming. The phone retries on its own and connects once one leaves |
| Daemon log: `the encoder exited; restarting capture` | The encoder stopped mid-session. The daemon restarts it and the phones stay connected. Look at the `gst:` or wf-recorder lines just before it for the cause |
| Daemon log: `error: the encoder keeps failing; stopping` | Every encoder exited six times in a row within seconds of starting. The lines above it show why. Try another encoder in Configure → Encoder, or check the GPU driver, and attach `~/.local/state/tandem/tandemd.log` to a bug report |
| Daemon log: `warning: several Hyprland sessions are running …` | `HYPRLAND_INSTANCE_SIGNATURE` is unset (ssh, a systemd service) and more than one Hyprland is running. Start `tandem` from a terminal inside the session |
| Daemon log: `warning: --codec hevc: the Tandem app … only support h264` | `--codec hevc` was given. The app only decodes H.264, so phones show nothing. Use `--codec h264` |
| TUI: *"Couldn't set up the encrypted connection"* | `openssl` is missing (the Dependencies screen installs it), or `~/.config/tandem/` is not writable |
| Hyprland: *Touch: needs one-time setup (… /dev/uinput …)* | `/dev/uinput` is not writable. Press **t** in the live view (see *Arch Linux with Hyprland*). After a kernel update, if the modules-load file is missing, run `sudo modprobe uinput` |
| Hyprland: touches land on the laptop screen | The device mapping was dropped. The daemon re-applies it after a config reload or monitor change on its own. If it persists, change side or scale, or restart the stream. Check that `hyprctl devices` lists `tandem-touch` |
| Touch does nothing in one app | That app does not handle Wayland touch events. Some terminals and older toolkits do not. GTK, Qt, Chromium, Electron and Firefox do. For dragging tabs, title bars or text, switch the phone's side sheet to *Pointer* |
| Phone: *"Typing isn't available on this computer yet…"*, or the Keyboard button is dimmed | The computer offered no keyboard. Check that touch input is on (Configure). The daemon log says why: `keyboard input: unavailable (…)`. On Hyprland, set up `/dev/uinput` (press **t**); on GNOME, the RemoteDesktop session failed (touch is off too); on KDE, Plasma's fake input is older than v4. A daemon before 0.9.0 has no typing: update it |
| Phone: *"Pointer mode needs Tandem 0.9 or newer on your computer"* | The computer did not offer pointer mode. Update Tandem on it, or, with 0.9.0, check `pointer input: unavailable (…)` in the daemon log (the same causes as for typing; KDE needs fake input v3) |
| Hyprland or older KDE: some characters don't appear, or the wrong ones do | The keyboard types in the first layout of your Hyprland `input:kb_layout` (or of `kxkbrc` on Plasma before 6.2), read when the daemon starts. A character that layout has no key for is skipped (`keyboard: … layout has no key for keysym …` in the log). After changing layouts, stop and start Tandem |
| Phone: *"To turn the monitor, switch on Fit to device…"* | Turning the monitor to portrait needs *Fit to device* (Configure → Resolution), because the monitor takes the phone's shape from it |
| Colours look washed out or slightly off | Update both the computer and the phone to 0.9.0, which use BT.709 limited range throughout. If the daemon log says an encoder failed with the BT.709 colour setting and is being retried without it, your ffmpeg or GStreamer refused the colour options and that encoder runs with its old colours; another encoder (Configure → Encoder) may do better |
| Fedora: the `openh264` download fails | A Cisco mirror problem. Retry, or use RPM Fusion's x264 (`gstreamer1-plugins-ugly`) |
