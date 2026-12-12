import tempfile
import unittest
from pathlib import Path

from memory.manager import MemoryManager
from tools.android import AndroidTools
from tools.files import FileToolError, WorkspaceFiles
from tools.registry import ToolRegistry


class SecurityTests(unittest.TestCase):
    def test_workspace_rejects_traversal_and_requires_confirmation(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace = WorkspaceFiles(Path(directory) / "workspace")
            with self.assertRaises(FileToolError):
                workspace.read("../outside")
            with self.assertRaises(FileToolError):
                workspace.write("note.txt", "hello")
            workspace.write("nested/note.txt", "hello", confirm=True)
            self.assertEqual(workspace.read("nested/note.txt"), "hello")
            with self.assertRaises(FileToolError):
                workspace.delete("nested/note.txt")
            workspace.delete("nested/note.txt", confirm=True)
            self.assertFalse((workspace.root / "nested/note.txt").exists())

    def test_workspace_rejects_symlink_escape(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            workspace = WorkspaceFiles(root / "workspace")
            outside = root / "outside"
            outside.mkdir()
            (workspace.root / "escape").symlink_to(outside, target_is_directory=True)
            with self.assertRaises(FileToolError):
                workspace.read("escape/secret.txt")

    def test_memory_refuses_symlinked_storage(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "outside.json"
            target.write_text('{"version":1,"facts":[],"summaries":[]}', encoding="utf-8")
            data_dir = root / "memory"
            data_dir.mkdir()
            (data_dir / "memory.json").symlink_to(target)
            with self.assertRaises(RuntimeError):
                MemoryManager(data_dir).list_facts()

    def test_no_arbitrary_shell_task_and_task_requires_confirmation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            registry = ToolRegistry(Path.cwd(), root / "workspace")
            with self.assertRaisesRegex(ValueError, "confirmation"):
                registry.run_task("unit_tests")
            with self.assertRaisesRegex(ValueError, "allowlist"):
                registry.run_task("echo hello", confirm=True)
            self.assertFalse(registry.describe()["arbitrary_shell"])

    def test_android_missing_command_fails_cleanly(self):
        with tempfile.TemporaryDirectory() as directory:
            android = AndroidTools(enabled=False)
            self.assertFalse(android.available("termux-tts-speak"))
            with self.assertRaisesRegex(RuntimeError, "unavailable or disabled"):
                android.speak("hello")

    def test_memory_refuses_common_credentials(self):
        with tempfile.TemporaryDirectory() as directory:
            memory = MemoryManager(directory)
            for secret in ("password=hunter2", "api_key: abc123", "Bearer abc.def"):
                with self.subTest(secret=secret), self.assertRaises(ValueError):
                    memory.remember(secret)


if __name__ == "__main__":
    unittest.main()

