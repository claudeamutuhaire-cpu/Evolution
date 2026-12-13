"""Free-only, timeout-bounded clients for configured language-model providers."""

from __future__ import annotations

import json
import logging
import re
import uuid
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlsplit

from core.config import provider_key
from core.context import provider_messages

logger = logging.getLogger(__name__)

_PROVIDER_ORDER = {"gemini": 0, "groq": 1, "openrouter": 2}
_PROVIDER_HOSTS = {
    "gemini": "generativelanguage.googleapis.com",
    "groq": "api.groq.com",
    "openrouter": "openrouter.ai",
}
_PROVIDER_PATHS = {
    "gemini": "/v1beta",
    "groq": "/openai/v1",
    "openrouter": "/api/v1",
}
_MODEL_PATTERNS = {
    "gemini": re.compile(r"gemini-[A-Za-z0-9._-]{1,80}\Z"),
    "groq": re.compile(r"[A-Za-z0-9._-]{1,100}\Z"),
    "openrouter": re.compile(r"[A-Za-z0-9._-]+/[A-Za-z0-9._:-]{1,150}\Z"),
}
# Only models with a currently documented zero-cost route are eligible. Provider
# review timestamps still expire so pricing changes fail closed.
_FREE_MODELS = {
    "gemini": {"gemini-4-hydrogen"},
    "groq": set(),
    "openrouter": {"meta/muse-ember-1.1:free"},
}
_MAX_REVIEW_AGE = timedelta(days=30)


class ProviderError(RuntimeError):
    def __init__(self, message: str, retryable: bool = True):
        super().__init__(message)
        self.retryable = retryable


class CloudProvider:
    def __init__(self, config: dict[str, Any]):
        self.config = config
        self._credentials_rejected = False

    @property
    def name(self) -> str:
        return str(self.config.get("name", "provider"))

    @property
    def kind(self) -> str:
        return str(self.config.get("kind", ""))

    def free_eligibility(self) -> tuple[bool, str]:
        kind = self.kind
        if kind not in _PROVIDER_HOSTS:
            return False, "Unsupported provider."
        if self.config.get("enabled") is not True:
            return False, "Provider is disabled."
        if self.config.get("free_only") is not True or self.config.get("free_verified") is not True:
            return False, "Free-only eligibility has not been reviewed."
        model = self.config.get("model")
        if not isinstance(model, str) or not _MODEL_PATTERNS[kind].fullmatch(model):
            return False, "Model identifier is invalid."
        if kind == "openrouter" and not model.endswith(":free"):
            return False, "OpenRouter models must use the explicit :free route."
        if model not in _FREE_MODELS[kind]:
            return False, "Model is not on the verified zero-cost allowlist."
        try:
            reviewed = datetime.fromisoformat(str(self.config.get("free_verified_at", "")))
            if reviewed.tzinfo is None:
                return False, "Free-only review timestamp must include a timezone."
            age = datetime.now(timezone.utc) - reviewed.astimezone(timezone.utc)
            if age < timedelta(0) or age > _MAX_REVIEW_AGE:
                return False, "Free-only review has expired; recheck current pricing."
        except ValueError:
            return False, "Free-only review timestamp is missing or invalid."
        base_url = self.config.get("base_url")
        if not isinstance(base_url, str):
            return False, "Provider endpoint is invalid."
        parsed = urlsplit(base_url)
        if (
            parsed.scheme != "https"
            or parsed.hostname != _PROVIDER_HOSTS[kind]
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
        ):
            return False, "Provider endpoint is not the verified HTTPS endpoint."
        if parsed.path.rstrip("/") != _PROVIDER_PATHS[kind]:
            return False, "Provider endpoint path is not supported."
        return True, "Free-only review is current."

    def configured(self) -> bool:
        eligible, _reason = self.free_eligibility()
        return eligible and not self._credentials_rejected and bool(provider_key(self.config))

    def status(self) -> dict[str, str | bool]:
        eligible, reason = self.free_eligibility()
        key_available = bool(provider_key(self.config))
        return {
            "name": self.name,
            "kind": self.kind,
            "model": str(self.config.get("model", "")),
            "enabled": self.config.get("enabled") is True,
            "free_eligible": eligible,
            "free_review": reason,
            "key_configured": key_available,
            "credentials_rejected": self._credentials_rejected,
        }

    def complete(
        self,
        user_message: str,
        preferences: dict[str, str] | None = None,
    ) -> str:
        if not self.configured():
            raise ProviderError("Provider is disabled, unreviewed, or not configured.", retryable=False)
        key = provider_key(self.config)
        assert key is not None
        if self.kind == "gemini":
            url = f"{str(self.config['base_url']).rstrip('/')}/models/{self.config['model']}:generateContent"
            headers = {"Content-Type": "application/json", "x-goog-api-key": key}
            payload = {
                "systemInstruction": {"parts": [{"text": provider_messages(user_message, preferences)[0]["content"]}]},
                "contents": [{"role": "user", "parts": [{"text": user_message}]}],
                "generationConfig": {"temperature": 0.4, "maxOutputTokens": 512},
            }
        else:
            url = f"{str(self.config['base_url']).rstrip('/')}/chat/completions"
            headers = {"Content-Type": "application/json", "Authorization": f"Bearer {key}"}
            payload = {
                "model": self.config["model"],
                "messages": provider_messages(user_message, preferences),
                "temperature": 0.4,
                "max_tokens": 512,
            }
        result = self._post_json(url, headers, payload)
        try:
            if self.kind == "gemini":
                text = "\n".join(
                    part["text"]
                    for part in result["candidates"][0]["content"]["parts"]
                    if isinstance(part, dict) and isinstance(part.get("text"), str)
                )
            else:
                text = result["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderError(f"{self.name} returned an invalid response.", retryable=False) from exc
        if not isinstance(text, str) or not text.strip():
            raise ProviderError(f"{self.name} returned an empty response.", retryable=False)
        return text.strip()

    def complete_with_tools(
        self,
        user_message: str,
        tools: list[dict[str, Any]],
    ) -> dict[str, Any]:
        if self.kind not in {"gemini", "openrouter"}:
            return {"text": self.complete(user_message), "tool_call": None}
        if not self.configured():
            raise ProviderError("Provider is disabled, unreviewed, or not configured.", retryable=False)
        key = provider_key(self.config)
        assert key is not None
        if self.kind == "gemini":
            url = f"{str(self.config['base_url']).rstrip('/')}/models/{self.config['model']}:generateContent"
            headers = {"Content-Type": "application/json", "x-goog-api-key": key}
            payload = {
                "systemInstruction": {"parts": [{"text": provider_messages(user_message)[0]["content"]}]},
                "contents": [{"role": "user", "parts": [{"text": user_message}]}],
                "tools": [{
                    "functionDeclarations": [
                        {
                            "name": item["name"],
                            "description": item["description"],
                            "parameters": item["parameters"],
                        }
                        for item in tools
                    ]
                }],
                "generationConfig": {"temperature": 0.4, "maxOutputTokens": 512},
            }
        else:
            url = f"{str(self.config['base_url']).rstrip('/')}/chat/completions"
            headers = {"Content-Type": "application/json", "Authorization": f"Bearer {key}"}
            payload = {
                "model": self.config["model"],
                "messages": provider_messages(user_message),
                "tools": [
                    {"type": "function", "function": item}
                    for item in tools
                ],
                "tool_choice": "auto",
                "temperature": 0.4,
                "max_tokens": 512,
            }
        result = self._post_json(url, headers, payload)
        return self._parse_tool_response(result)

    def complete_after_tool(
        self,
        user_message: str,
        tool_name: str,
        arguments: dict[str, Any],
        tool_call_id: str,
        tool_result: dict[str, Any],
    ) -> str:
        if not self.configured():
            raise ProviderError("Provider is disabled, unreviewed, or not configured.", retryable=False)
        key = provider_key(self.config)
        assert key is not None
        if self.kind == "gemini":
            url = f"{str(self.config['base_url']).rstrip('/')}/models/{self.config['model']}:generateContent"
            headers = {"Content-Type": "application/json", "x-goog-api-key": key}
            payload = {
                "systemInstruction": {"parts": [{"text": provider_messages(user_message)[0]["content"]}]},
                "contents": [
                    {"role": "user", "parts": [{"text": user_message}]},
                    {"role": "model", "parts": [{
                        "functionCall": {"name": tool_name, "args": arguments}
                    }]},
                    {"role": "user", "parts": [{
                        "functionResponse": {
                            "name": tool_name,
                            "response": {"result": tool_result},
                        }
                    }]},
                ],
                "generationConfig": {"temperature": 0.4, "maxOutputTokens": 512},
            }
        elif self.kind == "openrouter":
            url = f"{str(self.config['base_url']).rstrip('/')}/chat/completions"
            headers = {"Content-Type": "application/json", "Authorization": f"Bearer {key}"}
            payload = {
                "model": self.config["model"],
                "messages": [
                    *provider_messages(user_message),
                    {
                        "role": "assistant",
                        "tool_calls": [{
                            "id": tool_call_id,
                            "type": "function",
                            "function": {
                                "name": tool_name,
                                "arguments": json.dumps(arguments, separators=(",", ":")),
                            },
                        }],
                    },
                    {
                        "role": "tool",
                        "tool_call_id": tool_call_id,
                        "content": json.dumps(tool_result, ensure_ascii=False),
                    },
                ],
                "temperature": 0.4,
                "max_tokens": 512,
            }
        else:
            raise ProviderError("Provider does not support structured tool calling.", retryable=False)
        result = self._post_json(url, headers, payload)
        try:
            if self.kind == "gemini":
                parts = result["candidates"][0]["content"]["parts"]
                if any(isinstance(part, dict) and "functionCall" in part for part in parts):
                    raise ProviderError("Provider requested an additional tool call beyond the limit.", retryable=False)
                text = "\n".join(
                    part["text"]
                    for part in parts
                    if isinstance(part, dict) and isinstance(part.get("text"), str)
                )
            else:
                message = result["choices"][0]["message"]
                if message.get("tool_calls"):
                    raise ProviderError("Provider requested an additional tool call beyond the limit.", retryable=False)
                text = message.get("content")
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderError(f"{self.name} returned an invalid response.", retryable=False) from exc
        if not isinstance(text, str) or not text.strip():
            raise ProviderError(f"{self.name} returned an empty response.", retryable=False)
        return text.strip()

    def _parse_tool_response(self, result: dict[str, Any]) -> dict[str, Any]:
        try:
            if self.kind == "gemini":
                parts = result["candidates"][0]["content"]["parts"]
                calls = [
                    part["functionCall"]
                    for part in parts
                    if isinstance(part, dict) and isinstance(part.get("functionCall"), dict)
                ]
                if len(calls) > 1:
                    raise ProviderError("Multiple tool calls are not allowed in one message.", retryable=False)
                if not calls:
                    text = "\n".join(
                        part["text"]
                        for part in parts
                        if isinstance(part, dict) and isinstance(part.get("text"), str)
                    )
                    if not text.strip():
                        raise ProviderError(f"{self.name} returned an empty response.", retryable=False)
                    return {"text": text.strip(), "tool_call": None}
                call = calls[0]
                name = call.get("name")
                arguments = call.get("args")
                call_id = uuid.uuid4().hex
            else:
                message = result["choices"][0]["message"]
                calls = message.get("tool_calls") or []
                if len(calls) > 1:
                    raise ProviderError("Multiple tool calls are not allowed in one message.", retryable=False)
                if not calls:
                    text = message.get("content")
                    if not isinstance(text, str) or not text.strip():
                        raise ProviderError(f"{self.name} returned an empty response.", retryable=False)
                    return {"text": text.strip(), "tool_call": None}
                call = calls[0]
                function = call["function"]
                name = function.get("name")
                arguments = json.loads(function.get("arguments", ""))
                call_id = call.get("id")
        except ProviderError:
            raise
        except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
            raise ProviderError(f"{self.name} returned an invalid tool call.", retryable=False) from exc
        if (
            not isinstance(name, str)
            or not isinstance(arguments, dict)
            or not isinstance(call_id, str)
            or not call_id
        ):
            raise ProviderError(f"{self.name} returned an invalid tool call.", retryable=False)
        text = ""
        if self.kind == "gemini":
            text = "\n".join(
                part["text"]
                for part in parts
                if isinstance(part, dict) and isinstance(part.get("text"), str)
            ).strip()
        else:
            text = message.get("content") or ""
        return {
            "text": text,
            "tool_call": {
                "id": call_id,
                "name": name,
                "arguments": arguments,
            },
        }

    def _post_json(self, url: str, headers: dict[str, str], payload: dict[str, Any]) -> dict[str, Any]:
        request = urllib.request.Request(
            url, data=json.dumps(payload).encode(), headers=headers, method="POST"
        )
        try:
            timeout = min(max(float(self.config.get("timeout_seconds", 15)), 1), 30)
        except (TypeError, ValueError) as exc:
            raise ProviderError("Provider timeout is invalid.", retryable=False) from exc
        try:
            with urllib.request.build_opener(_NoRedirect).open(request, timeout=timeout) as response:
                result = json.loads(response.read(256 * 1024))
        except urllib.error.HTTPError as exc:
            # Do not log the request URL or headers: Gemini credentials are sent in a header.
            if exc.code in (401, 403):
                self._credentials_rejected = True
                raise ProviderError(f"{self.name} rejected its credentials.", retryable=False) from exc
            if exc.code == 429 or 500 <= exc.code <= 599:
                raise ProviderError(f"{self.name} is temporarily unavailable (HTTP {exc.code}).") from exc
            raise ProviderError(f"{self.name} rejected the request (HTTP {exc.code}).", retryable=False) from exc
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError, ValueError) as exc:
            logger.warning("A configured provider request failed (%s).", type(exc).__name__)
            raise ProviderError(f"{self.name} request failed.") from exc
        if not isinstance(result, dict):
            raise ProviderError(f"{self.name} returned an invalid response.", retryable=False)
        return result


def configured_providers(configs: list[dict[str, Any]]) -> list[CloudProvider]:
    providers = [CloudProvider(config) for config in configs if isinstance(config, dict)]
    return sorted(providers, key=lambda provider: _PROVIDER_ORDER.get(provider.kind, 99))


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None
