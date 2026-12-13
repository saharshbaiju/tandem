# Packaging Tandem for Linux distributions

Besides `install.sh`, Tandem's PC side is packaged for the AUR (Arch and its
derivatives) and as a `.deb` (Debian, Ubuntu and theirs). Everything lives in
`packaging/`:

```
packaging/stage.sh                        lays out the files a package installs (shared)
packaging/arch/tandem-extender/            AUR package, built from a release tag
packaging/arch/tandem-extender-git/        AUR package, built from the latest commit
packaging/debian/build-deb.sh             builds tandem-extender_<version>_<arch>.deb
```

## The words, in short

- **Package**: one file holding a program plus a list of what it needs. The
  package manager (pacman on Arch, apt on Debian/Ubuntu) installs it, updates
  it with the rest of the system, and removes every file it installed.
- **Official repositories** (Arch's `core`/`extra`, Debian's `main`): packages
  built and signed by the distribution's own maintainers. Getting in takes an
  Arch package maintainer or a Debian developer to adopt the package; a
  project can't add itself.
- **AUR** (Arch User Repository): a place where anyone with an account can
  publish a *recipe* (a `PKGBUILD`), not a built package. Users' AUR helpers
  (`yay`, `paru`) download the recipe, build the package on their machine and
  install it with pacman. That is how most Arch users install software outside
  the official repositories, and it is the realistic way onto Arch.
- **`-git` package**: an AUR recipe that builds the latest commit instead of a
  release, for people who want fixes before they are released.
- **`.deb`**: Debian's package format, also used by Ubuntu, Mint, Pop!_OS and
  others. Attached to a GitHub release, users install it with
  `sudo apt install ./tandem-extender_*.deb`; apt then pulls in its dependencies.
  It doesn't update by itself, because no repository serves it.
- **PPA / apt repository**: a server apt checks for updates. With one, a
  `.deb` updates along with the system. A later step, not done yet.

## Why "tandem-extender"

The AUR name `tandem` was already taken by an unrelated project (a project
coordination TUI), and AUR names must be unique. The packages are called
`tandem-extender` and `tandem-extender-git` (it extends the desktop onto the
phone, and echoes the project's first name, Screen Extender); the command
stays `tandem`. That other package also installs `/usr/bin/tandem`, so ours
declares `conflicts=('tandem')`: pacman won't install both.

## What a package installs

`packaging/stage.sh` puts the same files in the same places for both formats:

| Path | What |
| --- | --- |
| `/usr/bin/tandem` | symlink to the launcher |
| `/usr/lib/tandem/linux/` | the program, unchanged from the repository |
| `/usr/lib/tandem/linux/PACKAGED` | one line: how to update this package (the TUI shows it when a new release is out, in place of the `install.sh` command) |
| `/usr/lib/tandem/linux/kwin-helper/tandem-kwin-helper` | the KWin helper, compiled when the package is built, with the distribution's hardening flags |
| `/usr/share/applications/tandem.desktop` | app-menu entry |
| `/usr/share/applications/tandem-kwin-helper.desktop` | lets KWin 6.7 and older give the helper its protocols |

How the program behaves in a package:

- **KWin helper.** `backends/kwin_helper.py` uses the packaged binary when
  it exists (`packaged()`): nothing is compiled on the user's machine, so no
  compiler is needed, and no desktop entry is written to the user's home when
  the system one already names the binary. A copy from `install.sh` or a
  checkout has no packaged binary and builds its own, as before.
- **Python's bytecode cache** goes to `~/.cache/tandem/pycache` (the launcher
  sets `PYTHONPYCACHEPREFIX` when it finds `PACKAGED`), so nothing is ever
  written under `/usr`, and removing the package removes everything.
- **Touch input on Hyprland** needs the udev rule for `/dev/uinput`. It is
  *not* in the package: it lets the person at the seat create input devices,
  which every user of the package shouldn't get without asking. Tandem offers
  it on Hyprland only, with the user's go-ahead (`t` in the live view), as
  with `install.sh`.
- **Desktop-specific dependencies** (GStreamer for GNOME and KDE, wf-recorder
  for Hyprland, libkscreen for KDE…) are optional (`optdepends` on Arch,
  `Recommends`/`Suggests` on Debian), since each desktop needs different ones.
  Tandem's Dependencies screen lists what is still missing and installs it.

## Testing the packages

Always in a clean container, which proves the dependency list is complete:

```bash
# Arch: build, test (check() runs the unit tests), lint and install
cd packaging/arch/tandem-extender          # or point source= at a local tarball
docker run --rm -v "$PWD":/w archlinux:latest bash -c '
  pacman -Syu --noconfirm --needed base-devel namcap git >/dev/null
  useradd -m b && cp -r /w /home/b/w && chown -R b /home/b/w
  echo "b ALL=(ALL) NOPASSWD: ALL" > /etc/sudoers.d/b
  cd /home/b/w && su b -c "makepkg -s --noconfirm" && namcap PKGBUILD *.pkg.tar.zst'

# Debian/Ubuntu: build on the oldest supported release (Ubuntu 24.04), then
# install the result on others (debian:trixie, ubuntu:latest)
docker run --rm -v "$PWD":/src:ro -v /tmp/out:/out ubuntu:24.04 bash -c '
  apt-get update -qq && apt-get install -y -qq dpkg-dev gcc make pkgconf \
    libwayland-dev libwayland-bin python3 >/dev/null &&
  cp -r /src /build && /build/packaging/debian/build-deb.sh /out'
```

Expected namcap notes (checked, not problems): *glib2 not included*
(PyGObject is optional, see above), *uninstalled dependency* for Tandem's own
modules (`backends`, `keyboard`…), *openssl may not be needed* (Tandem runs the
`openssl` command, which namcap can't see), and the `-debug` package's
build-id symlink.

The `.deb` is built on the oldest Ubuntu Tandem supports because the KWin
helper links against that release's glibc and libwayland-client; newer
releases stay compatible with older ones, not the other way round.

## AUR rules this follows

From the [AUR submission guidelines](https://wiki.archlinux.org/title/AUR_submission_guidelines):

- Not in the official repositories, and no duplicate in the AUR (the AUR
  `tandem` is a different program; see *Why "tandem-extender"*).
- Supports x86_64. Builds from source: no `-bin` suffix; the release
  recipe has no suffix, the one that follows `main` ends in `-git`.
- `conflicts`, never `replaces`, for the other `tandem`.
- A `# Maintainer:` line at the top with the address disguised
  (`name at domain dot tld`).
- A licence for the recipe itself: each package folder has a `LICENSE`
  (0BSD, as the guidelines encourage). It covers only the AUR files;
  Tandem stays GPL-3.0 (`license=` in the PKGBUILD says so).
- A `.gitignore` that keeps everything but the recipe files out of commits.
- `.SRCINFO` regenerated on every metadata change.

## Publishing to the AUR (once)

1. Create an account on <https://aur.archlinux.org>.
2. Make a key pair just for the AUR, so it can be revoked on its own, and
   tell SSH to use it:

   ```bash
   ssh-keygen -f ~/.ssh/aur
   cat >> ~/.ssh/config <<'CONFIG'
   Host aur.archlinux.org
     IdentityFile ~/.ssh/aur
     User aur
   CONFIG
   ```

   Paste `~/.ssh/aur.pub` into *My Account → SSH Public Key*.
3. Clone each package (an empty repository is expected: cloning a name that
   doesn't exist yet is how it is created), and set who the commits are by.
   Commits pushed to the AUR are public and very hard to change:

   ```bash
   git -c init.defaultBranch=master clone ssh://aur@aur.archlinux.org/tandem-extender-git.git
   cd tandem-extender-git
   git config user.name "Saharsh Baiju"
   git config user.email "saharshbaiju@gmail.com"
   ```

4. Copy the recipe files in, run makepkg once (for `-git` that also writes
   the real version into the PKGBUILD), regenerate `.SRCINFO`, then commit and
   push. The AUR only accepts pushes to `master`:

   ```bash
   cp ~/tandem/packaging/arch/tandem-extender-git/{PKGBUILD,.SRCINFO,LICENSE,.gitignore} .
   makepkg -s                          # builds and tests it; sets pkgver
   makepkg --printsrcinfo > .SRCINFO
   git add PKGBUILD .SRCINFO LICENSE .gitignore
   git commit -m "Initial release: Tandem, Android phone as a second monitor"
   git push
   ```

Only these four files go to the AUR: no built packages, no tarballs. If a
push is refused because `.SRCINFO` was missing from the last commit, add it
with `git commit --amend`.

`tandem-extender-git` can be published as soon as `packaging/` is on `main`.
`tandem-extender` builds from a release tarball, so it needs a release that
contains `packaging/` (the first one after 0.10.0): until then `stage.sh`
isn't in the tarball.

After publishing: read the package's comments and act on them, don't post
a comment for every new version, and if Tandem ever can't be maintained
there, disown the package in the AUR web interface rather than leave it.

## Updating the AUR

For each release (RELEASING.md, step 4), in `packaging/arch/tandem-extender/`:

```bash
sed -i "s/^pkgver=.*/pkgver=$V/; s/^pkgrel=.*/pkgrel=1/" PKGBUILD
updpkgsums                         # writes the release tarball's real sha256
makepkg --printsrcinfo > .SRCINFO  # must be regenerated on every change
```

Test it as above, commit the change here, then copy `PKGBUILD` and
`.SRCINFO` into the AUR clone, commit with a message that says what changed
(e.g. "Update to 0.11.0") and push.

- A change to the packaging alone (a new dependency, a build fix) bumps
  `pkgrel`, so users get it.
- A typo or comment fix bumps nothing.
- `tandem-extender-git` gets no commit per release, and never one that only
  bumps `pkgver`: AUR helpers already rebuild `-git` packages from new
  commits (`yay -Syu --devel`). It gets a commit only when its build itself
  changes.

The release recipe ships with `sha256sums=('SKIP')` in this repository only
because the tarball for the next version doesn't exist yet; `updpkgsums`
replaces it before anything is pushed to the AUR. Never push a release
recipe to the AUR with `SKIP` (it's fine for `-git`, whose source changes
with every commit).
