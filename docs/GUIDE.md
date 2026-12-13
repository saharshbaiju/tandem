# Tandem: the full guide

Everything about Tandem in one place: what it does, how to install and connect
it, every option, and how it works inside. For the short version, see the
[README](../README.md).

Tandem turns an Android phone into a second monitor for a Linux desktop. It is
similar to spacedesk on Windows, but it is native, and the video path uses the GPU
from end to end.

| Desktop | Distributions | How the virtual monitor is made |
| --- | --- | --- |
| **Hyprland** | Arch, and anything else running Hyprland | `hyprctl output create headless`, with wf-recorder and VA-API. On NVIDIA, xdg-desktop-portal-hyprland and GStreamer NVENC, zero copy |
| **GNOME on Wayland** | **Ubuntu 22.04 and newer**, **Fedora 36 and newer**, any GNOME 40 or newer | Mutter's virtual monitor API, PipeWire and GStreamer |
| **KDE Plasma on Wayland** | Any distribution with **Plasma 6**: Arch, CachyOS, EndeavourOS, Fedora KDE, Kubuntu 25.04 and newer, KDE neon, Debian 13, openSUSE (Plasma 5.27 should work but is untested) | A KWin virtual output made by a small helper Tandem compiles on first start, placed with kscreen-doctor, PipeWire and GStreamer |

**Touch works too.** Tap, drag, scroll and pinch on the phone to control what is on
it. Touches go through a virtual touchscreen, so your mouse pointer stays where it
is. Only a phone that has scanned the computer's QR code can control the desktop.

**Typing from the phone.** The side sheet's **Keyboard** button opens the phone's
own keyboard (Gboard or any other), and what you type goes to the window that has
focus on the computer. A key bar above it adds Esc, Tab, Ctrl, Alt, Super, Del
and the arrow keys. A keyboard plugged into the phone types on the computer too.
The phone sends the character you meant, and the computer finds the key in its
own keyboard layout, so the two layouts don't have to match.

**Pointer mode.** Some apps only drag with a mouse: Chrome's tabs, window title
bars, text selection. For those, switch the side sheet from **Touch** to
**Pointer**, and the phone works as a mouse: tap to click, touch and move to
drag, hold or tap with two fingers to right-click, and drag with two fingers to
scroll. Unlike touch, pointer mode moves the computer's own mouse pointer.

**Portrait.** With *Fit to device* on (the default), turn the phone while
streaming and the app asks whether to turn the monitor too. Tap **Turn**, and the
computer resizes the phone's monitor to a tall one. The rotate button in the side
sheet does the same at any time. Nothing is asked when the phone's auto-rotate
is locked.

**Your monitors stay as they are.** Tandem adds the phone beside your existing
monitors and only ever changes its own virtual monitor and, on Hyprland, the one
workspace it gives the phone. One exception: KWin does not allow negative
positions, so on KDE Plasma putting the phone on the left or above shifts your
monitors right or down by the phone's size. Their modes, scales and arrangement
stay the same, and they move back when the phone moves back or goes away.

## Other documents

- [`PLATFORMS.md`](PLATFORMS.md): install and setup for each desktop and
  distribution (Hyprland, GNOME, KDE Plasma), how the GNOME and KDE backends
  work, and troubleshooting.
- [`ARCHITECTURE.md`](ARCHITECTURE.md): the whole pipeline, the wire
  protocol, the reliability rules, and the latency budget.
- [`ANDROID.md`](ANDROID.md): the phone app, covering the UI, its
  components, the decode path and the developer workflow.
- [`SECURITY.md`](SECURITY.md): who can connect, how encryption works (TLS
  with a pinned certificate), the pairing-key handshake, limits, and how it was
  tested.
- [`RELEASING.md`](RELEASING.md): how releases are built, signed and
  published, as an APK and a Linux tarball on GitHub Releases.
- [`website/`](../website/): the landing page. It is one static file with no build
  step. It is published to <https://saharshbaiju.github.io/tandem/> whenever
  `website/` changes on `main`.

## Install

### On the computer (Arch, Fedora, Ubuntu, Debian, openSUSE and their derivatives)

```bash
curl -fsSL https://raw.githubusercontent.com/saharshbaiju/tandem/main/install.sh | bash
```

Then open a new terminal and run **`tandem`**.

The installer places the program in `~/.local/share/tandem` and adds the `tandem`
command. If needed, it adds `~/.local/bin` to your shell's PATH. It also creates a
*Tandem* entry in the app menu, and installs the packages your distribution and
desktop need, using `apt`, `dnf`, `zypper` or `pacman`. It asks for your password once.
Run the same line again to update. `./install.sh --uninstall` removes Tandem. From a
git checkout, `./install.sh` installs that checkout instead.

**Updates.** From 0.8.0, `tandem` and the phone app each tell you when a newer
release is out: the TUI shows a line in its main menu with the command to run,
and the app shows an *Update available* card on its connect screen that opens
the release page. When a beta is out, the app also asks whether you want to try
it. Neither downloads or installs anything by itself. To check, each asks
GitHub for the releases every time it starts (the app: every time it is
opened, or as soon as there is internet), with nothing about you or your
machine in the request. Repeat asks send the last answer's ETag, so while
nothing changed GitHub replies "not modified" at no cost. `TANDEM_NO_UPDATE_CHECK=1` turns it off on
the computer.

> **Ubuntu and Fedora:** log in to the GNOME **Wayland** session, which is the
> default. On Ubuntu, choose "Ubuntu", not "Ubuntu on Xorg". On Fedora, the H.264
> encoder comes from the `fedora-cisco-openh264` repository, which is enabled by
> default on Workstation.
>
> **KDE Plasma:** log in to the **Plasma (Wayland)** session, the default on Plasma 6. The
> installer compiles a small KWin helper (it installs a C compiler and the
> Wayland development files for that) and registers it with KWin.

### On the phone (Android 8 and newer)

Download **`Tandem.apk`** from the
[latest release](https://github.com/saharshbaiju/tandem/releases/latest) on the
phone, open it, and allow installs from your browser when asked.

> **Previously used *Screen Extender* (amVD 0.4 or older)?** Tandem is a separate
> app with its own package ID, so it installs next to the old one. Uninstall
> *Screen Extender*, then scan the new QR code.

### Connect

1. Run `tandem`, then choose **Start Tandem**. A QR code appears.
2. Choose how the phone reaches the computer:
   - **USB cable** (lowest latency): turn on *USB debugging* on the phone and plug
     it in. `tandem` sets up `adb reverse` by itself. This works even when the
     phone is on mobile data.
   - **USB tethering**: *Settings → Hotspot & tethering → USB tethering*. No
     developer options are needed.
   - **Wi-Fi**: the phone and the computer are on the same network. If a firewall
     is in the way, the live view says so. Press **f** to open the port. The port
     is 5000, or the next free one if another program already uses 5000. The live
     view shows which one is in use. For the best Wi-Fi, connect the computer
     to the phone's own mobile hotspot. The two then talk directly, with no
     router in between, no other devices competing for airtime and no guest or
     campus network isolating them. The computer reaches the internet through
     the phone's mobile data while it is connected. The video stream itself
     stays on the hotspot link and uses no mobile data.

   While it waits for the phone, the live view shows **connection checks**. They
   cover whether USB debugging is authorised, whether a firewall is blocking the
   port, and whether Wi-Fi is reachable. They explain why a phone cannot connect yet.
   None of them asks for a password: where reading the firewall would need one
   (firewalld on openSUSE), Tandem reads its saved settings instead.
3. In the app, tap **Scan QR code**, scan the code in the terminal, and tap
   **Connect**. Ripples spread from your finger, and then the screen dissolves into
   your extended desktop.
4. Touch the phone's screen to use it. On **Hyprland**, touch needs a one-time
   permission for `/dev/uinput`. The installer offers to set it up, or you can press
   **t** in the live view; typing and pointer mode use the same permission. On
   **GNOME** and **KDE Plasma**, nothing needs to be set up.

The phone's stock camera works too. Point it at the QR code, and it opens a
`tandem://` link in the app, which asks you to confirm the computer.

**Only your phone can connect.** The QR code carries a random pairing key and the
fingerprint of the computer's encryption certificate. Nothing is sent to a phone
until both sides have proved that they know the key. Everything, including video and
touches, is encrypted with TLS. Other devices on the same Wi-Fi can neither watch
the screen nor send touches. To enter an address by hand, also type the **pairing
code** shown under the QR code. Details are in [`SECURITY.md`](SECURITY.md).

Without the terminal UI, `~/.local/share/tandem/linux/start-tandem.sh usb` prints
the same QR code and runs the daemon in the foreground.

## How it works

```
virtual monitor (Hyprland headless output / Mutter virtual monitor /
                 KWin virtual output)
        │  zero-copy capture
   H.264 encode on the compositor's GPU (NVENC / VA-API, x264 / openh264 fallback;
                GStreamer VA / x264 / openh264 on GNOME and KDE)
        │  no B-frames, one slice per frame, CBR with a 2-frame buffer
   tandemd.py   splits NAL units, caches the current GOP, one I/O
        │         thread per phone, 1 s heartbeats, keyframe on request (KEYQ),
        │         restarts the encoder if it exits
   TLS over TCP: USB tethering, Wi-Fi, or adb reverse (every QR address tried
        │         in parallel); pairing-key proof before anything is sent
        │                                        ▲
   Android app → MediaCodec → Surface            │ touches, keys, pointer,
                hardware decode, rendered on arrival    keyframe requests
                                                 │      (paired phones only)
   phone_input.py → virtual touchscreen, keyboard and pointer: uinput (Hyprland) /
                    Mutter RemoteDesktop (GNOME) / KWin fake input (KDE)
```

Target latency from glass to glass is about **25 to 45 ms** over USB and about
**30 to 60 ms** over Wi-Fi, with hardware encoding. Wi-Fi is lowest on the
phone's own hotspot.

### Why it is fast

The video goes straight from the encoder to the phone's hardware decoder. There is
no media player and no jitter buffer, and the stream is raw H.264 with no container.
The encoder runs on the GPU that the compositor renders on, so frames are never
copied between GPUs. Details are in
[`ARCHITECTURE.md` §2](ARCHITECTURE.md#2-why-the-pipeline-avoids-buffering).

### Why the colours are right

Every stream is converted from the desktop's RGB to video colour the same way:
BT.709, limited range, the convention HD video uses. The encoder writes that into
the stream, and the app tells the phone's decoder the same thing. Before 0.9.0
each part used its own default, so colours could look washed out or slightly
shifted depending on the GPU, the encoder and the phone
([issue #7](https://github.com/saharshbaiju/tandem/issues/7)). An encoder that
refuses the colour settings is started again without them before Tandem moves on
to the next encoder. Details are in
[`ARCHITECTURE.md`](ARCHITECTURE.md#colour-bt709-limited-range).

### Why it stays connected

Heartbeats run in both directions. A phone that joins a still desktop receives the
current picture at once, because the daemon replays the last keyframe and the frames
that followed it. The same replay repairs a lost or broken frame: the phone asks for
a keyframe (`KEYQ`) and is back on the live picture within milliseconds. A phone
that falls more than a fraction of a second behind skips the stale frames instead of
playing them late. If the encoder exits, the daemon restarts it while the phone
stays connected. If the link drops after streaming, for example when the cable is pulled,
the Wi-Fi roams, or a setting changes, the app shows *Reconnecting…* over the last
frame and resumes by itself. The reliability rules, and the failures they prevent,
are listed in [`ARCHITECTURE.md` §7](ARCHITECTURE.md#7-failure-modes-and-the-rules-that-prevent-them).

### Why the frame rate follows the phone

The FPS you set is the most Tandem streams, not a fixed rate. Right after it
connects, the app tells the computer the refresh rates its display offers and
how fast its hardware decoder can go at the stream's size (`RATE`). The stream
then runs at the highest rate every connected phone can use: never faster than
the phone's display shows (those frames would never be seen, and each one
leaves fewer bits for the rest), and never faster than its decoder keeps up
with (frames waiting inside a decoder are delay on the screen). If a decoder
still falls behind again and again, the app measures the rate it manages and
asks for that. Only a phone that needs less lowers the rate. It goes back up
when that phone leaves while others stay connected; when it was the last one,
the rate is kept until the next phone connects (the same phone reconnecting
then needs no restart), and is set again for that phone. Older apps that don't
report get the rate you set.
A change costs one encoder restart (a fraction of a second), combined with
*Fit to device*'s resize when both happen together.

On GNOME and KDE the capture is also capped to the rate below 60 fps, so the
compositor should no longer send 60 frames a second into a 30 fps stream (twice
the bitrate, which used to back the link up). Both compositors implement the
cap, but this has not been checked on a real GNOME or KDE session yet. Their
virtual monitors send at most 60 frames a second, so there a Max FPS above 60
streams at 60 (the live view says *60 (max 120: the kde virtual monitor sends
at most 60 frames a second)*). Details are in
[`ARCHITECTURE.md`](ARCHITECTURE.md#frame-rate-agreement-frame_ratepy).

## The terminal UI

```bash
tandem
```

- **Start Tandem** launches the daemon and opens the live view. It shows the status,
  the pairing **QR code**, the plain addresses, the touch status, which encoder
  is running (the **Encoder** row, for example `vah264enc on the GPU` or
  `x264enc on the CPU`) and the daemon log. The QR sits on the right when the
  terminal is wide enough, otherwise below the text; text never runs under it,
  and a long row wraps under its label. The **Monitor** row shows the frame rate in use: `@60`, or, when a
  phone lowered it, the rate, the maximum and why, for example
  `2772x1280 (fit to device)@45 (max 60: 192.168.1.5's decoder kept up with 45 fps)`.
  `q` returns to the menu and keeps the stream running. `d` disconnects and removes
  the monitor. The whole daemon log is also saved to
  `~/.local/state/tandem/tandemd.log` (the previous session's in `tandemd.log.1`);
  attach it when you report a bug. `tandem --version` prints the version.
- **Configure** sets the desktop backend (auto, hyprland, gnome or kde), the screen
  **side** (left, right, up or down), the **resolution** (*Fit to device*, the
  default, or a fixed size), the **Max FPS** (the most frames per second; a phone
  whose display or decoder can't use that many lowers it while it is connected,
  see *Why the frame rate follows the phone*), the desktop **scale**, the **quality** (bitrate),
  the **encoder** (auto, or one to try first, with a fallback if it can't start;
  on Hyprland OpenH264 is listed only when your ffmpeg has it),
  the keyframe interval, the **preferred link** (which address comes first in the
  QR code), the **port**, **touch input** (on or off; off also turns off typing
  and pointer mode), and **paired phones**. The
  paired phones option has a *forget all* action, which creates a new pairing key.
  Connected phones are dropped, and each one must scan the QR code again. Saving
  while streaming applies side and scale at once. Other changes restart the stream.
  Settings are stored in `~/.config/tandem/config.json`.
- **Dependencies** lists what is needed for your distribution and backend, using
  pacman, apt, dnf or zypper. Press `i` to install what is missing.
- **Detected hardware** shows the desktop, the primary monitor, the VA-API node, the
  USB tether link, the phone's panel size (through adb) and the LAN IP.

### The daemon directly (advanced, scripting)

```bash
cd linux
./start-tandem.sh usb|wifi [flags]     # prints the QR, runs in the foreground
python3 tandemd.py --help
```

```
--backend auto|hyprland|gnome|kde        # auto-detected from the session
--width 2400 --height 1080 --fps 60      # virtual monitor mode; --fps is a maximum that
                                         #   phones may lower (RATE, frame_rate.py)
--side right|left|up|down --scale 1.5    # placement (applied live on SIGUSR1)
--bitrate 12M --gop 30                   # encoder: bitrate is a ceiling at any fps; GOP is at least 1 s of frames
--encoder auto|vah264enc|nvh264enc|x264enc|…  # GNOME, KDE: GStreamer element to try first
--encoder auto|h264_nvenc|h264_vaapi|libx264|libopenh264  # Hyprland: compositor GPU, CPU fallback
                                         #   (libopenh264 only if ffmpeg has it)
--device /dev/dri/renderD128             # Hyprland: VA-API GPU (h264_vaapi); any node of it,
                                         #   used as its render node; a GPU other than
                                         #   Hyprland's goes through xdph + GStreamer
--host 0.0.0.0 --port 5000               # default: every interface, IPv4 and IPv6
--keep-output                            # Hyprland: keep the monitor when the daemon exits
                                         #   (GNOME, KDE: it always goes with the daemon)
--parent-pid PID                         # stop, and remove the monitor, when PID exits
--pairing-key-file ~/.config/tandem/pairing-key   # phones must prove this key (default)
--tls-dir ~/.config/tandem/tls                    # TLS certificate (default; created if missing)
--no-touch                               # view only: no touch, typing or pointer mode
```

Signals: SIGTERM, SIGINT and SIGHUP stop the daemon cleanly. SIGUSR1 re-reads
`--banner-file` and applies side and scale live.

## The Android app

Most people install the APK from GitHub Releases, as described above. To build it
yourself:

```bash
cd android
JAVA_HOME=/opt/android-studio/jbr ./gradlew :app:assembleDebug
adb install -r app/build/outputs/apk/debug/app-debug.apk
```

You can also open `android/` in Android Studio and press Run. The command-line build
needs JDK 17 to 21. If your system JDK is newer, point `JAVA_HOME` at the JBR that
ships with Android Studio. The app requires Android 8.0 or newer. Its QR scanner uses
Google Play services, so the app needs no camera permission. The theme is OLED black,
matching the website. On Android 13 and newer, the water transition uses a shader. On
older phones, it uses a canvas version.

## Developing

```bash
python3 linux/testsrc.py --width 2400 --height 1080   # fake desktop, real daemon code
python3 linux/testsrc.py --log-touch                  # …and print the touches, keys and pointer events it receives
adb shell am start -a android.intent.action.VIEW -d "'tandem://c?h=10.0.2.2&p=5000'"   # emulator
adb logcat -s StreamSession
/usr/bin/python3 -m unittest discover -s tests -v     # unit tests for linux/ (no compositor needed)
```

`testsrc.py` streams a test pattern through the real broadcaster without creating a
monitor. That lets you develop the app on any machine. The emulator reaches the PC
at `10.0.2.2`. More is in [`ANDROID.md` §7](ANDROID.md#7-developer-install-and-debugging).

## Project layout

```
linux/
  tandem                TUI launcher (installed as the `tandem` command)
  python.sh             picks the system /usr/bin/python3 (not conda/pyenv) for
                        tandem, start-tandem.sh and install.sh
  tui.py                curses UI: deps, detection, config, live view + QR
  core.py               config, distro/dependency detection, addresses, QR URI
  qr.py                 dependency-free QR encoder (half-block terminal output)
  tandemd.py            daemon: backend → NAL parse → GOP cache → TCP broadcast
  secure_link.py        TLS certificate, pairing key, handshake, lock-out
  device_fit.py         fit to device: sizes the monitor to the phone's screen (SIZE);
                        one settle-and-restart for SIZE and RATE together
  frame_rate.py         frame-rate agreement: the stream never runs faster than a
                        phone's display or decoder can take (RATE)
  update_check.py       "a newer Tandem is out": latest GitHub release, each start
  phone_input.py        what admitted phones send back: touches → slots, keys, pointer
  uinput_touch.py       virtual multi-touch touchscreen via /dev/uinput (Hyprland)
  uinput_pointer.py     virtual absolute mouse via /dev/uinput, for pointer mode (Hyprland)
  keyboard.py           typing: keysym → key in the user's layout (xkbcommon), uinput keyboard
  colour.py             the BT.709 limited-range colour settings for every encoder
  backends/__init__.py  backend registry, session detection, the backend contract
  backends/hyprland.py  headless output, hyprctl Lua API, wf-recorder, touch mapping
  backends/xdph.py      NVIDIA: zero-copy capture via the Hyprland portal + GStreamer NVENC
  backends/gnome.py     Mutter ScreenCast virtual monitor, DisplayConfig,
                        RemoteDesktop touch
  backends/kde.py       KWin virtual output via the helper, kscreen-doctor placement,
                        fake-input touch
  backends/kwin_helper.py  builds tandem-kwin-helper and writes its KWin desktop entry
  backends/gstreamer.py PipeWire node → gst-launch → H.264 (GNOME, KDE)
  backends/layout.py    where the phone's monitor goes beside the others
  backends/system.py    atomic file writes; which process serves a socket and how it
                        was started (KWin's data home)
  kwin-helper/          tandem-kwin-helper.c (Wayland client for KWin's virtual output
                        and fake input), vendored protocol XML, Makefile
  start-tandem.sh       no-TUI launcher (prints the QR)
  testsrc.py            test-pattern server for app development
  about.py              the version, credit line and license notice (printed by --version)
android/app/src/main/java/io/github/saharshbaiju/tandem/
  MainActivity.kt       Material 3 UI, scanner, transitions, side sheet
  StreamSession.kt      parallel connect, framed reader, MediaCodec → Surface
  RippleRevealLayout.kt water ripple and reveal (AGSL)
  ConnectTarget.kt      tandem:// QR and deep-link parsing (pairing key, cert fingerprint)
  SecureChannel.kt      TLS, certificate pinning and the pairing proof
  FrameReader.kt        NALU / ASX1 / PING / INPT framing
  FrameWriter.kt        HELO / AUTH / TUCH / KEYS / PNTR / SIZE / RATE (phone to computer)
  FrameRates.kt         display mode for the stream's fps, the RATE report, and
                        DecodeLoadMeter (is the decoder too slow for the stream?)
  TouchForwarder.kt     MotionEvent → touch frames
  PointerGestures.kt    pointer mode: taps, drags, holds and two-finger scrolls → PNTR
  RemoteKeyboard.kt     typing: the phone's keyboard, the key bar, plugged-in keyboards
  Keysyms.kt            characters and Android key codes → X keysyms
  OrientationWatcher.kt notices the phone being turned, for the portrait prompt
  AspectRatioSurfaceView.kt  letterboxing
LICENSE, NOTICE          GPL-3.0 and its additional terms (see License below)
docs/                    PLATFORMS, ARCHITECTURE, ANDROID, SECURITY, RELEASING, PACKAGING
packaging/               AUR recipes (tandem-extender, -git), .deb builder, shared stage.sh
install.sh               one-line installer (any distribution), adds the `tandem` command
tests/                   unit tests (python3 -m unittest discover -s tests; not installed)
```

## Roadmap

The roadmap lives in one place, the README's
[Future scope](../README.md#future-scope). One detail it leaves out: niri
support is written and waits only on a niri release that can create virtual
outputs ([niri pull request #3800](https://github.com/niri-wm/niri/pull/3800)).

## License

Tandem is free software under the [GNU GPL version 3](../LICENSE), with three
additional terms allowed by its section 7. They are written out in [NOTICE](../NOTICE):

- **Keep the credit.** The app's connect screen and `tandem --version` /
  `tandemd.py --version` show *Tandem by Saharsh Baiju ·
  github.com/saharshbaiju/tandem*. Copies and modified versions must keep that
  notice, and they may add their own names next to it.
- **Use your own name.** A distributed fork must not call itself Tandem, or suggest
  that it is the original.
- **Google Play services is allowed.** The Android app's QR scanner comes from
  Google Play services, which is not free software. Linking with it is permitted.

Copyright (C) 2026 Saharsh Baiju.
