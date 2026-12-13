import tempfile
import unittest
from pathlib import Path

from webapp import create_app


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.app = create_app(
            settings={"providers": [], "local_model": {"enabled": False}, "integrations": {"termux_api": False}},
            data_dir=root / "data",
            workspace=root / "workspace",
        )
        self.client = self.app.test_client()
        self.client.get("/")

    def tearDown(self):
        self.temp.cleanup()

    def test_startup_chat_and_api_shape(self):
        self.assertEqual(self.client.get("/").status_code, 200)
        self.assertEqual(self.client.get("/api/status").status_code, 200)
        response = self.client.post("/api/chat", json={"message": "hello"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(response.json), {"reply", "mode", "intent", "provider"})
        self.assertEqual(response.json["mode"], "rules")

    def test_invalid_input_and_online_off_by_default(self):
        self.assertEqual(self.client.post("/api/chat", json=[]).status_code, 400)
        self.assertEqual(self.client.post("/api/chat", json={"message": ""}).status_code, 400)
        self.assertFalse(self.client.get("/api/status").json["online_enabled"])
        self.assertEqual(
            self.client.post("/api/research", json={"query": "test"}).status_code,
            403,
        )
        self.assertEqual(
            self.client.post("/api/voice/speak", json={"text": "hello"}).status_code,
            503,
        )

    def test_memory_file_confirmation_and_tool_boundaries(self):
        saved = self.client.post("/api/memory", json={"text": "My project is HUNT"})
        self.assertEqual(saved.status_code, 201)
        self.assertEqual(self.client.get("/api/memory").json["facts"][0]["text"], "My project is HUNT")
        item_id = saved.json["fact"]["id"]
        self.assertEqual(
            self.client.patch(f"/api/memory/{item_id}", json={"text": "Corrected project"}).status_code,
            409,
        )
        self.assertEqual(
            self.client.patch(
                f"/api/memory/{item_id}",
                json={"text": "Corrected project", "confirm": True},
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.post("/api/workspace/file", json={"path": "hello.txt", "content": "hi"}).status_code,
            409,
        )
        self.assertEqual(
            self.client.post(
                "/api/workspace/file",
                json={"path": "hello.txt", "content": "hi", "confirm": True},
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.post("/api/tools/run", json={"task": "echo hi", "confirm": True}).status_code,
            400,
        )

    def test_host_and_origin_guard(self):
        response = self.client.get("/api/status", headers={"Host": "attacker.example"})
        self.assertEqual(response.status_code, 403)

    def test_api_requires_local_session_cookie(self):
        client = self.app.test_client()
        self.assertEqual(client.get("/api/status").status_code, 401)
        client.get("/")
        self.assertEqual(client.get("/api/status").status_code, 200)
        response = self.client.get(
            "/api/status",
            headers={"Origin": "https://attacker.example"},
        )
        self.assertEqual(response.status_code, 403)

    def test_online_provider_needs_explicit_session_permission(self):
        provider_calls = []

        class FakeProvider:
            name = "test-provider"

            def configured(self):
                return True

            def complete(self, message, preferences=None):
                provider_calls.append(message)
                return "Provider response"

        self.app.extensions["hunt_services"]["assistant"].providers.append(FakeProvider())
        response = self.client.post(
            "/api/chat",
            json={"message": "Tell me a story", "use_online": True},
        )
        self.assertEqual(response.json["mode"], "rules")
        self.assertEqual(provider_calls, [])
        self.client.post("/api/settings/online", json={"enabled": True})
        response = self.client.post(
            "/api/chat",
            json={"message": "Tell me a story", "use_online": True},
        )
        self.assertEqual(response.json["mode"], "provider")
        self.assertEqual(provider_calls, ["Tell me a story"])


if __name__ == "__main__":
    unittest.main()

