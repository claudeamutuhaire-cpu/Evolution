"""Assistant orchestration with transparent offline and model fallbacks."""

from __future__ import annotations

import logging

from brain.cloud import CloudProvider, ProviderError
from brain.local_model import LocalModelClient, LocalModelError
from brain.offline import OfflineBrain
from core.router import recognize_intent

logger = logging.getLogger(__name__)


class Assistant:
    def __init__(
        self,
        offline: OfflineBrain,
        local_model: LocalModelClient,
        providers: list[CloudProvider],
    ):
        self.offline = offline
        self.local_model = local_model
        self.providers = providers

    def _attach_local_memory(self, result: dict[str, str], message: str) -> dict[str, str]:
        memories = self.offline.memory.recall(message)
        if memories:
            result = dict(result)
            result["reply"] += "\n\nFrom your local memory:\n" + "\n".join(
                f"- {item['text']}" for item in memories
            )
        return result

    def respond(self, message: str, use_online: bool = False) -> dict[str, str]:
        intent = recognize_intent(message)
        if intent.name != "conversation":
            text, intent_name = self.offline.reply(message)
            return {"reply": text, "mode": "rules", "intent": intent_name}
        fallback_reason = ""
        if self.local_model.available():
            try:
                result = {"reply": self.local_model.complete(message), "mode": "local_model", "intent": intent.name}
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
                    result = {"reply": provider.complete(message), "mode": "provider", "intent": intent.name}
                    return self._attach_local_memory(result, message)
                except ProviderError as exc:
                    logger.info("A configured provider failed (%s).", type(exc).__name__)
            if available_providers:
                fallback_reason = "Configured online providers did not respond; using the offline rules brain."
        text, intent_name = self.offline.reply(message)
        if fallback_reason:
            text = f"{fallback_reason}\n\n{text}"
        return {"reply": text, "mode": "rules", "intent": intent_name}

