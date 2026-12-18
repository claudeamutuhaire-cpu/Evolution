import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import main


class MainTests(unittest.TestCase):
    def test_server_refuses_non_ipv4_loopback_bind_addresses(self):
        for host in ("0.0.0.0", "localhost", "::1", "192.168.1.2"):
            with self.subTest(host=host), patch(
                "main.load_settings",
                return_value={"app": {"host": host}},
            ), patch("main.create_app") as create_app:
                self.assertEqual(main.main([]), 2)
                create_app.assert_not_called()

    def test_server_binds_only_to_ipv4_loopback(self):
        with tempfile.TemporaryDirectory() as directory:
            application = SimpleNamespace(
                extensions={"hunt_services": {"bridge_auth": {"pairing_code": ""}}},
                run=Mock(),
            )
            with (
                patch.dict("os.environ", {"HUNT_HOME": directory}),
                patch("main.load_settings", return_value={"app": {"host": "127.0.0.1", "port": 8765}}),
                patch("main.process_lock"),
                patch("main.create_app", return_value=application),
            ):
                self.assertEqual(main.main([]), 0)
            application.run.assert_called_once_with(
                host="127.0.0.1",
                port=8765,
                debug=False,
                threaded=True,
                use_reloader=False,
            )


if __name__ == "__main__":
    unittest.main()
