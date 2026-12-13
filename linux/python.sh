# Sourced by tandem, start-tandem.sh and install.sh: pick the Python to run with.
#
# The distro's own interpreter (/usr/bin/python3) is the one the dependencies
# are installed into (python-gobject / python3-gi / python3-gobject) and whose
# curses finds the system terminfo database. A `python3` that merely comes
# first on PATH — conda/miniconda, pyenv, a venv, Homebrew — has neither: it
# reports "python gi missing" no matter how often the package is installed, and
# conda's curses dies with "setupterm: could not find terminfo database".
#
# Override with TANDEM_PYTHON=/path/to/python3 (it then needs PyGObject itself).
tandem_python() {
  if [[ -n "${TANDEM_PYTHON:-}" ]]; then
    printf '%s\n' "$TANDEM_PYTHON"
  elif [[ -x /usr/bin/python3 ]]; then
    printf '%s\n' /usr/bin/python3
  else
    command -v python3
  fi
}

# A copy installed by a distribution package (packaging/stage.sh leaves a
# PACKAGED file in it) lives under /usr, which belongs to the package
# manager: Python's bytecode cache goes to ~/.cache/tandem instead, so even a
# run as root never leaves files there that removing the package would miss.
tandem_pycache_outside_package() {
  if [[ -f "$1/PACKAGED" && -z "${PYTHONPYCACHEPREFIX:-}" ]]; then
    export PYTHONPYCACHEPREFIX="${XDG_CACHE_HOME:-$HOME/.cache}/tandem/pycache"
  fi
}
