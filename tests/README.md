# Unit tests

Tests for the Linux side (`linux/`), using only the standard library
(`unittest` and `unittest.mock`). They need no compositor, phone, GPU or
GStreamer: D-Bus calls, compositor queries and the GStreamer and KDE tools
(`gst-launch-1.0`, `gst-inspect-1.0`, `kscreen-doctor`) are mocked. A few
tests do run real programs, all harmless:

* `sleep`, and small `sh` / Python scripts that stand in for an encoder or for
  `tandem-kwin-helper` (speaking its real line protocol);
* `bash -n install.sh`, a syntax check that runs nothing, and a copy of
  `install.sh` in a temporary directory up to its download step, with a
  stand-in `curl` that only records the URLs (nothing is downloaded or
  installed); one more runs it as `bash < install.sh` from a made-up
  checkout, with a stand-in `pacman` that reads its stdin, to show the
  installer does not let a package manager eat the piped script;
* a real build of `tandem-kwin-helper` with `wayland-scanner`, `pkg-config`
  and `cc`, only when those are installed (skipped otherwise), into a
  temporary directory, then the built helper with `--help`, bad arguments,
  and a Wayland display that doesn't exist;
* a real UNIX socket in a temporary directory, for the socket-owner lookup
  through `SO_PEERCRED`;
* the real libxkbcommon, through `ctypes`, for the keyboard layout lookups
  (skipped where it isn't installed).

There are 539 tests.

Run them from the repository root with the system Python (the one Tandem
itself runs on):

```bash
/usr/bin/python3 -m unittest discover -s tests -v
```

One module, or one test:

```bash
/usr/bin/python3 -m unittest discover -s tests -p test_layout.py -v
/usr/bin/python3 -m unittest discover -s tests -k PlaceBeside -v
```

They live here, not in `linux/`, because `install.sh` copies `linux/` to every
user's machine.

Every test module starts with `import support`. `support.py` puts `linux/` on
`sys.path` and points `HOME` and the XDG directories at a throwaway directory
before any Tandem module is imported, so a test run never reads or changes your
pairing key, certificate or config.

| Module | Covers |
|---|---|
| `test_backends_registry.py` | `backends/__init__.py`: the registry, `detect()`, `create()`, `describe()`, the module hooks and class attributes every backend must have, tandemd's `--backend` choices |
| `test_gstreamer.py` | `backends/gstreamer.py`: encoder chains (every one with the nominal frame rate right before the encoder, and still valid without capssetter; OpenH264 in camera mode only with it), the keyframe VBV floor, the VA CPB floor (`va_cpb_kbits`, `target-percentage=100` in VBR), the GOP of at least 1 s, picking the VA element on a given render node (`va_encoder_on`, `varenderD129h264enc` on a second GPU), the xdph NVENC pipeline's fixed rate and VBV, pipeline descriptions, encoder choice, the shared `missing_pipeline_tools` / `choose_encoder` / `start_encoder` every PipeWire backend uses (with the capture capped by `max-framerate` below 60 fps, in the pinned attempt only; `capture_caps`), `spawn_pipeline` / `stop_pipeline`, and that `gnome.py` still re-exports the moved names |
| `test_encoder_fallback.py` | issue #6: reading enum values and integer ranges from gst-inspect, settings checked before gst-launch sees them, the VA rate control choice (`cbr`, `vbr`, or unusable), the order encoders are tried in, `EncoderSelector` falling back and remembering, an encoder that only rejects the BT.709 colour caps being kept and retried without them, `ended_with_an_error` against real processes, and `about.VERSION` matching the Android `versionName` |
| `test_hyprland_disconnect.py` | pressing `d` after a long session on Hyprland: an encoder flushing into a pipe nobody reads exits by itself instead of being SIGKILLed, one that ignores SIGTERM is killed and reaped, a leftover capture is gone before `kill_stale_capture` returns (a zombie counts as gone), an output still being captured is never removed, and a stop ends the encoder search. Uses a real stand-in process named `wf-recorder` |
| `test_hyprland_encoders.py` | the Hyprland encoders on a faked machine (hybrid NVIDIA + AMD, AMD only). Order: `auto` and NVENC chosen by name start with the zero-copy xdph path, wf-recorder NVENC without the portal, a hybrid laptop tries the iGPU's VA-API (xdph + GStreamer) before the CPU, AMD-only gets wf-recorder VA-API then xdph VA-API, a CPU encoder chosen by name stays first, HEVC drops both xdph paths. VA-API: any node of the compositor's GPU becomes its exact render node (zero copy), another GPU goes through xdph first and is logged once, `hwupload` through wf-recorder only for FFmpeg 7.1 and older, a `--device` without VA encode moves to one with it. libopenh264 offered and used only when ffmpeg has it. The wf-recorder command: every encoder's `-F` ends with `settb=1/<fps>` and the strictly-increasing `setpts` guard (also in the plain-colour retry), VA-API from another GPU uploads, NVENC converts by itself; the rate-control buffer (250 ms floor, NVENC 100 ms, OpenH264 two frames); the xdph VA spawn using the shared pipeline without `LIBVA_DRIVER_NAME=nvidia` |
| `test_colour.py` | issue #7, `colour.py`: the wf-recorder colour filter and labels for CPU, VA-API and NVENC encoders (`hyprland.wf_recorder_filters`), an old `scale_vaapi` left unlabelled (with wf-recorder's own NV12 filter written out), `hwupload` for frames from another GPU, the plain-colour retry, no ffmpeg binary, the GStreamer caps (VA memory caps included, and the unpinned chain as before 0.9.0), and Hyprland retrying an encoder without the colour settings before moving on to the next one |
| `test_keyboard.py` | typing: `KeyCodeTyper` (Shift added around capitals, Ctrl shortcuts, unknown keysyms skipped, stray releases, letters released before Ctrl), `Keymap` against the real libxkbcommon (US layout, AltGr and Unicode keysyms, an unknown layout), `KeyRouter` releasing held keys on disconnect, `PhoneInput` with `KEYS` frames and the `keys` field of `INPT`, the Plasma `kxkbrc` and Hyprland `kb_*` layout readers, and `KwinKeyboard` sending keysyms on new KWin, key codes on older KWin, and no keyboard on the oldest |
| `test_pointer.py` | pointer mode: `PointerRouter` (a move before every press, a drag let go on disconnect, unknown buttons, stray releases), `PhoneInput` with `PNTR` frames and the `pointer` field of `INPT`, malformed frames ignored, Hyprland's `layout_geometry`, the uinput pointer turning a fraction of the phone's monitor into a layout position, and `KwinPointer`'s helper commands (and no pointer on old KWin) |
| `test_update_check.py` | the "newer release is out" check: version parsing and numeric comparison, asking on every start with the cached ETag (304 keeps the answer), keeping the last answer when offline or rate limited, a generic User-Agent, odd GitHub answers ignored, and `TANDEM_NO_UPDATE_CHECK` |
| `test_frame_rate.py` | the frame-rate agreement (`frame_rate.py`): reading `RATE` frames (optional fields, nonsense entries skipped, long lists cut, bad `sustained_fps` dropped); the decoder's claim by macroblocks, either way round; each phone's limit (never above the configured rate, the fastest refresh rate, 59.94 Hz taking 60, no lowering for even pacing, claims floored at 30, measured and refresh rates at 15); the slowest phone deciding and phones without a report limiting nothing; `DeviceFit` making one restart for a `SIZE` and `RATE` together and none for an unchanged rate; the broadcaster keeping reports and rechecking when a limiting phone leaves (not when the last one does) and when any phone connects (older apps send no report); `apply_stream_changes` lowering and raising the rate, keeping it with nobody watching, putting it into a resize (one Hyprland mode change), judging the decoder at the new size, and keeping the old rate when the backend refuses; the banner's `fps` / `fps_max` / `fps_reason`, overriding the banner file's fps; GNOME and KDE capping a Max FPS above 60 to their virtual monitors' 60 (`cap_to_capture_rate`, with the reason in the log line the TUI reads), Hyprland not capped; Hyprland's `set_refresh`; the TUI reading `stream fps is now …` |
| `test_device_fit.py` | fit to device: reading `SIZE` frames (and their `now` flag), a phone turned to portrait getting a tall monitor, a turn applied without the settle wait, the banner's `fit` field, the size caps and rounding, the remembered size, one resize per burst of reports and none with two phones, `resize_monitor` putting the old size back when a backend fails, the resize running between stopping and starting the encoder, each backend's `resize()` and touch, keyboard and pointer retargeting (typing broke after a turn to portrait on KDE and GNOME), and the *Fit to device* setting in the TUI |
| `test_tui_log_and_encoder.py` | the Encoder setting reaching the daemon, the daemon log file (`~/.local/state/tandem/tandemd.log`, one per TUI session), and the live view wrapping log lines instead of cutting them off, and the `encoding: X on the GPU/CPU` line every backend logs, shown on the live view's Stream row |
| `test_layout.py` | `backends/layout.py`: `place_beside`, `valid_scale`, the side phrases in log messages |
| `test_gnome_capture.py` | the GNOME backend's `start_capture` / `stop_capture` command line and process handling |
| `test_gnome_layout.py` | issue #13: the user's layout (mode, refresh rate, scale, rotation, position, primary) put back around the virtual monitor after Mutter's default layout; Mutter's layout kept when a monitor was unplugged or added since, a saved mode is gone, the saved layout has a gap, or the layout mode can't be switched; every layout sent checked against Mutter's rules (one primary, no overlaps, no detached monitor); the layout restored when Tandem stops; which display changes become the saved layout; capture restarts after a display change and after Tandem's own placement, never for the echo of its own change, and only once with a Mutter that makes a new monitor for every pipeline |
| `test_gnome_dbus_worker.py` | `_DBusWorker`, the thread GNOME input and the layout watcher run their D-Bus calls on: calls run in order on it, also with PyGObject before 3.56, which passes the source callback an argument |
| `test_firewall_and_distro.py` | the firewall check never making polkit ask for a password (issue #14: `pkcheck` first, then firewalld or its saved zone files), and openSUSE detection, `zypper` and its package names |
| `test_core_dispatch.py` | `core.DEPS` rows (the optional encoder rows include `VA-API (GStreamer)`, Arch's separate `gst-plugin-va`) and the functions that ask the backend's hooks: `touch_setup_check`, `remove_virtual_output`, `primary_monitor_desc` |
| `test_kde_layout.py` | `backends/kde.py`: parsing `kscreen-doctor -j` (fixtures in `fixtures/kde/`) and placement planning, including the left/up shift and the primary fix, and putting the user's latest layout back on teardown (issue #13: mode by name, a changed set of monitors left to KWin, an output that lingers left alone) |
| `test_kde_backend.py` | the KDE backend against a fake helper that speaks the real line protocol: setup, retries, capture, touch lines, teardown |
| `test_kde_kwin_helper.py` | `backends/kwin_helper.py`: paths, the rebuild decision, the desktop entry, and a real build when a compiler and the Wayland headers are installed |
| `test_system.py` | `backends/system.py`: atomic file replacement, the process behind a UNIX socket, a process's command line and environment from a fake `/proc` |
| `test_integration.py` | the TUI and installer texts that depend on the backend: touch setup with and without a runnable fix, the Dependencies notes, no backend labelled beta, `install.sh` syntax, which release it downloads (`TANDEM_VERSION`), and that a package manager run from the piped installer never reads the script's own stdin |

## App tests

The Android app has JVM unit tests in `android/app/src/test/` (no phone or
emulator needed):

```bash
cd android && JAVA_HOME=/opt/android-studio/jbr ./gradlew testDebugUnitTest
```

| Class | Covers |
|---|---|
| `UpdateCheckTest` | version parsing and ordering, betas, and which release the update card offers |
| `KeysymsTest` | characters to keysyms (Latin-1 is its own keysym, the rest Unicode), the `KEYS` body, and `TextToKeys`: plain commits, composing words sending only the difference, autocorrect replacing only what changed, a finished word not retyped, deletes shortening the composing word, an emoji as one Backspace |
| `FrameRatesTest` | the display mode for a stream (the highest whole multiple of its fps, else the highest rate), rounding a measured rate down to a standard one, the fastest decoder rate by its performance points' macroblock throughput (a 1080p@60 + 4K@30 phone claims 90 at 2400x1080, not 30; no claim when no point fits), and the `RATE` body's shape and caps |
| `DecodeLoadMeterTest` | telling a decoder too slow for the stream from a network hiccup: one catch-up is not enough, two with the decoder busy report the rate it rendered, an idle decoder or one keeping up is never blamed, reports only go down, a stalled decoder rendering next to nothing is no measurement, and catch-ups far apart don't add up |
| `OrientationWatcherTest` | the phone's turn from the screen as drawn: held as drawn is no turn, a landscape app held upright and a portrait app on its side are quarter turns, the snap angle, and wrapping around 360 degrees |

When you add a backend, add its module hooks to the registry tests by
registering it (they check every entry in `backends.NAMES`), and add tests for
its parsers and placement planning with sample compositor output in
`tests/fixtures/`.
