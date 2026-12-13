<div align="center">

<picture>
  <source media="(prefers-color-scheme: light)" srcset="docs/media/cover-light.png">
  <img src="docs/media/cover-dark.png" alt="Tandem: your Android phone or tablet as a real second monitor for Linux. 3,600+ downloads and 278 GitHub stars in about six weeks. FOSS, with love." width="100%">
</picture>

[Website](https://saharshbaiju.github.io/tandem/) · [Download the app](https://github.com/saharshbaiju/tandem/releases/latest) · [Full guide](docs/GUIDE.md) · [Report a bug](https://github.com/saharshbaiju/tandem/issues/new)

</div>

Tandem turns the Android phone or tablet you already own into a second
monitor for your Linux desktop. It runs natively on both ends, GPU accelerated
and encrypted, with no browser tab streaming your screen, so a window you drag
across keeps up with your hand: about 25 to 45 ms over USB. Scan a QR code,
and your desktop has one more screen. It's what spacedesk is on Windows,
built for Linux and Wayland.

Featured in FOSS United's student newsletter,
[FOSS Clubs Digest, November 2026](https://listmonk.fossunited.org/archive/2026-11-student-newsletter-2714).

## Why native

Most existing solutions stream the desktop to a browser tab or a VNC viewer
on the phone, and each of those layers adds delay. Tandem
is native on both ends. Your compositor creates a real monitor, your GPU
encodes it, and the Tandem app hands every frame straight to the phone's
hardware decoder, with no browser, media player or jitter buffer in between.
The target is about 25 to 45 ms over USB and 30 to 60 ms over Wi-Fi.

## Features

- A real monitor, made by your compositor. Windows move onto it like any other
  display, and *Fit to device* gives it the phone's exact resolution.
- GPU accelerated: your graphics card encodes the monitor (NVENC on NVIDIA,
  VA-API on AMD and Intel) and the phone's hardware decoder shows it, so
  neither CPU does the heavy lifting.
- Touch: tap, scroll and pinch on the phone. Your mouse pointer stays put.
- Typing from the phone's keyboard, with Esc, Tab, Ctrl, Alt, Super and the
  arrow keys on a key bar.
- Pointer mode, so the phone works as a trackpad for apps that only drag with
  a mouse.
- Portrait: turn the phone upright and the monitor can turn with it.
- USB cable, USB tethering or Wi-Fi, and it reconnects by itself if the link
  drops.
- Encrypted: everything between the computer and the phone goes over TLS,
  only a phone that scanned your QR code can connect, and there's no account
  or server in between
  ([SECURITY.md](docs/SECURITY.md)).
- Your other monitors keep their modes, scales and arrangement, and the phone's
  monitor goes away when you disconnect.

Feels like something's missing?
[Open a feature request](https://github.com/saharshbaiju/tandem/issues/new?template=feature_request.yml).

## Runs on

| Desktop (Wayland) | Distributions |
| --- | --- |
| Hyprland | Arch, and anything else running Hyprland |
| GNOME 40 or newer | Ubuntu 22.04 and newer, Fedora 36 and newer, openSUSE |
| KDE Plasma 6 | Arch, CachyOS, EndeavourOS, Fedora KDE, Kubuntu 25.04 and newer, KDE neon, Debian 13, openSUSE |

The phone needs Android 8 or newer. Tandem encodes with NVENC on NVIDIA and
VA-API on AMD and Intel, and falls back to the CPU when neither is there.

## Get started

1. On the computer:

   ```bash
   curl -fsSL https://raw.githubusercontent.com/saharshbaiju/tandem/main/install.sh | bash
   ```

2. On the phone, install `Tandem.apk` from the
   [latest release](https://github.com/saharshbaiju/tandem/releases/latest).
3. Run `tandem`, choose **Start Tandem**, and scan the QR code with the app.

For the lowest latency, turn on USB debugging and plug the phone in, and
Tandem sets up the rest. Setup for each desktop, every option and
troubleshooting are in the [full guide](docs/GUIDE.md). How the pipeline works
is in [ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Future scope

1. Push to Play Store and F-Droid
2. Linux packages: AUR, .deb, AppImage/Flatpak
3. README with a demo GIF and latency, fps and CPU numbers
4. Detect a broken picture from buggy GPU drivers and switch to CPU encoding automatically
5. X11 support (covers Linux Mint/Cinnamon)
6. Test and polish on Mint
7. wlroots support (Sway, river, labwc, Wayfire)
8. Mode that streams an existing output (niri, COSMIC)
9. Pressure-sensitive stylus support
10. Audio forwarding
11. Several phones or tablets as separate monitors at once
12. Mirror mode
13. RTP over UDP with error correction, for lossy Wi-Fi
14. HEVC decoding in the app
15. A latency overlay
16. iOS client
17. Windows support

## Support Tandem

Tandem is free and open source. If it saved you buying a monitor, star the
repo: it helps more people find it. You can also
[sponsor me on GitHub](https://github.com/sponsors/saharshbaiju),
[buy me a coffee](https://www.buymeacoffee.com/saharshbaiw), or pay by UPI
with the QR code on the [website](https://saharshbaiju.github.io/tandem/).
Found a bug? [Open an issue](https://github.com/saharshbaiju/tandem/issues/new)
with your distro, desktop and phone.

<a href="https://www.buymeacoffee.com/saharshbaiw"><img src="website/assets/bmc-button.svg" alt="Buy me a coffee" height="44"></a>

## Stars and downloads

<a href="https://star-history.com/#saharshbaiju/tandem&Date">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/svg?repos=saharshbaiju/tandem&type=Date&theme=dark">
    <source media="(prefers-color-scheme: light)" srcset="https://api.star-history.com/svg?repos=saharshbaiju/tandem&type=Date">
    <img alt="Tandem's stars over time" src="https://api.star-history.com/svg?repos=saharshbaiju/tandem&type=Date&theme=dark">
  </picture>
</a>

<picture>
  <source media="(prefers-color-scheme: light)" srcset="docs/media/downloads-light.svg">
  <img alt="Tandem downloads by version, from GitHub Releases" src="docs/media/downloads-dark.svg">
</picture>

## License

Made by [Saharsh Baiju](https://saharshbaiju.github.io/portfolio/). Tandem is
free software under the [GNU GPL version 3](LICENSE), with a few additional
terms in [NOTICE](NOTICE), such as keeping the credit and giving a fork its own
name.

Looking for the old, detailed README? It's now the [full guide](docs/GUIDE.md).
