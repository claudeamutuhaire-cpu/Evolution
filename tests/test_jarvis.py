import json
import os
import socket
import tempfile
import threading
import unittest
import urllib.error
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from urllib.robotparser import RobotFileParser

from brain.cloud import CloudProvider, ProviderError, configured_providers
from brain.local_model import LocalModelClient
from brain.offline import OfflineBrain
from core.assistant import Assistant
from memory.manager import MemoryManager
from tools.android import AndroidToolError
from tools.registry import ToolRegistry
from tools.voice import VoiceTools
from web.research import Researcher
from webapp import create_app


def provider_config(kind="openrouter", **updates):
    base = {
        "name": kind.title(),
        "kind": kind,
        "base_url": {
            "gemini": "https://generativelanguage.googleapis.com/v1beta",
            "groq": "https://api.groq.com/openai/v1",
            "openrouter": "https://openrouter.ai/api/v1",
        }[kind],
        "model": {
            "gemini": "gemini-4-hydrogen",
            "groq": "llama-3.1-8b-instant",
            "openrouter": "meta/muse-ember-1.1:free",
        }[kind],
        "api_key_env": "HUNT_TEST_PROVIDER_KEY",
        "enabled": True,
        "free_only": True,
        "free_verified": True,
        "free_verified_at": datetime.now(timezone.utc).isoformat(),
    }
    return {**base, **updates}


class JarvisProviderTests(unittest.TestCase):
    def test_provider_priority_and_independent_disable(self):
        configs = [
            provider_config("openrouter"),
            provider_config("groq", enabled=False),
            provider_config("gemini"),
        ]
        providers = configured_providers(configs)
        self.assertEqual([provider.kind for provider in providers], ["gemini", "groq", "openrouter"])
        self.assertFalse(providers[1].configured())
        self.assertTrue(providers[2].free_eligibility()[0])

    def test_unknown_paid_route_and_expired_free_review_are_rejected(self):
        paid = CloudProvider(provider_config(model="openai/gpt-6.3-astra"))
        unknown_gemini = CloudProvider(provider_config("gemini", model="gemini-2.5-flash"))
        groq = CloudProvider(provider_config("groq", model="llama-3.1-8b-instant"))
        expired = CloudProvider(provider_config(
            free_verified_at="2020-01-01T00:00:00+00:00"
        ))
        self.assertFalse(paid.configured())
        self.assertIn(":free", paid.free_eligibility()[1])
        self.assertFalse(unknown_gemini.configured())
        self.assertFalse(groq.configured())
        self.assertFalse(expired.configured())
        self.assertIn("expired", expired.free_eligibility()[1])

    def test_disabled_provider_makes_no_request_and_never_uses_billing(self):
        config = provider_config(enabled=False)
        with patch.dict(os.environ, {"HUNT_TEST_PROVIDER_KEY": "test-key"}):
            provider = CloudProvider(config)
            with patch("urllib.request.build_opener") as build_opener:
                with self.assertRaises(ProviderError):
                    provider.complete("hello")
                build_opener.assert_not_called()

        payloads = []

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return None

            def read(self, _limit):
                return json.dumps({
                    "choices": [{"message": {"content": "ready"}}]
                }).encode()

        class FakeOpener:
            def open(self, request, timeout):
                payloads.append((request.full_url, json.loads(request.data)))
                return FakeResponse()

        with patch.dict(os.environ, {"HUNT_TEST_PROVIDER_KEY": "test-key"}):
            with patch("urllib.request.build_opener", return_value=FakeOpener()):
                self.assertEqual(CloudProvider(provider_config()).complete("hello"), "ready")
        self.assertEqual(len(payloads), 1)
        self.assertTrue(payloads[0][0].endswith("/chat/completions"))
        self.assertNotIn("billing", payloads[0][0].lower())
        self.assertNotIn("secret", json.dumps(payloads[0][1]).lower())

    def test_tool_call_uses_exactly_two_provider_requests_and_returns_actual_result(self):
        payloads = []
        replies = [
            {
                "choices": [{
                    "message": {
                        "content": None,
                        "tool_calls": [{
                            "id": "call-1",
                            "type": "function",
                            "function": {
                                "name": "workspace_list",
                                "arguments": "{}",
                            },
                        }],
                    }
                }]
            },
            {"choices": [{"message": {"content": "The workspace contains note.txt."}}]},
        ]

        class FakeResponse:
            def __init__(self, value):
                self.value = value

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return None

            def read(self, _limit):
                return json.dumps(self.value).encode()

        class FakeOpener:
            def open(self, request, timeout):
                payloads.append(json.loads(request.data))
                return FakeResponse(replies.pop(0))

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            registry = ToolRegistry(
                Path.cwd(),
                root / "workspace",
                memory=MemoryManager(root / "memory"),
            )
            with patch.dict(os.environ, {"HUNT_TEST_PROVIDER_KEY": "test-key"}):
                provider = CloudProvider(provider_config())
                with patch("urllib.request.build_opener", return_value=FakeOpener()):
                    proposed = provider.complete_with_tools(
                        "List my workspace files.",
                        registry.model_tool_definitions(),
                    )
                    self.assertEqual(proposed["tool_call"]["name"], "workspace_list")
                    result = registry.call_tool(
                        "workspace_list",
                        proposed["tool_call"]["arguments"],
                        confirm=True,
                    )
                    final = provider.complete_after_tool(
                        "List my workspace files.",
                        proposed["tool_call"]["name"],
                        proposed["tool_call"]["arguments"],
                        proposed["tool_call"]["id"],
                        result,
                    )
        self.assertEqual(final, "The workspace contains note.txt.")
        self.assertEqual(len(payloads), 2)
        self.assertEqual(payloads[0]["tool_choice"], "auto")
        self.assertIn('"result": []', payloads[1]["messages"][-1]["content"])
        self.assertNotIn("test-key", json.dumps(payloads))

    def test_rate_limit_falls_through_but_invalid_credentials_are_non_retryable(self):
        class RateLimited:
            name = "first"

            def configured(self):
                return True

            def complete(self, _message, preferences=None):
                raise ProviderError("HTTP 429")

        class Working:
            name = "second"

            def configured(self):
                return True

            def complete(self, _message, preferences=None):
                return "actual response"

        with tempfile.TemporaryDirectory() as directory:
            assistant = Assistant(
                OfflineBrain(MemoryManager(directory)),
                LocalModelClient({"enabled": False}),
                [RateLimited(), Working()],
            )
            result = assistant.respond("Tell me something", use_online=True)
            self.assertEqual(result["reply"], "actual response")
            self.assertEqual(result["provider"], "second")

        with patch.dict(os.environ, {"HUNT_TEST_PROVIDER_KEY": "test-key"}):
            provider = CloudProvider(provider_config())

            class RejectingOpener:
                calls = 0

                def open(self, _request, timeout):
                    self.calls += 1
                    raise urllib.error.HTTPError("https://openrouter.ai", 401, "bad key", {}, None)

            opener = RejectingOpener()
            with patch("urllib.request.build_opener", return_value=opener):
                with self.assertRaises(ProviderError) as raised:
                    provider.complete("hello")
            self.assertFalse(raised.exception.retryable)
            self.assertEqual(opener.calls, 1)
            self.assertFalse(provider.configured())
            with self.assertRaises(ProviderError):
                provider.complete("hello again")
            self.assertEqual(opener.calls, 1)

    def test_offline_fallback_reports_real_provider(self):
        with tempfile.TemporaryDirectory() as directory:
            assistant = Assistant(
                OfflineBrain(MemoryManager(directory)),
                LocalModelClient({"enabled": False}),
                [],
            )
            result = assistant.respond("Tell me something", use_online=True)
            self.assertEqual(result["mode"], "rules")
            self.assertEqual(result["provider"], "offline")


class JarvisSecurityTests(unittest.TestCase):
    def test_memory_correction_and_deletion_purge_recovery_copy(self):
        with tempfile.TemporaryDirectory() as directory:
            memory = MemoryManager(directory)
            fact = memory.remember("My project is Alpha")
            unrelated = memory.remember("I prefer short answers")
            memory.update(fact["id"], "My project is Beta")
            backup = json.loads(memory.backup_path.read_text(encoding="utf-8"))
            self.assertNotIn("Alpha", json.dumps(backup))
            self.assertIn("I prefer short answers", json.dumps(backup))

            memory.forget_id(fact["id"])
            memory.path.unlink()
            restored = MemoryManager(directory).list_facts()
            self.assertEqual([item["id"] for item in restored], [unrelated["id"]])
            self.assertNotIn("Beta", json.dumps(restored))

    def test_tool_schema_scope_and_confirmation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            memory = MemoryManager(root / "data")
            registry = ToolRegistry(Path.cwd(), root / "workspace", memory=memory)
            with self.assertRaisesRegex(ValueError, "schema"):
                registry.call_tool("memory_search", {"query": "project", "path": "../secret"})
            with self.assertRaisesRegex(ValueError, "confirmation"):
                registry.call_tool("workspace_write", {"path": "note.txt", "content": "safe"})
            result = registry.call_tool(
                "workspace_write",
                {"path": "note.txt", "content": "safe"},
                confirm=True,
            )
            self.assertEqual(result["result"]["saved"], True)
            with self.assertRaisesRegex(ValueError, "Parent-directory"):
                registry.call_tool("workspace_read", {"path": "../outside"})
            with self.assertRaisesRegex(ValueError, "not available"):
                registry.call_tool("run_shell", {"command": "echo unsafe"}, confirm=True)

    def test_session_authentication_protects_memory_workspace_and_device_routes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            app = create_app(
                settings={"providers": [], "integrations": {"termux_api": False}},
                data_dir=root / "data",
                workspace=root / "workspace",
            )
            unauthenticated = app.test_client()
            for path in ("/api/memory", "/api/workspace/files", "/api/android/battery"):
                self.assertEqual(unauthenticated.get(path).status_code, 401)
            client = app.test_client()
            page = client.get("/")
            cookie = page.headers.get("Set-Cookie", "")
            self.assertIn("HttpOnly", cookie)
            self.assertIn("SameSite=Strict", cookie)
            self.assertNotIn("hunt_session", page.get_data(as_text=True))
            self.assertEqual(client.get("/api/memory").status_code, 200)

    def test_confirmed_model_tool_is_one_time_and_result_returns_to_provider(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = {"providers": [provider_config()], "integrations": {"termux_api": False}}
            with patch.dict(os.environ, {"HUNT_TEST_PROVIDER_KEY": "test-key"}):
                app = create_app(
                    settings=settings,
                    data_dir=root / "data",
                    workspace=root / "workspace",
                )
            services = app.extensions["hunt_services"]
            provider = services["assistant"].providers[0]
            with patch.dict(os.environ, {"HUNT_TEST_PROVIDER_KEY": "test-key"}):
                with patch.object(
                    provider,
                    "complete_with_tools",
                    return_value={
                        "text": "I can save that.",
                        "tool_call": {
                            "id": "call-1",
                            "name": "workspace_write",
                            "arguments": {"path": "note.txt", "content": "hello"},
                        },
                    },
                ):
                    with patch.object(
                        provider,
                        "complete_after_tool",
                        return_value="Saved the note.",
                    ) as follow_up:
                        client = app.test_client()
                        client.get("/")
                        client.post("/api/settings/online", json={"enabled": True})
                        response = client.post(
                            "/api/chat",
                            json={"message": "Please put the text hello into note.txt.", "use_online": True},
                        )
                        self.assertEqual(response.status_code, 200)
                        pending = response.json["pending_tool"]
                        self.assertEqual(pending["name"], "workspace_write")
                        self.assertFalse((root / "workspace" / "note.txt").exists())
                        response = client.post(
                            "/api/tools/confirm",
                            json={"id": pending["id"]},
                        )
                        self.assertEqual(response.status_code, 200)
                        self.assertEqual(response.json["reply"], "Saved the note.")
                        self.assertTrue(response.json["tool_result"]["result"]["saved"])
                        self.assertEqual(follow_up.call_args.args[-1], response.json["tool_result"])
                        self.assertEqual((root / "workspace" / "note.txt").read_text(), "hello")
                        self.assertEqual(
                            client.post(
                                "/api/tools/confirm",
                                json={"id": pending["id"]},
                            ).status_code,
                            404,
                        )


class JarvisPrivacyAndReminderTests(unittest.TestCase):
    def test_relevant_memory_stays_local_and_provider_context_has_no_secret(self):
        with tempfile.TemporaryDirectory() as directory:
            memory = MemoryManager(directory)
            memory.remember("My project is HUNT-AI")
            seen = []

            class Provider:
                name = "test"

                def configured(self):
                    return True

                def complete(self, message, preferences=None):
                    seen.append(message)
                    return "I can help."

            assistant = Assistant(
                OfflineBrain(memory),
                LocalModelClient({"enabled": False}),
                [Provider()],
            )
            response = assistant.respond("What is my project?", use_online=True)
            self.assertEqual(seen, ["What is my project?"])
            self.assertIn("HUNT-AI", response["reply"])
            self.assertNotIn("HUNT-AI", json.dumps(seen))
            self.assertNotIn("api_key", json.dumps(seen).lower())

    def test_tasks_are_explicit_and_opt_in_settings_default_off(self):
        with tempfile.TemporaryDirectory() as directory:
            memory = MemoryManager(directory)
            self.assertEqual(memory.list_tasks(), [])
            task = memory.add_task("Call the dentist", "2030-01-01T09:00:00+00:00")
            self.assertEqual(task["text"], "Call the dentist")
            self.assertFalse(task["completed"])
            memory.set_task_completed(task["id"], True)
            self.assertTrue(memory.list_tasks()[0]["completed"])
        html = (Path.cwd() / "templates" / "index.html").read_text(encoding="utf-8")
        script = (Path.cwd() / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn('id="notifications-enabled" type="checkbox"', html)
        self.assertIn('localStorage.getItem(AUTO_SPEAK_KEY) !== "false"', script)
        self.assertIn('localStorage.getItem(NOTIFICATIONS_KEY) === "true"', script)
        self.assertIn("DISMISSED_REMINDERS_KEY", script)
        self.assertIn("NOTIFIED_REMINDERS_KEY", script)

    def test_voice_tools_prevent_concurrent_speech(self):
        started = threading.Event()
        release = threading.Event()

        class SlowAndroid:
            def available(self, _command):
                return True

            def speak(self, _text):
                started.set()
                release.wait(timeout=2)

        voice = VoiceTools(SlowAndroid())
        first = threading.Thread(target=voice.speak, args=("first",))
        first.start()
        self.assertTrue(started.wait(timeout=1))
        self.assertTrue(voice.speaking)
        with self.assertRaisesRegex(AndroidToolError, "already in progress"):
            voice.speak("second")
        release.set()
        first.join(timeout=2)
        self.assertFalse(voice.speaking)


class ResearchNetworkTests(unittest.TestCase):
    @staticmethod
    def _robots_allow_all(url):
        parser = RobotFileParser(url)
        parser.parse(["User-agent: *", "Allow: /"])
        return parser

    def test_dns_rebinding_to_private_ip_is_rejected_before_connection(self):
        public = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        private = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))
        researcher = Researcher()
        with patch("web.research.socket.getaddrinfo", side_effect=[[public], [private]]):
            with patch("web.research._PinnedHTTPSConnection") as connection:
                with self.assertRaisesRegex(ValueError, "not fetched"):
                    researcher._fetch("https://example.org/page")
                connection.assert_not_called()

    def test_validated_address_is_the_address_used_by_connection(self):
        public = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        connected_addresses = []
        researcher = Researcher()
        researcher._robots["https://example.org"] = self._robots_allow_all("https://example.org/robots.txt")

        class Response:
            status = 200

            def getheader(self, _name, default=""):
                return "text/html"

            def read(self, _limit):
                return b"<p>Public page</p>"

        class FakeConnection:
            def __init__(self, _host, _port, address, _timeout):
                self.address = address

            def request(self, *_args, **_kwargs):
                connected_addresses.append(self.address[4])

            def getresponse(self):
                return Response()

            def close(self):
                return None

        with patch("web.research.socket.getaddrinfo", return_value=[public]):
            with patch("web.research._PinnedHTTPSConnection", FakeConnection):
                page = researcher._fetch("https://example.org/page")
        self.assertIn("Public page", page)
        self.assertEqual(connected_addresses, [public[4]])

    def test_redirect_is_rejected_without_following_location(self):
        public = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        researcher = Researcher()

        class Response:
            status = 302

            def getheader(self, *_args):
                return "text/html"

            def read(self, _limit):
                return b""

        class FakeConnection:
            def __init__(self, *_args):
                self.requests = []

            def request(self, method, path, headers):
                self.requests.append((method, path, headers))

            def getresponse(self):
                return Response()

            def close(self):
                return None

        with patch("web.research.socket.getaddrinfo", return_value=[public]):
            endpoint = researcher._validated_endpoint("https://example.org/page")
        with patch("web.research._PinnedHTTPSConnection", FakeConnection):
            with self.assertRaisesRegex(ValueError, "redirects"):
                researcher._request("https://example.org/page", endpoint)


if __name__ == "__main__":
    unittest.main()
