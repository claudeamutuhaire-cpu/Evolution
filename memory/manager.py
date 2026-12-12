"""Atomic, user-approved JSON memory with a recoverable backup."""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import uuid
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class MemoryError(RuntimeError):
    pass


_SECRET_PATTERNS = (
    re.compile(r"(?i)\b(?:password|passwd|passphrase)\s*(?:is|to|[:=])\s*\S+"),
    re.compile(r"(?i)\b(?:api[_ -]?key|access[_ -]?token|auth(?:entication)?[_ -]?token)\s*(?:is|to|[:=])\s*\S+"),
    re.compile(r"(?i)\bbearer\s+[a-z0-9._~+/-]+=*"),
    re.compile(r"\b(?:sk-[A-Za-z0-9_-]{12,}|gh[pousr]_[A-Za-z0-9]{20,})\b"),
)


def looks_sensitive(text: str) -> bool:
    return any(pattern.search(text) for pattern in _SECRET_PATTERNS)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class MemoryManager:
    MAX_FILE_BYTES = 2 * 1024 * 1024

    def __init__(self, data_dir: Path | str):
        self.data_dir = Path(data_dir).expanduser()
        self.data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            self.data_dir.chmod(0o700)
        except OSError:
            pass
        self.path = self.data_dir / "memory.json"
        self.backup_path = self.data_dir / "memory.json.bak"
        self._lock = threading.RLock()

    def _empty(self) -> dict[str, Any]:
        return {"version": 1, "facts": [], "summaries": []}

    def _read_json(self, path: Path) -> dict[str, Any]:
        if path.is_symlink():
            raise ValueError("Memory files must not be symlinks.")
        if path.stat().st_size > self.MAX_FILE_BYTES:
            raise ValueError("Memory file exceeds the safe size limit.")
        with path.open(encoding="utf-8") as file:
            data = json.load(file)
        if (
            not isinstance(data, dict)
            or data.get("version") != 1
            or not isinstance(data.get("facts"), list)
            or not isinstance(data.get("summaries"), list)
        ):
            raise ValueError("Invalid memory structure.")
        if any(
            not isinstance(item, dict)
            or not isinstance(item.get("id"), str)
            or not isinstance(item.get("text"), str)
            or len(item["text"]) > 12_000
            for item in data["facts"] + data["summaries"]
        ):
            raise ValueError("Invalid memory item.")
        return data

    def _load(self) -> dict[str, Any]:
        if self.path.is_symlink():
            raise MemoryError("Memory path is a symlink; files were left untouched.")
        if not self.path.exists():
            if self.backup_path.exists():
                try:
                    return self._read_json(self.backup_path)
                except (OSError, json.JSONDecodeError, ValueError) as exc:
                    raise MemoryError("Primary memory is missing and its backup is unreadable.") from exc
            return self._empty()
        try:
            return self._read_json(self.path)
        except (OSError, json.JSONDecodeError, ValueError):
            try:
                return self._read_json(self.backup_path)
            except (OSError, json.JSONDecodeError, ValueError) as exc:
                raise MemoryError("Memory and its backup are unreadable; files were left untouched.") from exc

    def _atomic_write(self, path: Path, data: dict[str, Any]) -> None:
        temp_name = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=self.data_dir, delete=False
            ) as file:
                temp_name = file.name
                os.chmod(temp_name, 0o600)
                json.dump(data, file, ensure_ascii=False, indent=2)
                file.flush()
                os.fsync(file.fileno())
            os.replace(temp_name, path)
            try:
                self.data_dir.chmod(0o700)
            except OSError:
                pass
        except OSError as exc:
            if temp_name:
                try:
                    os.unlink(temp_name)
                except OSError:
                    pass
            raise MemoryError("Could not safely save memory.") from exc

    def _save(self, data: dict[str, Any]) -> None:
        if self.path.exists():
            try:
                self._read_json(self.path)
            except (OSError, json.JSONDecodeError, ValueError):
                # Preserve a corrupt original instead of replacing it with an empty file.
                if not self.backup_path.exists():
                    raise MemoryError("Existing memory is corrupt; refusing to overwrite it.")
            else:
                backup_data = self._read_json(self.path)
                self._atomic_write(self.backup_path, backup_data)
        self._atomic_write(self.path, data)

    def list_facts(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._load()["facts"])

    def remember(self, text: str) -> dict[str, Any]:
        with self._lock:
            text = text.strip()
            if not text or len(text) > 1000:
                raise ValueError("Memory must be between 1 and 1000 characters.")
            if looks_sensitive(text):
                raise ValueError("That looks like a password or token, so I will not save it.")
            data = self._load()
            fact = {"id": uuid.uuid4().hex, "text": text, "created_at": _now(), "updated_at": _now()}
            data["facts"].append(fact)
            self._save(data)
            return fact

    def recall(self, query: str, limit: int = 5) -> list[dict[str, Any]]:
        with self._lock:
            data = self._load()
            facts = data["facts"] + data["summaries"]
            stop_words = {
                "about", "and", "are", "can", "did", "do", "does", "for", "from", "how", "is", "it",
                "me", "my", "of", "please", "tell", "that", "the", "this", "to", "was", "what",
                "when", "where", "which", "who", "why", "with", "you", "your",
            }
            terms = {
                term for term in re.findall(r"\w+", query.casefold())
                if len(term) > 1 and term not in stop_words
            }
            scored = []
            for fact in facts:
                text = str(fact.get("text", ""))
                words = set(re.findall(r"\w+", text.casefold()))
                score = len(terms & words)
                if score:
                    scored.append((score, fact))
            if not terms:
                return list(reversed(facts[-min(max(limit, 1), 20):])) if not query.strip() else []
            scored.sort(
                key=lambda item: (
                    item[0],
                    item[1].get("updated_at") or item[1].get("created_at", ""),
                ),
                reverse=True,
            )
            return [fact for _, fact in scored[:limit]]

    def forget(self, query: str) -> int:
        with self._lock:
            query = query.strip().casefold()
            if not query:
                raise ValueError("Specify which memory to remove.")
            data = self._load()
            kept = [fact for fact in data["facts"] if query not in str(fact.get("text", "")).casefold()]
            kept_summaries = [
                summary for summary in data["summaries"]
                if query not in str(summary.get("text", "")).casefold()
            ]
            removed = len(data["facts"]) - len(kept) + len(data["summaries"]) - len(kept_summaries)
            if removed:
                data["facts"] = kept
                data["summaries"] = kept_summaries
                self._save(data)
            return removed

    def forget_id(self, item_id: str) -> bool:
        with self._lock:
            data = self._load()
            kept = [fact for fact in data["facts"] if fact.get("id") != item_id]
            kept_summaries = [summary for summary in data["summaries"] if summary.get("id") != item_id]
            if len(kept) == len(data["facts"]) and len(kept_summaries) == len(data["summaries"]):
                return False
            data["facts"] = kept
            data["summaries"] = kept_summaries
            self._save(data)
            return True

    def update(self, item_id: str, text: str) -> dict[str, Any] | None:
        with self._lock:
            text = text.strip()
            if not text or len(text) > 1000:
                raise ValueError("Memory must be between 1 and 1000 characters.")
            if looks_sensitive(text):
                raise ValueError("That looks like a password or token, so I will not save it.")
            data = self._load()
            for fact in data["facts"]:
                if fact.get("id") == item_id:
                    fact["text"] = text
                    fact["updated_at"] = _now()
                    self._save(data)
                    return fact
            return None

    def summarize(self, conversation: str) -> dict[str, Any]:
        with self._lock:
            conversation = conversation.strip()
            if not conversation or len(conversation) > 12000:
                raise ValueError("Summary input must be between 1 and 12000 characters.")
            if looks_sensitive(conversation):
                raise ValueError("The text looks like it contains a credential; it was not saved.")
            sentences = [
                sentence.strip()
                for sentence in re.split(r"(?<=[.!?])\s+|\n+", conversation)
                if sentence.strip()
            ]
            if len(sentences) > 5:
                stop_words = {
                    "about", "after", "again", "also", "and", "are", "because", "been", "before",
                    "being", "but", "for", "from", "have", "into", "just", "that", "the", "their",
                    "then", "there", "these", "they", "this", "those", "was", "were", "what", "when",
                    "where", "which", "will", "with", "would", "you", "your",
                }
                words = [
                    {
                        word for word in re.findall(r"\w+", sentence.casefold())
                        if len(word) > 2 and word not in stop_words
                    }
                    for sentence in sentences
                ]
                frequency = Counter(word for sentence_words in words for word in sentence_words)
                ranked = sorted(
                    range(len(sentences)),
                    key=lambda index: (
                        sum(min(frequency[word], 4) for word in words[index])
                        / max(len(words[index]) ** 0.5, 1),
                        -index,
                    ),
                    reverse=True,
                )
                sentences = [sentences[index] for index in sorted(ranked[:5])]
            summary_text = " ".join(sentences)[:1200]
            data = self._load()
            summary = {"id": uuid.uuid4().hex, "text": summary_text, "created_at": _now()}
            data["summaries"].append(summary)
            data["summaries"] = data["summaries"][-100:]
            self._save(data)
            return summary

    def list_summaries(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._load()["summaries"])

