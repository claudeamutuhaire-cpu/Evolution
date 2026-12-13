"""Optional adapter for a user-managed local OpenAI-compatible inference server."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import urlsplit

from core.context import provider_messages


class LocalModelError(RuntimeError):
    pass


class LocalModelClient:
    def __init__(self, config: dict[str, Any]):
        self.config = config

    def available(self) -> bool:
        return self.config.get("enabled") is True and isinstance(self.config.get("base_url"), str)

    def complete(self, user_message: str, preferences: dict[str, str] | None = None) -> str:
        if not self.available():
            raise LocalModelError("Local model is disabled.")
        base_url = str(self.config["base_url"]).rstrip("/")
        parsed = urlsplit(base_url)
        if (
            parsed.scheme not in ("http", "https")
            or parsed.hostname not in ("127.0.0.1", "localhost", "::1")
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
        ):
            raise LocalModelError("Local model URL must use a loopback host without embedded credentials.")
        payload = {
            "model": str(self.config.get("model", "local")),
            "messages": provider_messages(user_message, preferences),
            "temperature": 0.4,
            "max_tokens": 512,
        }
        request = urllib.request.Request(
            f"{base_url}/chat/completions",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            timeout = min(max(float(self.config.get("timeout_seconds", 30)), 1), 60)
        except (TypeError, ValueError) as exc:
            raise LocalModelError("Local model timeout is invalid.") from exc
        try:
            with urllib.request.build_opener(_NoRedirect).open(request, timeout=timeout) as response:
                result = json.loads(response.read(256 * 1024))
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError, ValueError) as exc:
            raise LocalModelError("Local model request failed.") from exc
        try:
            text = result["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise LocalModelError("Local model returned an invalid response.") from exc
        if not isinstance(text, str) or not text.strip():
            raise LocalModelError("Local model returned an empty response.")
        return text.strip()


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

