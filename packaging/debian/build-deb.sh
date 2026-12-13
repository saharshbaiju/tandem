#!/usr/bin/env bash
# Builds tandem-extender_<version>_<arch>.deb for Debian, Ubuntu and their derivatives.
#
#   packaging/debian/build-deb.sh OUTDIR
#
# Run it on (or in a container of) the OLDEST release the package should
# install on: the KWin helper links against that release's libwayland-client
# and glibc, and newer releases keep those compatible. Ubuntu 24.04 is the
# oldest Tandem supports; RELEASING.md has the one-line podman/docker command
# and docs/PACKAGING.md explains the choices below.
#
# Needs: dpkg-dev, gcc, make, pkgconf, libwayland-dev, libwayland-bin, python3.
set -euo pipefail

OUT="${1:?usage: build-deb.sh OUTDIR}"
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
VERSION="$(cd "$SRC/linux" && python3 -c 'import about; print(about.VERSION)')"
# Debian sorts "0.7.0~beta.1" before "0.7.0"; a plain hyphen would mean a
# Debian revision instead.
DEB_VERSION="${VERSION/-/\~}"
ARCH="$(dpkg --print-architecture)"
ROOT="$(mktemp -d)"
trap 'rm -rf "$ROOT"' EXIT

# Debian's hardening flags (the same ones its own packages are built with).
CFLAGS="$(dpkg-buildflags --get CFLAGS)" LDFLAGS="$(dpkg-buildflags --get LDFLAGS)" \
  "$SRC/packaging/stage.sh" --root "$ROOT" --helper \
  --update "download the new tandem-extender .deb from github.com/saharshbaiju/tandem/releases, then: sudo apt install ./tandem-extender_*.deb"

# Debian keeps the licence in a copyright file; NOTICE's extra terms go along.
DOC="$ROOT/usr/share/doc/tandem-extender"
install -d "$DOC"
{
  echo "Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/"
  echo "Upstream-Name: Tandem"
  echo "Source: https://github.com/saharshbaiju/tandem"
  echo
  echo "Files: *"
  echo "Copyright: 2026 Saharsh Baiju"
  echo "License: GPL-3.0-only with additional terms (see NOTICE)"
  echo " On Debian systems the GPL 3 is in /usr/share/common-licenses/GPL-3."
  echo " The additional terms follow."
  echo " ."
  sed -e 's/^$/./' -e 's/^/ /' "$SRC/NOTICE"
} > "$DOC/copyright"

install -d "$ROOT/DEBIAN"
cat > "$ROOT/DEBIAN/control" <<CONTROL
Package: tandem-extender
Version: $DEB_VERSION
Architecture: $ARCH
Maintainer: Saharsh Baiju <saharshbaiju@gmail.com>
Installed-Size: $(du -sk --exclude=DEBIAN "$ROOT" | cut -f1)
Depends: python3, openssl, libwayland-client0
Recommends: python3-gi, gstreamer1.0-tools, gstreamer1.0-pipewire, gstreamer1.0-plugins-base, gstreamer1.0-plugins-bad, gstreamer1.0-plugins-ugly
Suggests: adb, wf-recorder, libkscreen-bin | libkf5screen-bin, mesa-va-drivers, intel-media-va-driver
Section: utils
Priority: optional
Homepage: https://github.com/saharshbaiju/tandem
Description: Use an Android phone or tablet as a second monitor
 Tandem turns an Android phone or tablet into a real extra monitor for
 Linux (GNOME, KDE Plasma or Hyprland on Wayland), with touch input, over
 USB or Wi-Fi. Run "tandem" and pair the phone app by scanning its QR code.
CONTROL

mkdir -p "$OUT"
deb="$OUT/tandem-extender_${DEB_VERSION}_${ARCH}.deb"
dpkg-deb --root-owner-group -Zxz --build "$ROOT" "$deb" >/dev/null
echo "$deb"
