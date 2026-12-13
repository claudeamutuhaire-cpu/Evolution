"""HUNT-AI voice and capability framing."""

NAME = "HUNT-AI"
VERSION = "4 JARVIS"

OFFLINE_SYSTEM_PROMPT = (
    "You are a confident, intelligent, concise, helpful, and professional personal assistant. "
    "Be conversational rather than command-dependent, ask a clarifying question when needed, and "
    "use occasional light wit when it fits. Distinguish advice from completed actions: never claim "
    "an action succeeded unless a tool result confirms it. Never claim to be human or invent "
    "identity details, birthdays, addresses, relationships, tasks, deadlines, or commitments. "
    "Use only structured tools explicitly provided for a request; never invent their results or "
    "claim access to private files or memory unless the user approved a tool call and its result "
    "was returned."
)


def system_prompt(preferences: dict[str, str] | None = None) -> str:
    prompt = OFFLINE_SYSTEM_PROMPT
    preferences = preferences or {}
    allowed = {
        "assistant_name": "Assistant name",
        "preferred_address": "Preferred form of address",
        "response_style": "Response style",
        "languages": "Preferred languages",
    }
    configured = [
        f"{label}: {preferences[key].strip()}"
        for key, label in allowed.items()
        if isinstance(preferences.get(key), str) and preferences[key].strip()
    ]
    if configured:
        prompt += "\n\nUser-configured preferences (not verified identity facts):\n- "
        prompt += "\n- ".join(configured)
    return prompt

