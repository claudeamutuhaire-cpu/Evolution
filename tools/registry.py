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
from core.diagnostics import system_diagnostics
from memory.manager import looks_sensitive


class ToolRegistry:
    TASKS = {
        "unit_tests": "Run the project's unittest suite",
        "compatibility": "Run the portable compatibility checks",
        "compile_check": "Compile-check project Python modules",
        "workspace_tests": "Run unittest discovery in the coding workspace",
        "workspace_compile_check": "Compile-check Python files in the coding workspace",
        "git_status": "Show the coding workspace Git status",
    }
    MODEL_TOOLS = {
        "memory_search": {
            "description": "Search a few relevant, user-approved local memories.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string", "maxLength": 500}},
                "required": ["query"],
                "additionalProperties": False,
            },
        },
        "memory_remember": {
            "description": "Save a user-approved fact in local memory.",
            "parameters": {
                "type": "object",
                "properties": {"text": {"type": "string", "maxLength": 1000}},
                "required": ["text"],
                "additionalProperties": False,
            },
        },
        "memory_forget": {
            "description": "Forget matching local memory records.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string", "maxLength": 500}},
                "required": ["query"],
                "additionalProperties": False,
            },
        },
        "workspace_list": {
            "description": "List files in the confined coding workspace.",
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        },
        "workspace_read": {
            "description": "Read a UTF-8 text file inside the confined coding workspace.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string", "maxLength": 1024}},
                "required": ["path"],
                "additionalProperties": False,
            },
        },
        "workspace_write": {
            "description": "Write a UTF-8 text file inside the confined coding workspace.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "maxLength": 1024},
                    "content": {"type": "string", "maxLength": 12000},
                },
                "required": ["path", "content"],
                "additionalProperties": False,
            },
        },
        "device_status": {
            "description": "Read general device and runtime diagnostics.",
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        },
        "speak_reply": {
            "description": "Speak a short reply through the available Termux speech service.",
            "parameters": {
                "type": "object",
                "properties": {"text": {"type": "string", "maxLength": 1000}},
                "required": ["text"],
                "additionalProperties": False,
            },
        },
    }

    def __init__(
        self,
        project: Path,
        workspace: Path,
        integrations: dict[str, Any] | None = None,
        memory=None,
    ):
        integrations = integrations or {}
        self.project = project.resolve()
        self.files = WorkspaceFiles(workspace)
        self.memory = memory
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
            "structured_tools": {
                "memory_search": {"required": ["query"], "confirmation": False},
                "memory_remember": {"required": ["text"], "confirmation": True},
                "memory_forget": {"required": ["query"], "confirmation": True},
                "workspace_list": {"required": [], "confirmation": False},
                "workspace_read": {"required": ["path"], "confirmation": False},
                "workspace_write": {"required": ["path", "content"], "confirmation": True},
                "device_status": {"required": [], "confirmation": False},
                "speak_reply": {"required": ["text"], "confirmation": True},
            },
        }

    def model_tool_definitions(self) -> list[dict[str, Any]]:
        return [
            {"name": name, **definition}
            for name, definition in self.MODEL_TOOLS.items()
        ]

    def call_tool(
        self,
        name: str,
        arguments: dict[str, Any],
        confirm: bool = False,
    ) -> dict[str, Any]:
        self.validate_tool_call(name, arguments)
        if name in {"memory_remember", "memory_forget", "workspace_write", "speak_reply"} and confirm is not True:
            raise ValueError("Explicit user confirmation is required for this tool.")
        if name.startswith("memory_") and self.memory is None:
            raise RuntimeError("Memory tools are unavailable.")
        if name == "memory_search":
            matches = self.memory.recall(arguments["query"], limit=5)
            return {
                "tool": name,
                "result": [
                    {"id": item["id"], "text": item["text"][:500]}
                    for item in matches
                ],
            }
        if name == "memory_remember":
            return {"tool": name, "result": self.memory.remember(arguments["text"])}
        if name == "memory_forget":
            return {"tool": name, "result": {"removed": self.memory.forget(arguments["query"])}}
        if name == "workspace_list":
            return {"tool": name, "result": self.files.list_files()[:100]}
        if name == "workspace_read":
            content = self.files.read(arguments["path"])
            if looks_sensitive(content):
                raise ValueError("This file may contain a secret and will not be shared with a provider.")
            if len(content) > 8000:
                raise ValueError("This file is too large to send in a tool-enabled conversation.")
            return {"tool": name, "result": content}
        if name == "workspace_write":
            self.files.write(arguments["path"], arguments["content"], confirm=True)
            return {"tool": name, "result": {"saved": True, "path": arguments["path"]}}
        if name == "device_status":
            return {"tool": name, "result": system_diagnostics()}
        self.voice.speak(arguments["text"])
        return {"tool": name, "result": {"spoken": True}}

    def validate_tool_call(self, name: str, arguments: dict[str, Any]) -> None:
        if not isinstance(name, str) or name not in self.describe()["structured_tools"]:
            raise ValueError("That structured tool is not available.")
        if not isinstance(arguments, dict):
            raise ValueError("Tool arguments must be a JSON object.")
        if name.startswith("memory_") and self.memory is None:
            raise ValueError("Memory tools are unavailable.")
        schemas = {
            "memory_search": ({"query"}, set()),
            "memory_remember": ({"text"}, set()),
            "memory_forget": ({"query"}, set()),
            "workspace_list": (set(), set()),
            "workspace_read": ({"path"}, set()),
            "workspace_write": ({"path", "content"}, set()),
            "device_status": (set(), set()),
            "speak_reply": ({"text"}, set()),
        }
        required, optional = schemas[name]
        if set(arguments) - required - optional or not required.issubset(arguments):
            raise ValueError("Tool arguments do not match the declared schema.")
        if name == "memory_search":
            query = arguments["query"]
            if not isinstance(query, str) or not query.strip() or len(query) > 500:
                raise ValueError("Memory search query must be between 1 and 500 characters.")
        if name == "memory_remember":
            text = arguments["text"]
            if not isinstance(text, str) or not text.strip() or len(text) > 1000:
                raise ValueError("Memory text must be at most 1000 characters.")
        if name == "memory_forget":
            query = arguments["query"]
            if not isinstance(query, str) or not query.strip() or len(query) > 500:
                raise ValueError("Memory query must be between 1 and 500 characters.")
        if name == "workspace_read":
            path = arguments["path"]
            if not isinstance(path, str) or not path.strip() or len(path) > 1024 or "\x00" in path:
                raise ValueError("Workspace path must be a string.")
        if name == "workspace_write":
            path = arguments["path"]
            if (
                not isinstance(path, str)
                or not path.strip()
                or len(path) > 1024
                or "\x00" in path
                or not isinstance(arguments["content"], str)
                or len(arguments["content"]) > 12000
            ):
                raise ValueError("Workspace path and content must be valid text up to 12000 characters.")
        if name == "speak_reply":
            text = arguments["text"]
            if not isinstance(text, str) or not text.strip() or len(text) > 1000:
                raise ValueError("Speech text must be between 1 and 1000 characters.")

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

