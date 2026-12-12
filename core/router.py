"""Small deterministic intent recognizer for offline operation."""

from __future__ import annotations

import re
from dataclasses import dataclass

_MATH_WORDS = (
    (r"\bmultiplied\s+by\b", "*"),
    (r"\bdivided\s+by\b", "/"),
    (r"\btimes\b", "*"),
    (r"\bplus\b", "+"),
    (r"\bminus\b", "-"),
    (r"\bmod(?:ulo)?\b", "%"),
)


@dataclass(frozen=True)
class Intent:
    name: str
    value: str = ""


def recognize_intent(message: str) -> Intent:
    text = message.strip()
    lowered = text.casefold()

    match = re.match(r"^(?:remember|save(?:\s+that)?|store(?:\s+that)?)\s*[:,-]?\s*(.+)$", text, re.I)
    if match:
        return Intent("remember", match.group(1).strip())
    match = re.match(r"^(?:forget|delete memory|remove memory)\s*[:,-]?\s*(.+)$", text, re.I)
    if match:
        return Intent("forget", match.group(1).strip())
    match = re.match(r"^(?:recall|what do you remember about|do you remember)\s+(.+)[?!.]?$", text, re.I)
    if match:
        return Intent("recall", match.group(1).strip())
    match = re.match(r"^(?:calculate|compute|what is|what's|how much is)\s+(.+?)[?!.]?$", text, re.I)
    if match:
        candidate = match.group(1).strip()
        candidate = candidate.casefold()
        for pattern, operator in _MATH_WORDS:
            candidate = re.sub(pattern, operator, candidate)
        if re.fullmatch(r"[\d\s()+*/%.,\-^]+", candidate):
            return Intent("calculate", candidate)
    if re.fullmatch(r"\s*\d+(?:\.\d+)?\s*[+\-*/%^]\s*\d+(?:\.\d+)?\s*", text):
        return Intent("calculate", text.strip())
    if lowered in {"help", "/help", "what can you do?", "what can you do"}:
        return Intent("help")
    if lowered in {"status", "/status", "diagnostics", "device status"}:
        return Intent("status")
    if lowered in {"hi", "hello", "hey"}:
        return Intent("greeting", "en")
    if lowered in {"habari", "hujambo", "mambo", "karibu"}:
        return Intent("greeting", "sw")
    if lowered == "asante":
        return Intent("thanks", "sw")
    if lowered in {"oli otya", "wasuze otya"}:
        return Intent("greeting", "lg")
    if lowered == "webale":
        return Intent("thanks", "lg")
    return Intent("conversation")

