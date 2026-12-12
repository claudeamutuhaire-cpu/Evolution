#!/usr/bin/env python3
"""Portable smoke test; distinguishes host checks from physical Android testing."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from brain.local_model import LocalModelClient
from brain.offline import OfflineBrain
from core.diagnostics import is_termux, system_diagnostics
from memory.manager import MemoryManager
from tools.android import AndroidTools
from tools.files import FileToolError, WorkspaceFiles
from webapp import create_app


def report(name: str, passed: bool, detail: str) -> bool:
    print(f"{'PASS' if passed else 'FAIL'} {name}: {detail}")
    return passed


def main() -> int:
    environment = system_diagnostics()
    print(f"Environment detected: {environment['environment']} ({environment['architecture']})")
    outcomes = []
    with tempfile.TemporaryDirectory(prefix="hunt-ai-check-") as directory:
        temp = Path(directory)
        try:
            app = create_app(
                settings={"providers": [], "local_model": {"enabled": False}, "integrations": {"termux_api": False}},
                data_dir=temp / "data",
                workspace=temp / "workspace",
            )
            client = app.test_client()
            outcomes.append(report("STARTUP", client.get("/").status_code == 200, "local app factory and UI route started"))
        except Exception as exc:
            outcomes.append(report("STARTUP", False, f"{type(exc).__name__}"))
            print("FAIL CHAT: application startup unavailable")
            print("FAIL MEMORY: application startup unavailable")
            print("FAIL OFFLINE_MODE: application startup unavailable")
            print("FAIL VOICE_AVAILABILITY: could not inspect capabilities")
            print("FAIL SECURITY: could not inspect boundaries")
            print("FAIL DEVICE_DIAGNOSTICS: could not inspect runtime")
            return 1

        try:
            response = client.post("/api/chat", json={"message": "hello"})
            passed = response.status_code == 200 and response.json["mode"] == "rules"
            outcomes.append(report("CHAT", passed, "offline greeting returned a valid response"))
        except Exception as exc:
            outcomes.append(report("CHAT", False, type(exc).__name__))

        try:
            memory = MemoryManager(temp / "memory")
            memory.remember("compatibility check fact")
            restarted = MemoryManager(temp / "memory")
            passed = restarted.recall("compatibility")[0]["text"] == "compatibility check fact"
            outcomes.append(report("MEMORY", passed, "approved fact persisted and was recalled"))
        except Exception as exc:
            outcomes.append(report("MEMORY", False, type(exc).__name__))

        try:
            status = client.get("/api/status").json
            offline = not status["online_enabled"] and not status["local_model_enabled"]
            outcomes.append(report("OFFLINE_MODE", offline, "online permission is off and no model is required"))
        except Exception as exc:
            outcomes.append(report("OFFLINE_MODE", False, type(exc).__name__))

        try:
            voice = AndroidTools(enabled=True)
            capabilities = {
                "tts": voice.available("termux-tts-speak"),
                "speech_to_text": voice.available("termux-speech-to-text"),
            }
            outcomes.append(report("VOICE_AVAILABILITY", True, f"availability checked; {capabilities}"))
        except Exception as exc:
            outcomes.append(report("VOICE_AVAILABILITY", False, type(exc).__name__))

        try:
            files = WorkspaceFiles(temp / "workspace-security")
            try:
                files.read("../outside")
                passed = False
            except FileToolError:
                passed = True
            outcomes.append(report("SECURITY", passed, "workspace traversal rejected; model has no shell tool"))
        except Exception as exc:
            outcomes.append(report("SECURITY", False, type(exc).__name__))

        info = system_diagnostics()
        if is_termux():
            detail = (
                f"Termux runtime detected; architecture={info['architecture']}; "
                f"MemTotal={info['mem_total'] or 'unavailable'}; specific Nokia/model not validated"
            )
            passed = info["termux_detected"] and bool(info["architecture"])
        else:
            detail = (
                f"{info['environment']}; architecture={info['architecture']}; "
                f"MemTotal={info['mem_total'] or 'unavailable'}; phone hardware NOT tested"
            )
            passed = bool(info["python"] and info["architecture"])
        outcomes.append(report("DEVICE_DIAGNOSTICS", passed, detail))

    failures = sum(not outcome for outcome in outcomes)
    print(f"Result: {len(outcomes) - failures}/{len(outcomes)} checks passed.")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())

