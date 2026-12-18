import tempfile
import unittest
from pathlib import Path
from stat import S_IMODE
from unittest.mock import patch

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

    def test_android_bridge_requires_pairing_and_exchanges_only_messages(self):
        bridge = self.app.extensions["hunt_services"]["bridge_auth"]
        token = "A" * 43
        provider_calls = []

        class FakeProvider:
            name = "test-provider"

            def configured(self):
                return True

            def complete(self, message, preferences=None):
                provider_calls.append(message)
                return "Provider response"

        self.app.extensions["hunt_services"]["assistant"].providers.append(FakeProvider())
        self.app.extensions["hunt_services"]["online_enabled"]["value"] = True
        self.assertEqual(self.client.get("/api/bridge/status").status_code, 401)
        self.assertEqual(
            self.client.post("/api/bridge/pair", json={"code": bridge["pairing_code"], "token": token, "shell": "id"}).status_code,
            400,
        )
        paired = self.client.post(
            "/api/bridge/pair",
            json={"code": bridge["pairing_code"], "token": token},
        )
        self.assertEqual(paired.status_code, 200)
        self.assertEqual(paired.json, {"paired": True})
        token_file = Path(self.temp.name) / "data" / "bridge-token.sha256"
        self.assertEqual(len(token_file.read_text(encoding="ascii").strip()), 64)
        self.assertEqual(S_IMODE(token_file.stat().st_mode), 0o600)
        self.assertNotIn(token, token_file.read_text(encoding="ascii"))
        self.assertEqual(
            self.client.get("/api/bridge/status", headers={"Authorization": f"Bearer {token}"}).json,
            {"connected": True},
        )
        response = self.client.post(
            "/api/bridge/message",
            json={"message": "hello"},
            headers={"Authorization": f"Bearer {token}"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(response.json), {"reply", "mode", "intent", "provider"})
        self.assertEqual(response.json["mode"], "rules")
        self.assertEqual(provider_calls, [])
        self.assertEqual(
            self.client.post(
                "/api/bridge/message",
                json={"message": "hello", "command": "id"},
                headers={"Authorization": f"Bearer {token}"},
            ).status_code,
            400,
        )

    def test_android_bridge_rejects_bad_auth_and_invalid_messages(self):
        bridge = self.app.extensions["hunt_services"]["bridge_auth"]
        token = "B" * 43
        self.client.post(
            "/api/bridge/pair",
            json={"code": bridge["pairing_code"], "token": token},
        )
        headers = {"Authorization": f"Bearer {token}"}
        self.assertEqual(
            self.client.post("/api/bridge/message", json=[], headers=headers).status_code,
            400,
        )
        self.assertEqual(
            self.client.post("/api/bridge/message", json={"message": "  "}, headers=headers).status_code,
            400,
        )
        self.assertEqual(
            self.client.post(
                "/api/bridge/message",
                json={"message": "x" * 4001},
                headers=headers,
            ).status_code,
            400,
        )
        self.assertEqual(
            self.client.get("/api/bridge/status", headers={"Authorization": "Bearer wrong"}).status_code,
            401,
        )

    def test_android_bridge_round_trip_uses_offline_core_only(self):
        bridge = self.app.extensions["hunt_services"]["bridge_auth"]
        token = "J" * 43
        self.client.post(
            "/api/bridge/pair",
            json={"code": bridge["pairing_code"], "token": token},
        )
        assistant = self.app.extensions["hunt_services"]["assistant"]
        with patch.object(
            assistant,
            "respond",
            return_value={
                "reply": "Local reply",
                "mode": "rules",
                "intent": "conversation",
                "provider": "offline",
            },
        ) as respond:
            response = self.client.post(
                "/api/bridge/message",
                json={"message": "hello"},
                headers={"Authorization": f"Bearer {token}"},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["reply"], "Local reply")
        respond.assert_called_once_with("hello", use_online=False, preferences=None)

    def test_android_bridge_rejects_invalid_and_oversized_json(self):
        bridge = self.app.extensions["hunt_services"]["bridge_auth"]
        token = "E" * 43
        self.client.post(
            "/api/bridge/pair",
            json={"code": bridge["pairing_code"], "token": token},
        )
        headers = {"Authorization": f"Bearer {token}"}
        self.assertEqual(
            self.client.post(
                "/api/bridge/message",
                data='{"message":"one","message":"two"}',
                content_type="application/json",
                headers=headers,
            ).status_code,
            400,
        )
        self.assertEqual(
            self.client.post(
                "/api/bridge/message",
                data='{"message":"hello"}',
                content_type="text/plain",
                headers=headers,
            ).status_code,
            400,
        )
        oversized = self.client.post(
            "/api/bridge/message",
            data=b'{"message":"' + b"x" * 40000 + b'"}',
            content_type="application/json",
            headers=headers,
        )
        self.assertEqual(oversized.status_code, 413)

    def test_android_bridge_revocation_invalidates_persisted_token(self):
        bridge = self.app.extensions["hunt_services"]["bridge_auth"]
        token = "F" * 43
        self.client.post(
            "/api/bridge/pair",
            json={"code": bridge["pairing_code"], "token": token},
        )
        token_file = Path(self.temp.name) / "data" / "bridge-token.sha256"
        self.assertTrue(token_file.exists())
        revoked = self.client.post(
            "/api/bridge/revoke",
            headers={"Authorization": f"Bearer {token}"},
        )
        self.assertEqual(revoked.status_code, 200)
        self.assertEqual(revoked.json, {"revoked": True, "restart_required": True})
        self.assertFalse(token_file.exists())
        self.assertEqual(
            self.client.get(
                "/api/bridge/status",
                headers={"Authorization": f"Bearer {token}"},
            ).status_code,
            401,
        )

    def test_android_bridge_rate_limits_messages(self):
        bridge = self.app.extensions["hunt_services"]["bridge_auth"]
        token = "G" * 43
        self.client.post(
            "/api/bridge/pair",
            json={"code": bridge["pairing_code"], "token": token},
        )
        headers = {"Authorization": f"Bearer {token}"}
        for _ in range(30):
            self.assertEqual(
                self.client.post(
                    "/api/bridge/message",
                    json={"message": "hello"},
                    headers=headers,
                ).status_code,
                200,
            )
        limited = self.client.post(
            "/api/bridge/message",
            json={"message": "hello"},
            headers=headers,
        )
        self.assertEqual(limited.status_code, 429)

    def test_android_bridge_maps_core_timeout(self):
        bridge = self.app.extensions["hunt_services"]["bridge_auth"]
        token = "H" * 43
        self.client.post(
            "/api/bridge/pair",
            json={"code": bridge["pairing_code"], "token": token},
        )
        with patch.object(
            self.app.extensions["hunt_services"]["assistant"],
            "respond",
            side_effect=TimeoutError,
        ):
            response = self.client.post(
                "/api/bridge/message",
                json={"message": "hello"},
                headers={"Authorization": f"Bearer {token}"},
            )
        self.assertEqual(response.status_code, 504)
        self.assertIn("timed out", response.json["error"])

    def test_android_bridge_pairing_code_locks_after_five_failures(self):
        pairing_code = self.app.extensions["hunt_services"]["bridge_auth"]["pairing_code"]
        invalid_code = ("1" if pairing_code[0] != "1" else "2") + pairing_code[1:]
        for _ in range(5):
            response = self.client.post(
                "/api/bridge/pair",
                json={"code": invalid_code, "token": "C" * 43},
            )
            self.assertEqual(response.status_code, 401)
        response = self.client.post(
            "/api/bridge/pair",
            json={
                "code": pairing_code,
                "token": "D" * 43,
            },
        )
        self.assertEqual(response.status_code, 429)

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

