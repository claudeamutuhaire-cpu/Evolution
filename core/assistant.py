"""Assistant orchestration with transparent offline and model fallbacks."""

from __future__ import annotations

import logging
from typing import Any

from brain.cloud import CloudProvider, ProviderError
from brain.local_model import LocalModelClient, LocalModelError
from brain.offline import OfflineBrain
from core.router import recognize_intent
from memory.manager import looks_sensitive

logger = logging.getLogger(__name__)


class Assistant:
    def __init__(
        self,
        offline: OfflineBrain,
        local_model: LocalModelClient,
        providers: list[CloudProvider],
        tool_registry=None,
    ):
        self.offline = offline
        self.local_model = local_model
        self.providers = providers
        self.tool_registry = tool_registry

    def _attach_local_memory(
        self,
        result: dict[str, str],
        message: str,
    ) -> dict[str, str]:
        memories = [
            item for item in self.offline.memory.recall(message, limit=3)
            if not looks_sensitive(item.get("text", ""))
        ]
        if memories:
            result = dict(result)
            context = []
            total = 0
            for item in memories:
                text = item["text"][:500]
                if total + len(text) > 1200:
                    break
                context.append(f"- {text}")
                total += len(text)
            if context:
                result["reply"] += "\n\nFrom your local memory:\n" + "\n".join(context)
        return result

    def respond(
        self,
        message: str,
        use_online: bool = False,
        preferences: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        intent = recognize_intent(message)
        if intent.name != "conversation":
            text, intent_name = self.offline.reply(message)
            return {"reply": text, "mode": "rules", "intent": intent_name, "provider": "offline"}
        fallback_reason = ""
        if self.local_model.available():
            try:
                result = {
                    "reply": self.local_model.complete(message, preferences),
                    "mode": "local_model",
                    "intent": intent.name,
                    "provider": "local",
                }
                return self._attach_local_memory(result, message)
            except LocalModelError as exc:
                logger.info("%s", exc)
                fallback_reason = "The configured local model did not respond; using the offline rules brain."
        if use_online:
            available_providers = [provider for provider in self.providers if provider.configured()]
            if not available_providers:
                fallback_reason = "Online mode is enabled, but no provider is configured; using the offline rules brain."
            for provider in available_providers:
                try:
                    if self.tool_registry is not None and type(provider).complete is CloudProvider.complete:
                        completion = provider.complete_with_tools(
                            message,
                            self.tool_registry.model_tool_definitions(),
                        )
                        tool_call = completion["tool_call"]
                        if tool_call:
                            try:
                                self.tool_registry.validate_tool_call(
                                    tool_call["name"],
                                    tool_call["arguments"],
                                )
                            except (KeyError, ValueError) as exc:
                                raise ProviderError(
                                    "Provider returned an invalid structured tool call.",
                                    retryable=False,
                                ) from exc
                            return {
                                "reply": completion.get("text") or "I can do that. Please review the requested tool action.",
                                "mode": "provider",
                                "intent": intent.name,
                                "provider": provider.name,
                                "tool_request": tool_call,
                            }
                        reply = completion["text"]
                    else:
                        reply = provider.complete(message)
                    result = {
                        # External providers receive only the current user message and generic policy.
                        "reply": reply,
                        "mode": "provider",
                        "intent": intent.name,
                        "provider": provider.name,
                    }
                    return self._attach_local_memory(result, message)
                except ProviderError as exc:
                    logger.info("A configured provider failed (%s).", type(exc).__name__)
                    if not exc.retryable:
                        fallback_reason = (
                            "A configured provider rejected its credentials or request; "
                            "using the offline rules brain."
                        )
                        break
            if available_providers:
                fallback_reason = "Configured online providers did not respond; using the offline rules brain."
        text, intent_name = self.offline.reply(message)
        if fallback_reason:
            text = f"{fallback_reason}\n\n{text}"
        return {"reply": text, "mode": "rules", "intent": intent_name, "provider": "offline"}

