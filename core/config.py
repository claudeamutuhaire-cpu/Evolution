"""Configuration loading and validation."""

from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


def project_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def load_settings(path: Path | str | None = None) -> dict[str, Any]:
    """Load defaults and optional private local overrides without exposing secrets."""
    config_path = Path(path) if path else project_root() / "config" / "settings.json"
    settings: dict[str, Any] = {}
    try:
        with config_path.open(encoding="utf-8") as file:
            loaded = json.load(file)
        if isinstance(loaded, dict):
            settings = loaded
        else:
            logger.warning("Settings file must contain a JSON object; using safe defaults.")
    except FileNotFoundError:
        logger.info("Settings file is absent; using safe defaults.")
    except (OSError, json.JSONDecodeError):
        logger.warning("Settings file could not be read; using safe defaults.")

    local_path = config_path.parent / "local.json"
    try:
        with local_path.open(encoding="utf-8") as file:
            local = json.load(file)
        if isinstance(local, dict):
            settings = _merge(settings, local)
        else:
            logger.warning("Private local settings must contain a JSON object.")
    except FileNotFoundError:
        pass
    except (OSError, json.JSONDecodeError):
        logger.warning("Private local settings could not be read.")

    settings.setdefault("app", {})
    settings.setdefault("providers", [])
    settings.setdefault("local_model", {"enabled": False})
    settings.setdefault("research", {})
    settings.setdefault("integrations", {})
    return settings


def provider_key(provider: dict[str, Any]) -> str | None:
    key_name = provider.get("api_key_env")
    if not isinstance(key_name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key_name):
        return None
    value = os.environ.get(key_name)
    return value.strip() if value and value.strip() else None

