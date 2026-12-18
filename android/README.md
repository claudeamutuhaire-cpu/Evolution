# HUNT-AI Android Companion

The Android companion is a lightweight native Kotlin launcher for HUNT-AI. It
targets Android 10 (API 29) and builds for 32-bit ARM (`armeabi-v7a`). The
existing Python/Termux application remains unchanged and is still the assistant
core.

## Requirements and build

- JDK 17
- Android SDK platform 35 and Build Tools 35.0.0
- Gradle wrapper (included)

Build a debug APK from this directory:

```sh
./gradlew assembleDebug
```

The APK is written to
`app/build/outputs/apk/debug/app-debug.apk`. The GitHub Actions workflow
`.github/workflows/android.yml` installs the Android SDK in CI and builds the
same debug variant. No Android SDK is installed on, or required by, the phone.

## Install and test on the phone

Transfer `app-debug.apk` to the phone and install it, accepting Android's
one-time prompt to allow installation from that file source. Alternatively,
with USB debugging enabled and `adb` on your computer:

```sh
adb install -r app/build/outputs/apk/debug/app-debug.apk
```

Open **HUNT-AI** from the launcher and check that the Termux Core status says
**Unavailable**. Tap **Speak** to try Android speech recognition; recognized
text is placed in the message field for review. From another app, select text,
choose **Share**, and select HUNT-AI; shared text should appear in that field.
Tap **Send to HUNT-AI** to confirm the not-yet-configured bridge reports that
the message was not sent.

## Bridge boundary and current status

`HuntBridge` in `app/src/main/java/ai/hunt/companion/HuntBridge.kt` is the
message-only integration boundary. The included `UnavailableHuntBridge` is
deliberate: no verified Android-to-Termux transport contract was provided.
Until that contract is designed and tested, sending is not implemented. The
interface distinguishes connected, disconnected, and unavailable states for a
future transport.

The app has no network permission, does not contact the Python HTTP API, and
does not launch Termux commands or execute arbitrary shell input. It does not
read Python local memory or send it to cloud providers. Speech recognition
availability and any recognition-service privacy behavior depend on Android
and the speech service configured on the phone; the app only requests
recognition after the user taps **Speak**.
