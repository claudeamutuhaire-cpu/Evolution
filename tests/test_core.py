import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from brain.cloud import CloudProvider, ProviderError
from brain.local_model import LocalModelClient
from brain.offline import OfflineBrain, safe_calculate
from core.assistant import Assistant
from core.context import provider_messages
from memory.manager import MemoryManager
from web.research import Researcher
from web.search import DuckDuckGoSearch


class CoreTests(unittest.TestCase):
    def test_safe_arithmetic_and_rejects_code(self):
        self.assertEqual(safe_calculate("12 * (4 + 3)"), 84)
        self.assertEqual(safe_calculate("8 / 2"), 4)
        with self.assertRaises(ValueError):
            safe_calculate("__import__('os').system('echo nope')")
        with self.assertRaises(ZeroDivisionError):
            safe_calculate("1 / 0")

    def test_offline_chat_and_memory_intents(self):
        with tempfile.TemporaryDirectory() as directory:
            memory = MemoryManager(directory)
            brain = OfflineBrain(memory)
            self.assertIn("ready", brain.reply("hello")[0].lower())
            self.assertIn("84", brain.reply("calculate 12 * 7")[0])
            self.assertIn("20", brain.reply("How much is 5 times 4?")[0])
            self.assertIn("saved", brain.reply("remember I prefer Luganda")[0])
            self.assertIn("Luganda", brain.reply("recall Luganda")[0])
            self.assertIn("removed", brain.reply("forget Luganda")[0])
            self.assertEqual(brain.reply("habari")[1], "greeting")
            self.assertIn("Habari", brain.reply("habari")[0])
            memory.remember("My project is called HUNT-AI")
            self.assertIn("HUNT-AI", brain.reply("What is my project?")[0])

    def test_provider_failure_falls_back_offline(self):
        with tempfile.TemporaryDirectory() as directory:
            class BrokenProvider(CloudProvider):
                def configured(self):
                    return True

                def complete(self, message, preferences=None):
                    raise ProviderError("unavailable")

            memory = MemoryManager(directory)
            assistant = Assistant(
                OfflineBrain(memory),
                LocalModelClient({"enabled": False}),
                [BrokenProvider({"name": "offline-test"})],
            )
            result = assistant.respond("Tell me a story", use_online=True)
            self.assertEqual(result["mode"], "rules")
            self.assertIn("providers did not respond", result["reply"])
            self.assertIn("rules-based", result["reply"])

    def test_relevant_memory_is_appended_locally_not_sent_to_provider(self):
        with tempfile.TemporaryDirectory() as directory:
            memory = MemoryManager(directory)
            memory.remember("My project is called HUNT-AI")
            sent_messages = []

            class CapturingProvider(CloudProvider):
                def configured(self):
                    return True

                def complete(self, message, preferences=None):
                    sent_messages.append(message)
                    return "I can help with that."

            assistant = Assistant(
                OfflineBrain(memory),
                LocalModelClient({"enabled": False}),
                [CapturingProvider({"name": "test"})],
            )
            result = assistant.respond("What is my project?", use_online=True)
            self.assertEqual(sent_messages, ["What is my project?"])
            self.assertIn("HUNT-AI", result["reply"])
            self.assertIn("From your local memory", result["reply"])

    def test_local_model_adapter_rejects_non_loopback_urls(self):
        model = LocalModelClient({
            "enabled": True,
            "base_url": "http://127.0.0.1.attacker.invalid/v1",
        })
        with self.assertRaisesRegex(RuntimeError, "loopback"):
            model.complete("Hello")

    def test_cloud_provider_formats_both_protocols_and_limits_context(self):
        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return None

            def read(self, _limit):
                return json.dumps({
                    "choices": [{"message": {"content": "A test response"}}],
                    "candidates": [{"content": {"parts": [{"text": "A test response"}]}}],
                }).encode()

        class FakeOpener:
            request = None

            def open(self, request, timeout):
                self.request = request
                self.timeout = timeout
                return FakeResponse()

        configs = [
            {
                "name": "OpenRouter",
                "kind": "openrouter",
                "base_url": "https://openrouter.ai/api/v1",
                "model": "meta/muse-ember-1.1:free",
                "api_key_env": "HUNT_TEST_KEY",
                "enabled": True,
                "free_only": True,
                "free_verified": True,
                "free_verified_at": datetime.now(timezone.utc).isoformat(),
            },
            {
                "name": "Gemini",
                "kind": "gemini",
                "base_url": "https://generativelanguage.googleapis.com/v1beta",
                "model": "gemini-4-hydrogen",
                "api_key_env": "HUNT_TEST_KEY",
                "enabled": True,
                "free_only": True,
                "free_verified": True,
                "free_verified_at": datetime.now(timezone.utc).isoformat(),
            },
        ]
        for config in configs:
            kind = config["kind"]
            with self.subTest(kind=kind), patch.dict(os.environ, {"HUNT_TEST_KEY": "secret-test-key"}):
                opener = FakeOpener()
                with patch("urllib.request.build_opener", return_value=opener):
                    result = CloudProvider(config).complete("A private query")
                self.assertEqual(result, "A test response")
                request_body = json.loads(opener.request.data)
                self.assertIn("A private query", json.dumps(request_body))
                self.assertNotIn("A private memory", json.dumps(request_body))
                self.assertNotIn("secret-test-key", json.dumps(request_body))
                self.assertEqual(opener.timeout, 15)
                if kind == "gemini":
                    self.assertTrue(opener.request.full_url.endswith(":generateContent"))
                    self.assertEqual(opener.request.get_header("X-goog-api-key"), "secret-test-key")
                else:
                    self.assertTrue(opener.request.full_url.endswith("/chat/completions"))

    def test_provider_context_never_includes_private_memory(self):
        with tempfile.TemporaryDirectory() as directory:
            memory = MemoryManager(directory)
            memory.remember("A private fact")
            messages = provider_messages("Tell me about a topic")
            self.assertNotIn("A private fact", str(messages))
            self.assertEqual(messages[-1], {"role": "user", "content": "Tell me about a topic"})

    def test_research_counts_only_pages_actually_read(self):
        class FakeSearch:
            def search(self, query, limit):
                return [
                    {"title": "Readable", "url": "https://example.org/a", "snippet": "Snippet one."},
                    {"title": "Unavailable", "url": "https://example.org/b", "snippet": "Snippet two."},
                ][:limit]

        class FakeResearcher(Researcher):
            def _fetch(self, url):
                if url.endswith("/b"):
                    raise ValueError("Page was not fetched.")
                return "A factual excerpt. A second sentence."

        result = FakeResearcher(search=FakeSearch()).research("test", max_sources=30)
        self.assertEqual(result["sources_returned"], 2)
        self.assertEqual(result["sources_read"], 1)
        self.assertEqual(result["sources"][1]["status"], "snippet_only")
        self.assertIn("Snippet two", result["summary"])
        self.assertIn("uncertain", result["caveat"])

    def test_search_unwraps_public_result_and_extracts_snippet(self):
        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return None

            def read(self, _limit):
                return (
                    '<a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.org%2Fpage">'
                    "Example title</a><a class=\"result__snippet\">Useful summary.</a>"
                ).encode()

        with patch("web.search.urllib.request.urlopen", return_value=FakeResponse()):
            results = DuckDuckGoSearch().search("test query", limit=1)
        self.assertEqual(results[0]["url"], "https://example.org/page")
        self.assertEqual(results[0]["snippet"], "Useful summary.")

    def test_search_parser_accepts_duckduckgo_lite_markup(self):
        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return None

            def read(self, _limit):
                return (
                    "<td><a rel=\"nofollow\" href=\"//duckduckgo.com/l/?uddg="
                    "https%3A%2F%2Fwww.python.org%2F\" class=\"result-link\">"
                    "Welcome to Python.org</a></td>"
                    "<td class=\"result-snippet\">Official Python documentation and downloads.</td>"
                ).encode()

        with patch("web.search.urllib.request.urlopen", return_value=FakeResponse()):
            results = DuckDuckGoSearch().search("Python", limit=1)
        self.assertEqual(results[0]["url"], "https://www.python.org/")
        self.assertEqual(results[0]["snippet"], "Official Python documentation and downloads.")


if __name__ == "__main__":
    unittest.main()

