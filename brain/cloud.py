"""Provider-neutral, timeout-bounded OpenAI-compatible and Anthropic clients."""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import urlsplit

from core.config import provider_key
from core.context import provider_messages

logger = logging.getLogger(__name__)


class ProviderError(RuntimeError):
    pass


class CloudProvider:
    def __init__(self, config: dict[str, Any]):
        self.config = config

    @property
    def name(self) -> str:
        return str(self.config.get("name", "provider"))

    def configured(self) -> bool:
        kind = self.config.get("kind")
        key_required = kind == "anthropic" or self.config.get("requires_api_key", True) is not False
        return self.config.get("enabled") is True and kind in ("openai", "anthropic") and bool(
            self.config.get("base_url")
            and self.config.get("model")
            and (provider_key(self.config) or not key_required)
        )

    def complete(self, user_message: str) -> str:
        if not self.configured():
            raise ProviderError("Provider is disabled or not configured.")
        kind = self.config["kind"]
        base_url = str(self.config["base_url"]).rstrip("/")
        parsed = urlsplit(base_url)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
        ):
            raise ProviderError("Cloud provider URL must use HTTPS.")
        key = provider_key(self.config)
        key_required = kind == "anthropic" or self.config.get("requires_api_key", True) is not False
        if not key and key_required:
            raise ProviderError("Provider key is missing.")
        headers = {"Content-Type": "application/json"}
        if kind == "anthropic":
            url = f"{base_url}/v1/messages"
            headers.update({"x-api-key": key, "anthropic-version": "2023-06-01"})
            payload = {
                "model": self.config["model"],
                "max_tokens": 1024,
                "system": provider_messages(user_message)[0]["content"],
                "messages": [{"role": "user", "content": user_message}],
            }
        else:
            url = f"{base_url}/chat/completions"
            if key:
                headers["Authorization"] = f"Bearer {key}"
            payload = {
                "model": self.config["model"],
                "messages": provider_messages(user_message),
                "temperature": 0.4,
                "max_tokens": 1024,
            }
        request = urllib.request.Request(
            url, data=json.dumps(payload).encode(), headers=headers, method="POST"
        )
        try:
            timeout = min(max(float(self.config.get("timeout_seconds", 20)), 1), 60)
        except (TypeError, ValueError) as exc:
            raise ProviderError("Provider timeout is invalid.") from exc
        try:
            with urllib.request.build_opener(_NoRedirect).open(request, timeout=timeout) as response:
                result = json.loads(response.read(512 * 1024))
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError, ValueError) as exc:
            logger.warning("A configured provider request failed (%s).", type(exc).__name__)
            raise ProviderError(f"{self.name} request failed.") from exc
        try:
            if kind == "anthropic":
                text = "\n".join(
                    part["text"] for part in result["content"]
                    if isinstance(part, dict) and part.get("type") == "text"
                )
            else:
                text = result["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderError(f"{self.name} returned an invalid response.") from exc
        if not isinstance(text, str) or not text.strip():
            raise ProviderError(f"{self.name} returned an empty response.")
        return text.strip()


def configured_providers(configs: list[dict[str, Any]]) -> list[CloudProvider]:
    return [CloudProvider(config) for config in configs if isinstance(config, dict)]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

