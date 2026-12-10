# Lock & Land phone app (first version)

A companion for the desktop app, for Android and iPhone. It shows your **review list**, the jobs **waiting for you**
and your **tracker**, and lets you skip a job, ask for a new letter, hand off a web application (copies the letter and
opens the ad in your phone's browser), press **I applied** and move a tracker stage. **All jobs** searches every job
(words, list) and shows one job with its fit notes, letter, the ad and its history; **Add a job** sends an ad you found
to your computer, which scores it and writes the letter (it then appears under Review). The routes are in
`docs/PHONE_API.md`. Letters and scores are still
made by Lock & Land on your computer; the phone runs no AI. Email applications are always approved on the computer.

It talks only to Lock & Land on your own computer, over your Wi-Fi (or a VPN to your computer), through the optional
**phone link** (Configuration > Phone app). The link is encrypted with a certificate made on your computer and pinned
by the phone, and every request carries the token from the pairing code. The phone stores only the pairing code, in
the iOS Keychain or Android Keystore; job data stays in memory while the app is open. See `jobhunter/phonelink.py`
and DESKTOP.md.

**Try the demo** on the pairing screen shows invented jobs with no computer at all.

## Get the builds

Every pull request and push to `main` that changes `mobile/` runs the `mobile` workflow (Actions tab), which makes:

| Artifact | What |
|---|---|
| `LockAndLand-android` | `LockAndLand-android.apk`, signed with a throwaway debug key (fine for the emulator and sideloading) |
| `LockAndLand-ios-unsigned` | `LockAndLand-ios-unsigned.ipa`, unsigned; Sideloadly signs it with your Apple ID when it installs it |

With the GitHub CLI signed in (one line each, PowerShell), the latest run of a branch:

```powershell
gh run download -R jeancardierg/lock-and-land -n LockAndLand-android -D "$HOME\Downloads\LockAndLand-mobile"
gh run download -R jeancardierg/lock-and-land -n LockAndLand-ios-unsigned -D "$HOME\Downloads\LockAndLand-mobile"
```

Add `<run id>` after `download` to pick a specific run. Compare the file with the `SHA256SUMS-*.txt` next to it:
`Get-FileHash "$HOME\Downloads\LockAndLand-mobile\LockAndLand-android.apk"`.

## Turn on the phone link (computer)

1. Install the Lock & Land build that has the phone link (Configuration shows a **Phone app** section).
2. Configuration > Phone app > **Turn on**, then **Yes** in the dialog.
3. If Windows Defender Firewall asks, allow Lock & Land on **private networks only**. Your home Wi-Fi must be set as
   a private network in Windows (Settings > Network & internet > Wi-Fi > your network > Private).
4. The card shows a QR code, the computer's addresses and the port (8503). **Unpair phones** makes a new code and
   disconnects every phone. **Turn off** closes the port.

## Android emulator on Windows

1. Install Android Studio (free): `winget install -e --id Google.AndroidStudio`
2. Open Android Studio, finish the setup wizard (standard install), then **More Actions > Virtual Device Manager >
   Create device** (for example Pixel 8, the latest system image with Google APIs) and press Play.
3. Install the app: drag `LockAndLand-android.apk` onto the emulator window, or:
   `& "$env:LOCALAPPDATA\Android\Sdk\platform-tools\adb.exe" install -r "$HOME\Downloads\LockAndLand-mobile\LockAndLand-android.apk"`
4. The emulator has no real camera, so pair by text: on the computer press **Copy the pairing code**, paste it in the
   app's **Pairing code** box (the emulator shares the computer's clipboard) and press **Pair**. The app tries
   `10.0.2.2`, which is how the emulator sees the computer, automatically.

## iPhone, free, no Mac (Sideloadly on Windows)

Apple only lets a free Apple ID install your own apps for **7 days** at a time, at most **3 apps** at once and
**10 new app IDs per 7 days**. After 7 days the app stops opening until you install it again (your data is on the
computer, so nothing is lost). Sideloadly says it supports "iOS 7 up to iOS 27+", but iOS 27 is not confirmed by
users yet: if it fails, tell us the exact error.

1. On the computer, install **iTunes and iCloud from apple.com** (the web installers, not the Microsoft Store
   versions: Sideloadly needs those), then **Sideloadly** from https://sideloadly.io.
2. Connect the iPhone with the USB cable, unlock it and tap **Trust**.
3. In Sideloadly: pick the iPhone, type your Apple ID, drag in `LockAndLand-ios-unsigned.ipa`, press **Start** and
   enter your Apple ID password (and the 2-factor code) when asked. Use an Apple ID you are happy to use for this;
   Sideloadly sends the sign-in to Apple only.
4. On the iPhone: **Settings > Privacy & Security > Developer Mode** on, restart, then confirm **Turn On** and enter
   your passcode. (The switch appears once the phone has been connected to a computer for development, which step 3
   does.)
5. **Settings > General > VPN & Device Management**, tap your Apple ID under Developer App and **Trust** it.
6. Open Lock & Land, allow **Local Network** when iOS asks (without it the phone can't see your computer), press
   **Scan the code** and point the camera at the QR code on the computer.

Every week: connect the phone again and repeat step 3 (or turn on Sideloadly's automatic refresh, which needs the
computer on and the phone on the same Wi-Fi or plugged in).

## Away from home

The phone link only works where the phone can reach the computer: the same Wi-Fi, or a VPN to the computer such as
Tailscale (free for personal use; install it on both, then the pairing code includes the computer's Tailscale
address). A connection through the internet without a VPN is not offered: it is planned together with the
assistant API.

## Build it yourself

Flutter 3.50.2 (`tool/install_flutter.sh` installs exactly that version, checked against its SHA-256).

```bash
cd mobile
flutter pub get --enforce-lockfile
flutter analyze && flutter test
flutter build apk --release                      # Android
flutter build ios --release --no-codesign        # iOS, on a Mac
```

Code: `lib/pairing.dart` (the pairing code), `lib/api.dart` (the link, the pinned TLS check, and a demo with
invented jobs), `lib/main.dart` (screens), `lib/strings.dart` (English and Spanish).
