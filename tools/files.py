"""Workspace-confined file operations; all mutations require explicit confirmation."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path


class FileToolError(ValueError):
    pass


class WorkspaceFiles:
    MAX_FILE_BYTES = 512 * 1024

    def __init__(self, workspace: Path | str):
        self.root = Path(workspace).expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _target(self, relative_path: str) -> Path:
        if (
            not isinstance(relative_path, str)
            or not relative_path.strip()
            or len(relative_path) > 1024
            or "\x00" in relative_path
        ):
            raise FileToolError("A valid relative workspace path is required.")
        try:
            candidate = Path(relative_path)
            if candidate.is_absolute():
                raise FileToolError("Absolute paths are not allowed.")
            if ".." in candidate.parts:
                raise FileToolError("Parent-directory paths are not allowed.")
            target = (self.root / candidate).resolve(strict=False)
            if not target.is_relative_to(self.root):
                raise FileToolError("Path must stay inside the workspace.")
            current = self.root
            for part in candidate.parts:
                if part in ("", "."):
                    continue
                current = current / part
                if current.is_symlink():
                    raise FileToolError("Symlinks are not allowed in workspace paths.")
            return target
        except FileToolError:
            raise
        except (OSError, RuntimeError, ValueError) as exc:
            raise FileToolError("Workspace path could not be safely resolved.") from exc

    def list_files(self) -> list[str]:
        files = []
        for path in self.root.rglob("*"):
            if path.is_symlink():
                continue
            if path.is_file() and not any(part.startswith(".") for part in path.relative_to(self.root).parts):
                files.append(path.relative_to(self.root).as_posix())
        return sorted(files)[:500]

    def read(self, relative_path: str) -> str:
        target = self._target(relative_path)
        try:
            if not target.is_file() or target.stat().st_size > self.MAX_FILE_BYTES:
                raise FileToolError("File is missing or larger than the 512 KiB read limit.")
            return target.read_text(encoding="utf-8")
        except FileToolError:
            raise
        except (OSError, UnicodeDecodeError) as exc:
            raise FileToolError("File could not be read as UTF-8 text.") from exc

    def write(self, relative_path: str, content: str, confirm: bool = False) -> None:
        target = self._target(relative_path)
        if confirm is not True:
            raise FileToolError("Explicit confirmation is required before writing a file.")
        if not isinstance(content, str) or len(content.encode("utf-8")) > self.MAX_FILE_BYTES:
            raise FileToolError("File content exceeds the 512 KiB limit.")
        temp_name = None
        try:
            if target.exists() and not target.is_file():
                raise FileToolError("Only regular files can be written.")
            if target.exists() and target.is_symlink():
                raise FileToolError("Symlinks cannot be overwritten.")
            target.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=target.parent, delete=False
            ) as file:
                temp_name = file.name
                os.chmod(temp_name, 0o600)
                file.write(content)
                file.flush()
                os.fsync(file.fileno())
            os.replace(temp_name, target)
        except FileToolError:
            raise
        except OSError as exc:
            if temp_name and os.path.exists(temp_name):
                os.unlink(temp_name)
            raise FileToolError("File could not be safely written.") from exc

    def delete(self, relative_path: str, confirm: bool = False) -> None:
        target = self._target(relative_path)
        if confirm is not True:
            raise FileToolError("Explicit confirmation is required before deleting a file.")
        try:
            if not target.is_file() or target.is_symlink():
                raise FileToolError("Only an existing regular file can be deleted.")
            target.unlink()
        except FileToolError:
            raise
        except OSError as exc:
            raise FileToolError("File could not be safely deleted.") from exc

