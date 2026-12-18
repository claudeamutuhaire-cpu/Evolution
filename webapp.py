"""Local Flask API and mobile web interface."""

from __future__ import annotations

import logging
import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import threading
import tempfile
import time
from pathlib import Path
from urllib.parse import urlparse

from flask import Flask, jsonify, render_template, request
from werkzeug.exceptions import RequestEntityTooLarge

from brain.cloud import configured_providers
from brain.local_model import LocalModelClient
from brain.offline import OfflineBrain
from core.assistant import Assistant
from core.diagnostics import system_diagnostics, voice_capabilities
from core.personality import NAME, VERSION
from memory.manager import MemoryManager
from tools.android import AndroidToolError
from tools.files import FileToolError
from tools.registry import ToolRegistry
from web.research import Researcher

logger = logging.getLogger(__name__)

MAX_BRIDGE_REQUEST_BYTES = 32 * 1024
MAX_BRIDGE_RESPONSE_BYTES = 48 * 1024
BRIDGE_MESSAGE_LIMIT = 30
BRIDGE_MESSAGE_WINDOW_SECONDS = 60


def _read_bridge_token_hash(home: Path) -> str:
    path = home / "bridge-token.sha256"
    try:
        if path.is_symlink():
            raise OSError("Bridge token file must not be a symlink.")
        token_hash = path.read_text(encoding="ascii").strip()
    except FileNotFoundError:
        return ""
    except (OSError, UnicodeError):
        logger.warning("Bridge authentication state could not be read.")
        return ""
    if len(token_hash) != 64 or any(char not in "0123456789abcdef" for char in token_hash):
        logger.warning("Bridge authentication state is invalid; pair the Android app again.")
        return ""
    return token_hash


def _write_bridge_token_hash(home: Path, token_hash: str) -> None:
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="ascii",
            dir=home,
            prefix=".bridge-token-",
            delete=False,
        ) as file:
            temporary_path = Path(file.name)
            os.chmod(temporary_path, 0o600)
            file.write(token_hash + "\n")
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary_path, home / "bridge-token.sha256")
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def _delete_bridge_token_hash(home: Path) -> None:
    path = home / "bridge-token.sha256"
    if path.is_symlink():
        raise OSError("Bridge token file must not be a symlink.")
    path.unlink(missing_ok=True)


def _read_bridge_json() -> dict | None:
    if request.mimetype != "application/json":
        return None
    if request.content_length is not None and request.content_length > MAX_BRIDGE_REQUEST_BYTES:
        raise RequestEntityTooLarge()
    raw = request.get_data(cache=False)
    if len(raw) > MAX_BRIDGE_REQUEST_BYTES:
        raise RequestEntityTooLarge()

    def unique_keys(pairs):
        body = {}
        for key, value in pairs:
            if key in body:
                raise ValueError("Duplicate JSON key.")
            body[key] = value
        return body

    try:
        body = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_keys)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return None
    return body if isinstance(body, dict) else None


def create_app(
    settings: dict | None = None,
    data_dir: Path | str | None = None,
    workspace: Path | str | None = None,
) -> Flask:
    root = Path(__file__).resolve().parent
    settings = settings if isinstance(settings, dict) else {}
    app_settings = settings.get("app") if isinstance(settings.get("app"), dict) else {}
    integrations = settings.get("integrations") if isinstance(settings.get("integrations"), dict) else {}
    local_model_settings = settings.get("local_model") if isinstance(settings.get("local_model"), dict) else {}
    provider_settings = settings.get("providers") if isinstance(settings.get("providers"), list) else []
    research_settings = settings.get("research") if isinstance(settings.get("research"), dict) else {}
    try:
        max_message_chars = min(max(int(app_settings.get("max_message_chars", 4000)), 1), 20_000)
    except (TypeError, ValueError):
        logger.warning("Invalid max_message_chars; using 4000.")
        max_message_chars = 4000
    try:
        research_timeout = min(max(float(research_settings.get("timeout_seconds", 8)), 1), 20)
    except (TypeError, ValueError):
        logger.warning("Invalid research timeout; using 8 seconds.")
        research_timeout = 8
    try:
        research_limit = min(max(int(research_settings.get("max_sources", 5)), 1), 20)
    except (TypeError, ValueError):
        logger.warning("Invalid research source limit; using 5.")
        research_limit = 5
    home = Path(data_dir or os.environ.get("HUNT_HOME", Path.home() / ".hunt-ai")).expanduser()
    workdir = Path(workspace or os.environ.get("HUNT_WORKSPACE", Path.home() / "hunt-ai-workspace")).expanduser()
    app = Flask(__name__, template_folder="templates", static_folder="static")
    app.config["MAX_CONTENT_LENGTH"] = 64 * 1024
    app.config["JSON_SORT_KEYS"] = False
    memory = MemoryManager(home)
    registry = ToolRegistry(root, workdir, integrations, memory=memory)
    researcher = Researcher(timeout=research_timeout)
    assistant = Assistant(
        OfflineBrain(memory),
        LocalModelClient(local_model_settings),
        configured_providers(provider_settings),
        tool_registry=registry,
    )
    online_enabled = {"value": False}
    session = {"token": "", "expires_at": 0.0}
    session_lock = threading.Lock()
    session_lifetime = 12 * 60 * 60
    pending_tool_calls: dict[str, dict] = {}
    pending_tool_lock = threading.Lock()
    bridge_auth = {
        "token_hash": _read_bridge_token_hash(home),
        "pairing_code": f"{secrets.randbelow(100_000_000):08d}",
        "pairing_attempts": 0,
        "message_window_started": 0.0,
        "message_requests": 0,
        "lock": threading.Lock(),
    }

    app.extensions["hunt_services"] = {
        "memory": memory,
        "registry": registry,
        "assistant": assistant,
        "researcher": researcher,
        "online_enabled": online_enabled,
        "session": session,
        "pending_tool_calls": pending_tool_calls,
        "bridge_auth": bridge_auth,
    }

    @app.before_request
    def local_request_only():
        try:
            peer_is_local = ipaddress.ip_address(request.remote_addr or "").is_loopback
        except ValueError:
            peer_is_local = False
        host_header = request.host or ""
        parsed_host = urlparse(f"//{host_header}")
        if (
            not peer_is_local
            or
            parsed_host.username
            or parsed_host.password
            or parsed_host.hostname not in ("127.0.0.1", "localhost", "::1")
        ):
            return jsonify(error="Local access only."), 403
        origin = request.headers.get("Origin")
        if origin:
            parsed_origin = urlparse(origin)
            if (
                parsed_origin.scheme not in ("http", "https")
                or parsed_origin.scheme != request.scheme
                or parsed_origin.username
                or parsed_origin.password
                or parsed_origin.hostname not in ("127.0.0.1", "localhost", "::1")
                or parsed_origin.netloc.lower() != host_header.lower()
            ):
                return jsonify(error="Cross-origin requests are not allowed."), 403
        if request.path == "/api/bridge/pair":
            return None
        if request.path.startswith("/api/bridge/"):
            authorization = request.headers.get("Authorization", "")
            scheme, _, token = authorization.partition(" ")
            actual_hash = hashlib.sha256(token.encode("utf-8")).hexdigest() if scheme == "Bearer" and token else ""
            with bridge_auth["lock"]:
                expected_hash = bridge_auth["token_hash"]
                if not expected_hash or not hmac.compare_digest(actual_hash, expected_hash):
                    return jsonify(error="Bridge authentication is missing or invalid; pair the app again."), 401
                if request.path == "/api/bridge/message":
                    now = time.monotonic()
                    if now - bridge_auth["message_window_started"] >= BRIDGE_MESSAGE_WINDOW_SECONDS:
                        bridge_auth["message_window_started"] = now
                        bridge_auth["message_requests"] = 0
                    if bridge_auth["message_requests"] >= BRIDGE_MESSAGE_LIMIT:
                        return jsonify(error="Bridge message rate limit reached; wait one minute and retry."), 429
                    bridge_auth["message_requests"] += 1
            if request.content_length is not None and request.content_length > MAX_BRIDGE_REQUEST_BYTES:
                return jsonify(error="Bridge request body is too large."), 413
        elif request.path.startswith("/api/"):
            cookie = request.cookies.get("hunt_session", "")
            if (
                not cookie
                or time.time() >= session["expires_at"]
                or not secrets.compare_digest(cookie, session["token"])
            ):
                return jsonify(error="Local session expired or missing. Reload the assistant page."), 401

    @app.after_request
    def security_headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'self'; script-src 'self'; "
            "connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'self'"
        )
        return response

    @app.errorhandler(413)
    def request_too_large(_error):
        return jsonify(error="Request body is too large."), 413

    @app.get("/")
    def index():
        with session_lock:
            if not session["token"] or time.time() >= session["expires_at"]:
                session["token"] = secrets.token_urlsafe(32)
                session["expires_at"] = time.time() + session_lifetime
            token = session["token"]
        response = app.make_response(render_template("index.html"))
        response.set_cookie(
            "hunt_session",
            token,
            max_age=session_lifetime,
            httponly=True,
            secure=request.is_secure,
            samesite="Strict",
            path="/",
        )
        return response

    @app.get("/api/status")
    def status():
        providers = [provider.status() for provider in assistant.providers]
        return jsonify({
            "name": NAME,
            "version": VERSION,
            "online_enabled": online_enabled["value"],
            "providers": providers,
            "providers_configured": [
                provider["name"]
                for provider in providers
                if (
                    provider["free_eligible"]
                    and provider["key_configured"]
                    and not provider["credentials_rejected"]
                )
            ],
            "local_model_enabled": assistant.local_model.available(),
            "environment": system_diagnostics(),
            "voice": voice_capabilities(integrations),
            "tools": registry.describe(),
        })

    @app.post("/api/bridge/pair")
    def pair_bridge():
        body = _read_bridge_json()
        if (
            not isinstance(body, dict)
            or set(body) != {"code", "token"}
            or not isinstance(body.get("code"), str)
            or not isinstance(body.get("token"), str)
            or len(body["code"]) != 8
            or not body["code"].isascii()
            or not body["code"].isdigit()
            or len(body["token"]) != 43
            or any(char not in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-" for char in body["token"])
        ):
            return jsonify(error="Expected an 8-digit pairing code and a per-install token."), 400
        with bridge_auth["lock"]:
            if bridge_auth["pairing_attempts"] >= 5:
                return jsonify(error="Pairing is temporarily locked; restart HUNT-AI in Termux for a new code."), 429
            if not hmac.compare_digest(body["code"], bridge_auth["pairing_code"]):
                bridge_auth["pairing_attempts"] += 1
                return jsonify(error="Pairing code is invalid."), 401
            token_hash = hashlib.sha256(body["token"].encode("ascii")).hexdigest()
            try:
                _write_bridge_token_hash(home, token_hash)
            except OSError:
                logger.exception("Bridge authentication state could not be saved.")
                return jsonify(error="Pairing could not be saved securely."), 500
            bridge_auth["token_hash"] = token_hash
            bridge_auth["pairing_code"] = ""
        return jsonify(paired=True)

    @app.get("/api/bridge/status")
    def bridge_status():
        return jsonify(connected=True)

    @app.post("/api/bridge/revoke")
    def revoke_bridge():
        try:
            with bridge_auth["lock"]:
                _delete_bridge_token_hash(home)
                bridge_auth["token_hash"] = ""
        except OSError:
            logger.exception("Bridge authentication state could not be revoked.")
            return jsonify(error="Bridge credentials could not be revoked securely."), 500
        return jsonify(revoked=True, restart_required=True)

    @app.post("/api/bridge/message")
    def bridge_message():
        body = _read_bridge_json()
        if not isinstance(body, dict) or set(body) != {"message"}:
            return jsonify(error="Expected an application/json object containing only 'message'."), 400
        message = body.get("message")
        if not isinstance(message, str) or not message.strip():
            return jsonify(error="Message must be a non-empty string."), 400
        if len(message) > min(max_message_chars, 4000):
            return jsonify(error="Message exceeds the bridge length limit."), 400
        try:
            result = assistant.respond(message.strip(), use_online=False, preferences=None)
        except TimeoutError:
            logger.info("Bridge assistant request timed out.")
            return jsonify(error="The local assistant timed out; retry the message."), 504
        except Exception:
            logger.exception("Bridge message failed.")
            return jsonify(error="The local assistant could not process this message."), 500
        if (
            not isinstance(result, dict)
            or any(not isinstance(result.get(key), str) for key in ("reply", "mode", "intent", "provider"))
        ):
            logger.error("Bridge assistant returned an invalid response shape.")
            return jsonify(error="The local assistant returned an invalid response."), 502
        response_data = {
            "reply": result["reply"],
            "mode": result["mode"],
            "intent": result["intent"],
            "provider": result["provider"],
        }
        response = jsonify(response_data)
        if len(response.get_data()) > MAX_BRIDGE_RESPONSE_BYTES:
            return jsonify(error="The local assistant reply exceeded the bridge size limit."), 502
        return response

    @app.post("/api/settings/online")
    def set_online():
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or type(body.get("enabled")) is not bool:
            return jsonify(error="Expected a boolean 'enabled' value."), 400
        online_enabled["value"] = body["enabled"]
        return jsonify(online_enabled=online_enabled["value"])

    @app.post("/api/chat")
    def chat():
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return jsonify(error="Expected a JSON object."), 400
        message = body.get("message")
        if not isinstance(message, str) or not message.strip():
            return jsonify(error="Message must be a non-empty string."), 400
        if len(message) > max_message_chars:
            return jsonify(error="Message exceeds the configured length limit."), 400
        use_online = body.get("use_online", False)
        if type(use_online) is not bool:
            return jsonify(error="'use_online' must be a boolean."), 400
        use_online = use_online and online_enabled["value"]
        try:
            result = assistant.respond(
                message.strip(),
                use_online=use_online,
                preferences=memory.get_preferences(),
            )
        except Exception:
            logger.exception("Chat request failed.")
            return jsonify(error="Chat failed safely. Check local diagnostics."), 500
        tool_request = result.pop("tool_request", None)
        if tool_request:
            confirmation_id = secrets.token_urlsafe(24)
            pending = {
                "provider": next(
                    (provider for provider in assistant.providers if provider.name == result["provider"]),
                    None,
                ),
                "tool_request": tool_request,
                "message": message.strip(),
                "expires_at": time.time() + 180,
            }
            if pending["provider"] is None:
                return jsonify(error="The requested provider is no longer available."), 503
            with pending_tool_lock:
                expired = [
                    pending_id
                    for pending_id, item in pending_tool_calls.items()
                    if time.time() >= item["expires_at"]
                ]
                for pending_id in expired:
                    del pending_tool_calls[pending_id]
                if len(pending_tool_calls) >= 50:
                    return jsonify(error="Too many tool confirmations are pending; retry shortly."), 429
                pending_tool_calls[confirmation_id] = pending
            result["pending_tool"] = {
                "id": confirmation_id,
                "name": tool_request["name"],
                "arguments": tool_request["arguments"],
                "provider": result["provider"],
            }
        return jsonify(result)

    @app.post("/api/tools/confirm")
    def confirm_structured_tool():
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or not isinstance(body.get("id"), str):
            return jsonify(error="Expected a pending tool confirmation ID."), 400
        confirmation_id = body["id"]
        with pending_tool_lock:
            pending = pending_tool_calls.pop(confirmation_id, None)
        if pending is None:
            return jsonify(error="This tool request is missing, expired, or already handled."), 404
        if time.time() >= pending["expires_at"]:
            return jsonify(error="This tool request expired. Ask again if it is still needed."), 410
        tool_request = pending["tool_request"]
        try:
            tool_result = registry.call_tool(
                tool_request["name"],
                tool_request["arguments"],
                confirm=True,
            )
        except (ValueError, RuntimeError, AndroidToolError) as exc:
            logger.warning("Confirmed structured tool failed (%s).", type(exc).__name__)
            return jsonify(error=str(exc)), 400
        provider = pending["provider"]
        if len(str(tool_result).encode("utf-8")) > 12_000:
            return jsonify({
                "reply": "The tool returned a result too large for the provider context; it was not shared.",
                "mode": "tool",
                "provider": provider.name,
            })
        try:
            reply = provider.complete_after_tool(
                pending["message"],
                tool_request["name"],
                tool_request["arguments"],
                tool_request["id"],
                tool_result,
            )
        except ProviderError as exc:
            logger.info("A structured-tool follow-up failed (%s).", type(exc).__name__)
            return jsonify({
                "reply": "The tool returned a result, but the provider could not finish its follow-up.",
                "tool_result": tool_result,
                "mode": "tool",
                "provider": provider.name,
            })
        return jsonify({
            "reply": reply,
            "tool_result": tool_result,
            "mode": "provider",
            "provider": provider.name,
        })

    @app.post("/api/tools/cancel")
    def cancel_structured_tool():
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or not isinstance(body.get("id"), str):
            return jsonify(error="Expected a pending tool confirmation ID."), 400
        with pending_tool_lock:
            cancelled = pending_tool_calls.pop(body["id"], None) is not None
        return jsonify(cancelled=cancelled)

    @app.get("/api/memory")
    def list_memory():
        try:
            return jsonify(facts=memory.list_facts(), summaries=memory.list_summaries())
        except Exception:
            logger.exception("Memory could not be read.")
            return jsonify(error="Memory could not be read; existing files were preserved."), 500

    @app.post("/api/memory")
    def save_memory():
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or not isinstance(body.get("text"), str):
            return jsonify(error="Expected a memory 'text' string."), 400
        try:
            fact = memory.remember(body["text"])
        except ValueError as exc:
            return jsonify(error=str(exc)), 400
        except Exception:
            logger.exception("Memory could not be saved.")
            return jsonify(error="Memory could not be saved."), 500
        return jsonify(fact=fact), 201

    @app.get("/api/preferences")
    def get_preferences():
        try:
            return jsonify(preferences=memory.get_preferences())
        except Exception:
            logger.exception("Assistant preferences could not be read.")
            return jsonify(error="Assistant preferences could not be read."), 500

    @app.put("/api/preferences")
    def save_preferences():
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return jsonify(error="Expected a preferences object."), 400
        try:
            preferences = memory.set_preferences(body)
        except ValueError as exc:
            return jsonify(error=str(exc)), 400
        except Exception:
            logger.exception("Assistant preferences could not be saved.")
            return jsonify(error="Assistant preferences could not be saved."), 500
        return jsonify(preferences=preferences)

    @app.get("/api/tasks")
    def list_tasks():
        try:
            return jsonify(tasks=memory.list_tasks())
        except Exception:
            logger.exception("Saved tasks could not be read.")
            return jsonify(error="Saved tasks could not be read."), 500

    @app.post("/api/tasks")
    def add_task():
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return jsonify(error="Expected a task object."), 400
        try:
            task = memory.add_task(body.get("text"), body.get("due_at"))
        except ValueError as exc:
            return jsonify(error=str(exc)), 400
        except Exception:
            logger.exception("Task could not be saved.")
            return jsonify(error="Task could not be saved."), 500
        return jsonify(task=task), 201

    @app.patch("/api/tasks/<task_id>")
    def update_task(task_id: str):
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or type(body.get("completed")) is not bool:
            return jsonify(error="Expected a boolean 'completed' value."), 400
        try:
            task = memory.set_task_completed(task_id, body["completed"])
        except Exception:
            logger.exception("Task could not be updated.")
            return jsonify(error="Task could not be updated."), 500
        return (jsonify(task=task), 200) if task else (jsonify(error="Task not found."), 404)

    @app.delete("/api/memory/<item_id>")
    def delete_memory(item_id: str):
        body = request.get_json(silent=True) or {}
        if not isinstance(body, dict):
            return jsonify(error="Expected a confirmation object."), 400
        if body.get("confirm") is not True:
            return jsonify(error="Explicit confirmation is required."), 409
        try:
            removed = memory.forget_id(item_id)
        except Exception:
            logger.exception("Memory could not be deleted.")
            return jsonify(error="Memory could not be deleted."), 500
        return (jsonify(deleted=True), 200) if removed else (jsonify(error="Memory not found."), 404)

    @app.patch("/api/memory/<item_id>")
    def update_memory(item_id: str):
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or not isinstance(body.get("text"), str):
            return jsonify(error="Expected replacement memory 'text'."), 400
        if body.get("confirm") is not True:
            return jsonify(error="Explicit confirmation is required to correct a memory."), 409
        try:
            fact = memory.update(item_id, body["text"])
        except ValueError as exc:
            return jsonify(error=str(exc)), 400
        except Exception:
            logger.exception("Memory could not be updated.")
            return jsonify(error="Memory could not be updated."), 500
        return (jsonify(fact=fact), 200) if fact else (jsonify(error="Memory not found."), 404)

    @app.post("/api/memory/summarize")
    def summarize_memory():
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or not isinstance(body.get("conversation"), str):
            return jsonify(error="Expected a conversation string."), 400
        try:
            summary = memory.summarize(body["conversation"])
        except ValueError as exc:
            return jsonify(error=str(exc)), 400
        return jsonify(summary=summary), 201

    @app.get("/api/workspace/files")
    def list_files():
        return jsonify(files=registry.files.list_files(), workspace=str(registry.files.root))

    @app.get("/api/workspace/file")
    def read_file():
        try:
            return jsonify(path=request.args.get("path", ""), content=registry.files.read(request.args.get("path", "")))
        except FileToolError as exc:
            return jsonify(error=str(exc)), 400

    @app.post("/api/workspace/file")
    def write_file():
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return jsonify(error="Expected a JSON object."), 400
        try:
            registry.files.write(body.get("path"), body.get("content"), confirm=body.get("confirm") is True)
        except FileToolError as exc:
            status_code = 409 if "confirmation" in str(exc).lower() else 400
            return jsonify(error=str(exc)), status_code
        return jsonify(saved=True)

    @app.delete("/api/workspace/file")
    def delete_file():
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return jsonify(error="Expected a JSON object."), 400
        try:
            registry.files.delete(body.get("path"), confirm=body.get("confirm") is True)
        except FileToolError as exc:
            status_code = 409 if "confirmation" in str(exc).lower() else 400
            return jsonify(error=str(exc)), status_code
        return jsonify(deleted=True)

    @app.post("/api/tools/run")
    def run_tool():
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or not isinstance(body.get("task"), str):
            return jsonify(error="Expected an allowlisted task name."), 400
        try:
            result = registry.run_task(body["task"], confirm=body.get("confirm") is True)
        except ValueError as exc:
            status_code = 409 if "confirmation" in str(exc).lower() else 400
            return jsonify(error=str(exc)), status_code
        except RuntimeError as exc:
            return jsonify(error=str(exc)), 500
        return jsonify(result)

    @app.post("/api/tools/call")
    def call_structured_tool():
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return jsonify(error="Expected a structured tool call object."), 400
        try:
            result = registry.call_tool(
                body.get("name"),
                body.get("arguments"),
                confirm=body.get("confirm") is True,
            )
        except ValueError as exc:
            status_code = 409 if "confirmation" in str(exc).lower() else 400
            return jsonify(error=str(exc)), status_code
        except (RuntimeError, AndroidToolError) as exc:
            logger.warning("Structured tool call failed (%s).", type(exc).__name__)
            return jsonify(error=str(exc)), 503
        return jsonify(result)

    @app.get("/api/voice")
    def voice_status():
        return jsonify(capabilities=registry.voice.capabilities())

    @app.post("/api/voice/speak")
    def speak():
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or not isinstance(body.get("text"), str):
            return jsonify(error="Expected speech 'text'."), 400
        try:
            registry.voice.speak(body["text"])
        except AndroidToolError as exc:
            return jsonify(error=str(exc)), 503
        return jsonify(spoken=True)

    @app.post("/api/voice/listen")
    def listen():
        try:
            text = registry.voice.listen()
        except AndroidToolError as exc:
            return jsonify(error=str(exc)), 503
        return jsonify(text=text)

    @app.get("/api/android/battery")
    def battery():
        try:
            return jsonify(status=registry.android.battery_status())
        except AndroidToolError as exc:
            return jsonify(error=str(exc)), 503

    @app.post("/api/android/clipboard")
    def clipboard():
        body = request.get_json(silent=True) or {}
        if not isinstance(body, dict):
            return jsonify(error="Expected a confirmation object."), 400
        if body.get("confirm") is not True:
            return jsonify(error="Explicit confirmation is required before reading clipboard contents."), 409
        try:
            text = registry.android.clipboard()
        except AndroidToolError as exc:
            return jsonify(error=str(exc)), 503
        return jsonify(text=text)

    @app.post("/api/android/notification")
    def notification():
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return jsonify(error="Expected a JSON object."), 400
        if not isinstance(body.get("title"), str) or not isinstance(body.get("content"), str):
            return jsonify(error="Notification title and content must be strings."), 400
        try:
            registry.android.notification(
                body["title"], body["content"], confirm=body.get("confirm") is True
            )
        except AndroidToolError as exc:
            status_code = 409 if "confirmation" in str(exc).lower() else 400
            return jsonify(error=str(exc)), status_code
        return jsonify(sent=True)

    @app.post("/api/research")
    def research():
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or not isinstance(body.get("query"), str) or not body["query"].strip():
            return jsonify(error="Expected a non-empty research query."), 400
        if len(body["query"]) > 500:
            return jsonify(error="Research query exceeds the 500 character limit."), 400
        if not online_enabled["value"] or research_settings.get("enabled", True) is not True:
            return jsonify(error="Enable online access explicitly before requesting web research."), 403
        try:
            result = researcher.research(
                body["query"].strip(),
                max_sources=research_limit,
            )
        except (ValueError, RuntimeError) as exc:
            return jsonify(error=str(exc)), 502
        return jsonify(result)

    return app

