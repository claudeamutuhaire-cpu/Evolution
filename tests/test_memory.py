import json
import tempfile
import unittest
from pathlib import Path

from memory.manager import MemoryError, MemoryManager


class MemoryTests(unittest.TestCase):
    def test_persistence_recall_forget_and_summary(self):
        with tempfile.TemporaryDirectory() as directory:
            memory = MemoryManager(directory)
            first = memory.remember("My project is called HUNT")
            memory.remember("I prefer concise answers")
            self.assertEqual(memory.recall("project")[0]["id"], first["id"])
            summary = memory.summarize("We built a local assistant. It remembers approved facts.")
            restarted = MemoryManager(directory)
            self.assertEqual(len(restarted.list_facts()), 2)
            self.assertEqual(restarted.list_summaries()[0]["id"], summary["id"])
            corrected = restarted.update(first["id"], "My project is called HUNT-AI")
            self.assertEqual(corrected["text"], "My project is called HUNT-AI")
            self.assertEqual(restarted.forget("built"), 1)
            self.assertEqual(restarted.list_summaries(), [])
            self.assertEqual(restarted.forget_id(first["id"]), True)
            self.assertEqual(len(restarted.list_facts()), 1)

    def test_rejects_secrets(self):
        with tempfile.TemporaryDirectory() as directory:
            memory = MemoryManager(directory)
            with self.assertRaisesRegex(ValueError, "password or token"):
                memory.remember("password: dont-save-this")
            with self.assertRaises(ValueError):
                memory.summarize("api_key=abcd")
            self.assertEqual(memory.list_facts(), [])

    def test_summary_is_bounded_extractive_and_memory_file_is_private(self):
        with tempfile.TemporaryDirectory() as directory:
            memory = MemoryManager(directory)
            transcript = (
                "The project is HUNT-AI. We chose local JSON memory. "
                "The user wants an offline assistant. The app runs in Termux. "
                "The app needs confirmed file writes. The next step is on-device testing."
            )
            summary = memory.summarize(transcript)
            self.assertLess(len(summary["text"]), len(transcript))
            self.assertIn("Termux", summary["text"])
            if hasattr(memory.path, "stat"):
                self.assertEqual(memory.path.stat().st_mode & 0o777, 0o600)

    def test_corrupt_primary_recovers_backup_and_does_not_clobber(self):
        with tempfile.TemporaryDirectory() as directory:
            memory = MemoryManager(directory)
            saved = memory.remember("A safe fact")
            memory.remember("Another safe fact")
            memory.path.write_text("{ broken", encoding="utf-8")
            self.assertEqual(memory.list_facts()[0]["id"], saved["id"])
            memory.backup_path.write_text("{ broken too", encoding="utf-8")
            with self.assertRaises(MemoryError):
                memory.remember("Do not erase prior data")
            self.assertEqual(memory.path.read_text(encoding="utf-8"), "{ broken")

    def test_missing_primary_recovers_last_known_good_backup(self):
        with tempfile.TemporaryDirectory() as directory:
            memory = MemoryManager(directory)
            first = memory.remember("First fact")
            memory.remember("Second fact")
            memory.path.unlink()
            recovered = MemoryManager(directory).list_facts()
            self.assertEqual([fact["id"] for fact in recovered], [first["id"]])


if __name__ == "__main__":
    unittest.main()

