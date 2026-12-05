# Publishing on Google Play

How the Play Store build differs from the GitHub one, how to build it, and
what to enter in each part of the Play Console. The GitHub release
(`Tandem.apk`, [RELEASING.md](RELEASING.md)) is not affected by any of this.

## The Play build

One code base, two builds, picked with a Gradle property:

| | GitHub (default) | Play |
| --- | --- | --- |
| Command | `./gradlew assembleRelease` | `./gradlew bundleRelease -Ptandem.store=play` |
| Output | `app/build/outputs/apk/release/app-release.apk` | `app/build/outputs/bundle/release/app-release.aab` |
| Update check (asks GitHub for new releases, offers the APK) | On | Off: Play updates the app, and Play's policy forbids sending users elsewhere for updates |
| `BuildConfig.STORE` | `"github"` | `"play"` |

Everything else is the same: package name `io.github.saharshbaiju.tandem`,
version, code and signing key. Without `-Ptandem.store=play` the build is
exactly what ships on GitHub, so the GitHub release process doesn't change.

A Play build without the release key stops with an error, instead of quietly
signing with the debug key (which Play would reject).

```bash
cd android
ANDROID_HOME=$HOME/Android/Sdk JAVA_HOME=/opt/android-studio/jbr \
  ./gradlew bundleRelease -Ptandem.store=play
```

Upload `app/build/outputs/bundle/release/app-release.aab`.

### Version codes

Play and GitHub share `versionCode` and `versionName` in
`android/app/build.gradle.kts`. Every upload to Play needs a higher
`versionCode` than the last one, so make the Play upload part of a normal
release (bump, tag, build both). Name the Play release notes after the
version code: `fastlane/metadata/android/en-US/changelogs/<versionCode>.txt`
(at most 500 characters).

### Signing

Play re-signs apps with an *app signing key* it holds (Play App Signing), and
you upload with an *upload key*. Two choices when creating the app:

- **Use the existing Tandem release key as the app signing key**
  (Console: *Use a different app signing key* → upload it, encrypted with
  Google's PEPK tool). Play builds and GitHub builds then carry the same
  signature, so people can move between them without uninstalling and
  without losing their pairing. Recommended.
- **Let Google generate the key.** Simpler, but Play builds and GitHub
  builds can't update each other: switching means uninstalling first.

The upload key can be the same release key, or a new one kept next to it.

## Store listing

Text and graphics are in `fastlane/metadata/android/en-US/` (the layout that
fastlane `supply` and F-Droid both read):

| File | Console field | Limit |
| --- | --- | --- |
| `title.txt` | App name | 30 characters |
| `short_description.txt` | Short description | 80 characters |
| `full_description.txt` | Full description | 4,000 characters |
| `changelogs/<versionCode>.txt` | Release notes | 500 characters |
| `images/icon.png` | App icon, 512 × 512 | from the launcher icon |
| `images/featureGraphic.png` | Feature graphic, 1024 × 500 | from `docs/media/cover.html`, without the download and star counts (Play doesn't allow those in graphics) |
| `images/phoneScreenshots/` | Phone screenshots | **still to add:** 2 to 8, 16:9 or 9:16, at least 1080 px on the short side for the larger listing |
| `images/sevenInchScreenshots/`, `images/tenInchScreenshots/` | Tablet screenshots | optional; needed to be featured for tablets |

Screenshots should show the real thing: a desktop on the phone in landscape
and in portrait, the connect screen, the key bar while typing. Take them on a
phone with `adb exec-out screencap -p > shot.png` while streaming a real
desktop, not the test pattern.

Other listing settings:

- **Category:** Tools
- **Tags:** Productivity, Remote desktop (whatever is closest)
- **Contact email:** required by Play and shown publicly. Use an address you're
  happy to publish.
- **Website:** https://saharshbaiju.github.io/tandem/
- **Privacy policy:** https://saharshbaiju.github.io/tandem/privacy.html
  (`website/privacy.html`; it goes live when `website/` is pushed to main)

## App content (Policy → App content)

**Privacy policy:** the URL above.

**Ads:** No, the app contains no ads.

**App access:** *All or some functionality is restricted.* Reviewers can't use
the app without a Linux computer running Tandem. Give them instructions and,
ideally, a short video:

> Tandem is a second-monitor app: it shows the screen of a Linux computer
> (Hyprland, GNOME or KDE Plasma on Wayland) running the free Tandem program
> from https://github.com/saharshbaiju/tandem. On the computer, install it
> with the one-line command in the README, run `tandem`, choose Start Tandem,
> and scan the QR code it shows with the app's Scan button. No login or
> account is needed. A video of the app in use: <link>.

**Content rating (IARC questionnaire):** category *Utility, productivity,
communication or other*. Answer No to violence, sexuality, language,
controlled substances, gambling. "Can users interact or exchange
content?" No (the app only shows the user's own computer). "Does the app
share the user's location?" No. "Does it allow purchases?" No. Expected
rating: Everyone / PEGI 3.

**Target audience:** 18 and over (or 13+). It's a desktop tool, not
designed for children; choosing an adult audience avoids the Families
policy requirements.

**News app:** No. **COVID-19 app:** No. **Government app:** No.
**Financial features:** none.

**Data safety:** the app sends nothing to the developer. Video, touches and
keys go only between the phone and the user's own computer, which Play does
not count as collection. The one thing to declare comes from Google's code
scanner (ML Kit, part of Google Play services), which Google says may send
it diagnostics. Check the current list on
[Google's ML Kit data disclosure page](https://developers.google.com/ml-kit/android-data-disclosure)
before submitting. At the time of writing that means:

| Question | Answer |
| --- | --- |
| Does the app collect or share any required user data types? | Yes (only through the ML Kit code scanner) |
| Is all collected data encrypted in transit? | Yes |
| Can users request that data be deleted? | No (it is Google's diagnostics data; say so in the description if asked) |
| Data types | *App info and performance → Diagnostics* and *Device or other IDs*, as listed by Google for ML Kit; collected, not shared; processed ephemerally: No; required; purpose: Analytics |

If the app ever replaces Google's scanner with an open-source one (needed
for F-Droid anyway), the answer becomes "No data collected".

**Permissions:** the app uses only INTERNET, ACCESS_NETWORK_STATE,
ACCESS_WIFI_STATE and WAKE_LOCK, none of which need a declaration form.

## Testing tracks

A personal developer account created after November 2023 has to run a
**closed test with at least 12 testers, opted in for 14 days in a row**,
before it can apply for production access. Plan for it:

1. Create the app, fill in the listing and app content.
2. Upload the `.aab` to a closed testing track and add testers by email list
   or Google Group. Each tester opts in through the link and installs from
   Play.
3. After 14 days, apply for production in the Console (it asks how the
   test went and what changed).

An organisation account skips this.

## Checklist

- [ ] Release key available (`TANDEM_KEYSTORE` / `ASEXT_KEYSTORE` and passwords)
- [ ] `versionCode` bumped and the release tagged, as in RELEASING.md
- [ ] `changelogs/<versionCode>.txt` written
- [ ] `./gradlew bundleRelease -Ptandem.store=play` builds
- [ ] Emulator smoke test of the same code (connect, stream, touch, typing)
- [ ] Phone screenshots added
- [ ] `website/privacy.html` live (push `website/` to main)
- [ ] App created in the Console; Play App Signing set up with the Tandem key
- [ ] Listing, contact email, privacy URL, app access, content rating, target audience, data safety filled in
- [ ] Closed test running with 12+ testers for 14 days
- [ ] Production access applied for
