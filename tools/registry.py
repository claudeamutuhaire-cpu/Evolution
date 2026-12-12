"""Central capability registry; deliberately contains no arbitrary command tool."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from tools.android import AndroidTools
from tools.files import WorkspaceFiles
from tools.voice import VoiceTools


class ToolRegistry:
    TASKS = {
        "unit_tests": "Run the project's unittest suite",
        "compatibility": "Run the portable compatibility checks",
        "compile_check": "Compile-check project Python modules",
        "workspace_tests": "Run unittest discovery in the coding workspace",
        "workspace_compile_check": "Compile-check Python files in the coding workspace",
        "git_status": "Show the coding workspace Git status",
    }

    def __init__(
        self,
        project: Path,
        workspace: Path,
        integrations: dict[str, Any] | None = None,
    ):
        integrations = integrations or {}
        self.project = project.resolve()
        self.files = WorkspaceFiles(workspace)
        termux_enabled = integrations.get("termux_api", True) is True
        voice_enabled = integrations.get("voice", True) is True
        self.android = AndroidTools(enabled=termux_enabled)
        self.voice = VoiceTools(AndroidTools(enabled=termux_enabled, timeout=60), enabled=voice_enabled)

    def describe(self) -> dict[str, Any]:
        return {
            "workspace": str(self.files.root),
            "file_read": True,
            "file_write_requires_confirmation": True,
            "file_delete_requires_confirmation": True,
            "allowed_tasks": self.TASKS,
            "arbitrary_shell": False,
            "termux_api": {
                command: self.android.available(command)
                for command in (
                    "termux-battery-status",
                    "termux-tts-speak",
                    "termux-speech-to-text",
                    "termux-notification",
                    "termux-clipboard-get",
                )
            },
        }

    def run_task(self, task: str, confirm: bool = False) -> dict[str, Any]:
        if confirm is not True:
            raise ValueError("Explicit confirmation is required before running a task.")
        if task not in self.TASKS:
            raise ValueError("That task is not in the command allowlist.")
        commands = {
            "unit_tests": [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"],
            "compatibility": [sys.executable, "scripts/compatibility.py"],
            "compile_check": [
                sys.executable, "-m", "compileall", "-q",
                "main.py", "webapp.py", "core", "brain", "memory", "tools", "web",
            ],
            "workspace_tests": [sys.executable, "-m", "unittest", "discover", "-s", ".", "-v"],
            "workspace_compile_check": [sys.executable, "-m", "compileall", "-q", "."],
            "git_status": ["git", "status", "--short"],
        }
        cwd = self.files.root if task in (
            "workspace_tests", "workspace_compile_check", "git_status"
        ) else self.project
        try:
            result = subprocess.run(
                commands[task],
                cwd=cwd,
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
                env={
                    "PATH": os.environ.get("PATH", ""),
                    "PYTHONPATH": str(self.project),
                    "PYTHONDONTWRITEBYTECODE": "1",
                },
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise RuntimeError(f"{self.TASKS[task]} failed or timed out.") from exc
        output = (result.stdout + result.stderr).strip()
        return {"task": task, "returncode": result.returncode, "output": output[-12000:]}

