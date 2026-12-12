"""Allowlisted Termux:API wrappers; never invokes a shell."""

from __future__ import annotations

import json
import shutil
import subprocess
from typing import Any


class AndroidToolError(RuntimeError):
    pass


class AndroidTools:
    def __init__(self, enabled: bool = True, timeout: float = 8):
        self.enabled = enabled
        self.timeout = min(max(timeout, 1), 60)

    def available(self, command: str) -> bool:
        return self.enabled and bool(shutil.which(command))

    def _run(self, command: str, args: list[str] | None = None) -> str:
        if not self.available(command):
            raise AndroidToolError(f"{command} is unavailable or disabled.")
        try:
            result = subprocess.run(
                [command, *(args or [])],
                capture_output=True,
                text=True,
                timeout=self.timeout,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise AndroidToolError(f"{command} failed or timed out.") from exc
        if result.returncode:
            raise AndroidToolError(f"{command} returned an error.")
        return result.stdout[:16_384].strip()

    def battery_status(self) -> dict[str, Any]:
        output = self._run("termux-battery-status")
        try:
            data = json.loads(output)
        except json.JSONDecodeError as exc:
            raise AndroidToolError("Battery command returned invalid JSON.") from exc
        if not isinstance(data, dict):
            raise AndroidToolError("Battery command returned invalid data.")
        return data

    def speak(self, text: str) -> None:
        if not isinstance(text, str) or not text.strip() or len(text) > 1000:
            raise AndroidToolError("Speech text must be between 1 and 1000 characters.")
        self._run("termux-tts-speak", [text])

    def listen(self) -> str:
        return self._run("termux-speech-to-text")

    def notification(self, title: str, content: str, confirm: bool = False) -> None:
        if confirm is not True:
            raise AndroidToolError("Explicit confirmation is required before sending a notification.")
        if (
            not isinstance(title, str)
            or not isinstance(content, str)
            or not title.strip()
            or len(title) > 80
            or not content.strip()
            or len(content) > 500
        ):
            raise AndroidToolError("Notification title or message is invalid.")
        self._run("termux-notification", ["--title", title, "--content", content])

    def clipboard(self) -> str:
        return self._run("termux-clipboard-get")

