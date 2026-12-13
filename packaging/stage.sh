#!/usr/bin/env bash
# Lays out Tandem's PC side the way a distribution package installs it, under
# a staging root. The Arch PKGBUILD and the .deb builder both call this, so the
# two packages hold the same files in the same places:
#
#   /usr/bin/tandem                         -> ../lib/tandem/linux/tandem
#   /usr/lib/tandem/linux/                  the program (Python, unchanged)
#   /usr/lib/tandem/linux/PACKAGED          how to update this package
#   /usr/lib/tandem/linux/kwin-helper/tandem-kwin-helper
#                                           the KWin helper, compiled now
#                                           (only with --helper)
#   /usr/share/applications/tandem.desktop  app-menu entry
#   /usr/share/applications/tandem-kwin-helper.desktop
#                                           lets KWin give the helper its
#                                           protocols (only with --helper)
#
# Not packaged: the udev rule for touch input on Hyprland
# (70-tandem-uinput.rules). It lets the person at the seat create input
# devices, which is more than every user of the package should get without
# asking; Tandem offers it on Hyprland only, with the user's go-ahead (its
# touch setup), as it does for an install.sh copy.
#
# The licence files are the packaging format's business (Arch and Debian keep
# them in different places), so the callers install those.
#
#   packaging/stage.sh --root DIR --update "how to update" [--helper]
#
# Run from anywhere; the sources are the checkout this script is in. With
# --helper the KWin helper is compiled with the Makefile in
# linux/kwin-helper/, passing $CFLAGS and $LDFLAGS through (makepkg and
# dpkg-buildflags set them). Without it, Tandem compiles the helper on the
# user's machine on first use on KDE, as an install.sh copy does.
set -euo pipefail

ROOT="" UPDATE="" HELPER=0
while (( $# )); do
  case "$1" in
    --root)   ROOT="$2"; shift 2;;
    --update) UPDATE="$2"; shift 2;;
    --helper) HELPER=1; shift;;
    *) echo "stage.sh: unknown argument $1" >&2; exit 2;;
  esac
done
[[ -n "$ROOT" && -n "$UPDATE" ]] || { echo "usage: stage.sh --root DIR --update TEXT [--helper]" >&2; exit 2; }

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LIB="$ROOT/usr/lib/tandem"
APPS="$ROOT/usr/share/applications"

# ---- the program
install -d "$LIB" "$ROOT/usr/bin" "$APPS"
rm -rf "$LIB/linux"
cp -r "$SRC/linux" "$LIB/linux"
find "$LIB/linux" -name __pycache__ -prune -exec rm -rf {} +
rm -rf "$LIB/linux/kwin-helper/build"
chmod 755 "$LIB/linux/tandem" "$LIB/linux/start-tandem.sh" "$LIB/linux/tandemd.py" "$LIB/linux/tui.py"
find "$LIB/linux" -type f ! -perm -u+x -exec chmod 644 {} +
printf '%s\n' "$UPDATE" > "$LIB/linux/PACKAGED"
ln -sf ../lib/tandem/linux/tandem "$ROOT/usr/bin/tandem"

cat > "$APPS/tandem.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=Tandem
Comment=Use an Android phone or tablet as a second monitor
Exec=tandem
Icon=video-display
Terminal=true
Categories=Utility;
EOF

# Python helpers that read Tandem's own constants, so the files below can
# never drift from what the program expects.
py() { (cd "$SRC/linux" && python3 -c "$1"); }

# ---- KWin helper (KDE Plasma)
if (( HELPER )); then
  build="$(mktemp -d)"
  trap 'rm -rf "$build"' EXIT
  make -s -C "$SRC/linux/kwin-helper" BUILD_DIR="$build" \
       EXTRA_CFLAGS="${CFLAGS:-}" LDFLAGS="${LDFLAGS:-}"
  install -m 755 "$build/tandem-kwin-helper" "$LIB/linux/kwin-helper/tandem-kwin-helper"
  # The entry must name the binary where it ends up on the user's machine.
  py 'import sys
from backends import kwin_helper
sys.stdout.write(kwin_helper.desktop_entry_text(
    "/usr/lib/tandem/linux/kwin-helper/" + kwin_helper.HELPER_NAME))' \
    > "$APPS/tandem-kwin-helper.desktop"
fi

