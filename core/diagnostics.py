"""Portable runtime and Android capability observations."""

from __future__ import annotations

import os
import platform
import shutil
from pathlib import Path
from typing import Any

TERMUX_COMMANDS = (
    "termux-battery-status",
    "termux-tts-speak",
    "termux-speech-to-text",
    "termux-notification",
    "termux-clipboard-get",
)


def is_termux() -> bool:
    return bool(os.environ.get("TERMUX_VERSION")) or "/com.termux/" in os.environ.get("PREFIX", "")


def voice_capabilities(integrations: dict[str, Any] | None = None) -> dict[str, bool]:
    enabled = integrations is None or (
        integrations.get("voice", True) is True and integrations.get("termux_api", True) is True
    )
    return {
        "tts": bool(enabled and shutil.which("termux-tts-speak")),
        "speech_to_text": bool(enabled and shutil.which("termux-speech-to-text")),
    }


def system_diagnostics() -> dict[str, Any]:
    mem_total = None
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("MemTotal:"):
                mem_total = line.split()[1] + " kB"
                break
    except OSError:
        pass
    return {
        "environment": "Android Termux" if is_termux() else (
            "GitHub Codespaces/Linux" if os.environ.get("CODESPACES") else "Linux/other"
        ),
        "python": platform.python_version(),
        "platform": platform.system(),
        "architecture": platform.machine(),
        "mem_total": mem_total,
        "termux_commands": {name: bool(shutil.which(name)) for name in TERMUX_COMMANDS},
        "termux_detected": is_termux(),
        "phone_hardware_tested": False,
    }


def diagnostics(settings: dict[str, Any], data_dir: Path) -> str:
    info = system_diagnostics()
    provider_count = sum(
        1 for provider in settings.get("providers", [])
        if isinstance(provider, dict) and provider.get("enabled")
    )
    return (
        f"HUNT-AI v4 JARVIS\nEnvironment: {info['environment']}\nPython: {info['python']}\n"
        f"Platform/architecture: {info['platform']} / {info['architecture']}\n"
        f"MemTotal: {info['mem_total'] or 'unavailable'}\n"
        f"Configured provider entries: {provider_count}\n"
        f"Private data directory: {data_dir}\n"
        f"Termux API commands found: {sum(info['termux_commands'].values())}/{len(TERMUX_COMMANDS)}\n"
        f"Termux runtime detected: {'yes' if info['termux_detected'] else 'no'}\n"
        "Phone hardware tested: no (runtime diagnostics do not validate a specific phone)"
    )

