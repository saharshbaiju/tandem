# Tandem distribution and releases

## How users get Tandem

| Piece | Channel | What the user does |
| --- | --- | --- |
| PC side (Python, no build step) | `install.sh` from the `main` branch. It downloads the latest release's `tandem-linux.tar.gz`, or the `main` tarball if no release exists yet. `TANDEM_VERSION=<tag>` picks a specific release instead (see *Beta releases*) | `curl -fsSL https://raw.githubusercontent.com/saharshbaiju/tandem/main/install.sh \| bash`, then `tandem` |
| Phone app | GitHub Releases: one APK, `Tandem.apk`, whose name never changes, so `releases/latest/download/Tandem.apk`, the website and the installer's hint always point at it. The release page shows which version it is. Releases up to 0.9.1 also carried `Tandem-<version>.apk` (the same file) and a debug build. The website's Download buttons open the release page, where the file is tapped. Chrome on Android can leave an APK fetched directly through GitHub's redirects stuck at 100 %. The APK is signed with the Tandem release key | Download on the phone, then install |

The installer does not depend on the distribution. It asks `linux/core.py` which
packages are missing for this distribution and desktop, using the same list as the
TUI's Dependencies screen, and installs them with apt, dnf or pacman. Nothing is
compiled at release time, so the same tarball works on every distribution. The
one native piece, the KWin helper for KDE Plasma, ships as C source in
`linux/kwin-helper/` and is compiled on the user's machine (by the installer, or
on the daemon's first start).

Verified: `install.sh` on Ubuntu 24.04 in a fresh container installs the packages
and the `tandem` command, which resolves in a new shell. The GNOME backend streams
on Ubuntu 24.04 (Mutter 46, x264enc) and on Fedora 42 (Mutter 48, openh264enc).

## Signing key: keep it safe

Android installs an update only if it is signed with the **same key** as the app
already installed. The release key lives outside the repository:

```
~/.config/amvd-release/amvd-release.jks          keystore (alias "amvd"; the file name predates the rename)
~/.gradle/gradle.properties                      TANDEM_KEYSTORE / TANDEM_KEYSTORE_PASSWORD / TANDEM_KEY_ALIAS
```

**Back up both** in a password manager or on an encrypted drive. If they are lost,
every user must uninstall the app before the next version can be installed. Never
commit them. Without these properties, `assembleRelease` falls back to the debug
key. That is fine for local testing, but such a build must not be published.

The build reads the `TANDEM_*` names. It also accepts the older `ASEXT_*` names as
a fallback (see `android/app/build.gradle.kts`).

Debug builds use their own package ID (`applicationIdSuffix ".debug"`) and the name
*Tandem (debug)*. A debug build and the release app install side by side, and they
never replace each other.
Debug builds are for development only (`adb install` from a local build) and
are not published.

## Names

The project was called amVD up to version 0.4.x. Its app was called Screen Extender,
with the package `com.archextender`, and its command was `amvd`. Since 0.5, every
name is **Tandem**:

| What | Current name | Notes for users upgrading from 0.4.x |
| --- | --- | --- |
| Android package | `io.github.saharshbaiju.tandem` | Installs as a new app next to Screen Extender. Uninstall the old app by hand. Pairing is needed again in any case |
| QR code and deep link | `tandem://` | An old `asext://` QR code scanned in Tandem asks for the computer to be updated |
| Command and install directory | `tandem`, `~/.local/share/tandem` | `install.sh` removes the old `amvd` install |
| Config directory | `~/.config/tandem` | Moved on first run. Settings, pairing key and TLS certificate are kept |
| System files | `70-tandem-uinput.rules`, `tandem-uinput.conf`, `90-tandem-usb-tether.network` | Older `amvd` system files keep working. Nothing to do |
| Release assets | `Tandem.apk`, `tandem-linux.tar.gz` | Older releases used `amVD-<v>.apk` and `amvd-linux.tar.gz` |
| GitHub repository | `saharshbaiju/tandem` | Renamed on GitHub. Releases, tags and stars were kept, and old URLs redirect |

The 0.5.0 release notes describe the rename.

## Cutting a release

1. Increase `versionCode` by one, and update `versionName`, in
   `android/app/build.gradle.kts`. Set `VERSION` in `linux/about.py` to the
   same `versionName`: it is what `tandem --version` prints, and a unit test
   fails while the two differ.
2. Build and package:

   ```bash
   V=0.7.0
   (cd android && JAVA_HOME=/opt/android-studio/jbr ./gradlew assembleRelease)
   mkdir -p dist
   cp android/app/build/outputs/apk/release/app-release.apk dist/Tandem.apk
   tar --exclude=__pycache__ --exclude=linux/kwin-helper/build -czf dist/tandem-linux.tar.gz linux LICENSE NOTICE
   # the .deb, built on the oldest supported Ubuntu (see PACKAGING.md)
   docker run --rm -v "$PWD":/src:ro -v "$PWD/dist":/out ubuntu:24.04 bash -c \
     'apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq \
        dpkg-dev gcc make pkgconf libwayland-dev libwayland-bin python3 >/dev/null &&
      cp -r /src /build && /build/packaging/debian/build-deb.sh /out'
   (cd dist && sha256sum Tandem.apk tandem-linux.tar.gz tandem-extender_*.deb > SHA256SUMS)
   ```

3. Commit, tag and publish:

   ```bash
   git tag -a v$V -m "Tandem $V" && git push origin main v$V
   gh release create v$V dist/Tandem.apk \
       dist/tandem-linux.tar.gz dist/tandem-extender_*.deb dist/SHA256SUMS \
       --title "Tandem $V" --notes-file <notes>
   ```

4. Update the AUR package `tandem-extender` (the `-git` one updates itself):
   set `pkgver=$V` and `pkgrel=1` in `packaging/arch/tandem-extender/PKGBUILD`,
   then follow *Updating the AUR* in [PACKAGING.md](PACKAGING.md). Betas are not
   published to the AUR.

`install.sh` fetches `releases/latest/download/tandem-linux.tar.gz` unless
`TANDEM_VERSION` names a tag. A new release is therefore picked up by running
the install command again.

## Beta releases

A beta (`V=0.7.0-beta.1`, tag `v0.7.0-beta.1`) is built and tagged the same
way, but published as a GitHub **pre-release**: add `--prerelease` to
`gh release create`. GitHub's `releases/latest` skips pre-releases, so the
website's Download buttons, the README's install line and plain `install.sh`
keep giving everyone the last stable release. The app (0.8.0 and later)
does offer a beta that is newer than the last stable release, in a card that
asks whether the user wants to try it (see ANDROID.md, *Update check*). Testers install the beta by
naming its tag, which makes `install.sh` download that release's
`tandem-linux.tar.gz` (and stop with an error, rather than fall back, if the
tag has none):

```bash
curl -fsSL https://raw.githubusercontent.com/saharshbaiju/tandem/v0.7.0-beta.1/install.sh | TANDEM_VERSION=v0.7.0-beta.1 bash
```

Fetch `install.sh` from the tag, as above, so the installer is the one that
shipped with the release it installs (older copies of `install.sh` ignore
`TANDEM_VERSION` and would install the latest stable release). Testers take the
phone app from the pre-release's page (`releases/tag/v0.7.0-beta.1`), which the
installer prints at the end. Android orders versions by `versionCode`, so a
beta still needs its own, higher `versionCode`.

## Planned distribution channels

- **F-Droid** for the app. It needs a reproducible build without the Play services
  code scanner, or a flavour that leaves the scanner out.
- **Google Play**: the build, listing and Console answers are ready; see
  [PLAY_STORE.md](PLAY_STORE.md). The Play build is the same code with the
  GitHub update check left out (`./gradlew bundleRelease -Ptandem.store=play`);
  the GitHub APK is built exactly as above.
- An apt repository (a PPA) or COPR, so the `.deb` / an RPM update with the
  rest of the system. The AUR packages and the release `.deb` are ready; see
  [PACKAGING.md](PACKAGING.md).
