"""Build deliberately minimal model context."""

from core.personality import OFFLINE_SYSTEM_PROMPT


def provider_messages(user_message: str) -> list[dict[str, str]]:
    """Return only generic instructions and the current message; never attach memory/files."""
    return [
        {"role": "system", "content": OFFLINE_SYSTEM_PROMPT},
        {"role": "user", "content": user_message},
    ]

