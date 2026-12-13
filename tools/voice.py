"""Voice helpers that gracefully report unavailable Termux:API commands."""

import threading

from tools.android import AndroidToolError, AndroidTools


class VoiceTools:
    def __init__(self, android: AndroidTools, enabled: bool = True):
        self.android = android
        self.enabled = enabled
        self._speech_lock = threading.Lock()

    def capabilities(self) -> dict[str, bool]:
        return {
            "tts": self.enabled and self.android.available("termux-tts-speak"),
            "speech_to_text": self.enabled and self.android.available("termux-speech-to-text"),
        }

    def speak(self, text: str) -> None:
        if not self.capabilities()["tts"]:
            raise AndroidToolError("Voice integration is unavailable or disabled.")
        if not self._speech_lock.acquire(blocking=False):
            raise AndroidToolError("Speech is already in progress.")
        try:
            self.android.speak(text)
        finally:
            self._speech_lock.release()

    @property
    def speaking(self) -> bool:
        return self._speech_lock.locked()

    def listen(self) -> str:
        if not self.capabilities()["speech_to_text"]:
            raise AndroidToolError("Voice integration is unavailable or disabled.")
        return self.android.listen()

