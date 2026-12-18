# HUNT-AI Android Companion

The lightweight native Kotlin companion targets Android 10 (API 29) and
32-bit ARM (`armeabi-v7a`). The Python/Termux application remains the assistant
core.

## Requirements and build

- JDK 17
- Android SDK platform 35 and Build Tools 35.0.0
- Gradle wrapper (included)

Run the unit tests and build a debug APK from this directory:

```sh
./gradlew testDebugUnitTest assembleDebug
```

The APK is written to `app/build/outputs/apk/debug/app-debug.apk`. The GitHub
Actions workflow runs the same tests and build. No Android SDK is needed on the
phone.

## Pair and use the bridge

1. Install HUNT-AI in Termux and its Python dependencies as described in the
   repository README.
2. Start the core with `python main.py`. It must be listening on the default
   loopback port `8765`; the startup output shows a one-time eight-digit
   Android pairing code. Keep the Termux process running.
3. Install and open the companion APK. Enter that pairing code and tap
   **Pair with Termux**. Pairing is rate-limited; if five invalid codes are
   entered, restart the core to issue a fresh code.
4. Once paired, the app checks the core on launch. Enter or dictate a message
   and tap **Send to HUNT-AI**; the local assistant reply appears in a dialog.
   The bridge request contains only the message and never enables online
   providers. HUNT-AI may include relevant local memory in its local reply.
5. To revoke the current companion credential, tap **Revoke pairing** and
   confirm. Then restart HUNT-AI in Termux to issue a fresh code before pairing
   again. Pairing another installation also replaces the previous credential.

The Android app sends requests only to `127.0.0.1:8765` over loopback. The
Python server binds exactly to `127.0.0.1`, never `localhost`, IPv6, or the LAN.
Android stores its random per-install token encrypted with Android Keystore;
Termux persists only the token hash in the private `HUNT_HOME`. Uninstalling or
clearing app data removes the Android token; restart Termux to issue a fresh
pairing code, then pair again.

## Security boundary and limitations

The bridge API consists only of authenticated connection status, message, and
credential revocation routes, plus one-time pairing. It accepts a message
string, never shell commands, and does not expose memory, file, or tool
operations. It limits JSON bodies and message requests, rejects extra/duplicate
JSON fields, and maps timeouts and malformed responses separately. Network
work runs on a bounded background executor with connect/read timeouts.
Cleartext traffic is allowed only for `127.0.0.1` in the Android network
security config.

The local HTTP exchange is not encrypted. The design relies on Android
loopback isolation, the one-time pairing code, and the token stored in app
private storage protected by Android Keystore. Rooted or compromised devices
and a malicious app able to obtain the pairing code are outside this boundary.
Termux and Android app process lifetimes are independent: Android does not
start Termux or keep the Python core alive in the background. Battery use is
limited to an on-launch status check and user-initiated messages; no polling or
background service is used.

The app requests Android's Internet permission for loopback only at the
application-code level; it does not contact a LAN or remote API. Speech
recognition behavior and any speech-service privacy depend on Android and the
service selected on the phone.

## Physical device verification

CI and JVM tests do not establish that Android and Termux can communicate on a
specific phone. On the Nokia 1.4 (Android 10 / ARMv7), verify all of the
following before considering the bridge operational:

1. Install this APK and a trusted Termux distribution on the phone.
2. Start the Python core and confirm it prints a fresh pairing code and listens
   on `127.0.0.1:8765`.
3. Pair in the companion app and confirm the status changes to **Connected**.
4. Send `hello` and verify the actual Python response appears in the Android
   app; stop the Termux core and confirm the app reports **Disconnected**.
5. Restart Termux, verify the existing pairing reconnects, and verify an
   incorrect pairing code is rejected.
6. Revoke pairing in Android, confirm the old token is rejected, restart the
   core, and pair again with the newly printed code.
7. Confirm the phone has no LAN listener on port 8765 and that airplane mode
   still permits the local message round trip.
8. Measure startup, response latency, memory, and battery behavior on the
   Nokia. CI cannot measure these hardware effects.
