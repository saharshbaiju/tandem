#!/usr/bin/env bash
# Convenience launcher for the Tandem daemon (no TUI).
#
#   ./start-tandem.sh [usb|wifi] [extra tandemd args...]
#
# Prints the pairing QR code (scan it with the phone app), then runs the daemon
# in the foreground with its logs on stderr. The desktop backend (Hyprland,
# GNOME or KDE Plasma) is auto-detected; force one with --backend.
#
#   usb  : USB tethering (NO USB debugging) — the tether address goes first in
#          the QR. Enable 'USB tethering' on the phone before scanning.
#   wifi : the LAN address goes first in the QR.
set -euo pipefail

MODE="${1:-usb}"; shift || true
PORT="${PORT:-5000}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$HERE/python.sh"   # the system Python, not whatever python3 is on PATH
tandem_pycache_outside_package "$HERE"
PY="$(tandem_python)" || { echo "python3 is required" >&2; exit 1; }

if [[ "$MODE" != "usb" && "$MODE" != "wifi" ]]; then
  echo "usage: $0 [usb|wifi] [extra tandemd args]"; exit 1
fi

# Another program on the port: move to the next free one (core.choose_port).
PORT_FILE="$(mktemp)"
trap 'rm -f "$PORT_FILE"' EXIT
TANDEM_HERE="$HERE" "$PY" - "$MODE" "$PORT" "$PORT_FILE" <<'EOF'
import os, sys
sys.path.insert(0, os.environ["TANDEM_HERE"])
import core, qr
cfg = core.load_config()
cfg.transport, cfg.port = sys.argv[1], int(sys.argv[2])
note = core.choose_port(cfg)
if note:
    print(f"\n  {note}\n")
with open(sys.argv[3], "w") as f:
    f.write(str(cfg.port))
uri = core.connect_uri(cfg)
# black modules on a white field, whatever the terminal theme is
for line in qr.render_halfblocks(qr.encode(uri, "M"), quiet=2):
    print("  \033[30;47m" + line + "\033[0m")
print(f"\n  Scan with the Tandem app, or type one of these addresses")
print(f"  and the pairing code:")
for ip in core.candidate_ips(cfg):
    print(f"    {ip}:{cfg.port}")
print(f"\n  pairing code  {core.pairing_code()}")
if cfg.transport == "usb" and not core.usb_tether_ip():
    print("\n  (no USB-tether link yet: enable 'USB tethering' on the phone,"
          " then rerun so its address is in the QR)")
print()
EOF

# The QR carries the pairing key and the TLS certificate's fingerprint
# (core.connect_uri creates both on first use); the daemon admits only phones
# that prove they know that key (see secure_link.py).
# Ctrl+C or closing the terminal (SIGHUP) stops the daemon cleanly: it stops
# the encoder and removes the virtual monitor. `kill -USR1 <pid>` re-reads
# --banner-file (live side/scale changes) instead.
KEY_FILE="$HOME/.config/tandem/pairing-key"   # core.PAIRING_KEY_PATH
PORT="$(cat "$PORT_FILE")"
rm -f "$PORT_FILE"
exec "$PY" "${HERE}/tandemd.py" --port "${PORT}" \
  --pairing-key-file "${KEY_FILE}" "$@" </dev/null
