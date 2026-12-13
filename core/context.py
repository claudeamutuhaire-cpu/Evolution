"""Build deliberately minimal model context."""

from core.personality import system_prompt


def provider_messages(
    user_message: str,
    preferences: dict[str, str] | None = None,
) -> list[dict[str, str]]:
    """Return only generic instructions and the current message; never attach memory/files."""
    return [
        {"role": "system", "content": system_prompt(preferences)},
        {"role": "user", "content": user_message},
    ]

