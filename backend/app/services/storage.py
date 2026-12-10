"""Content-addressed-ish local file storage for uploads.

Files are stored under ``<storage_dir>/<aa>/<bb>/<uuid>.<ext>``: the user-supplied
name is never part of the path (no traversal, no collisions). An S3-compatible
backend can implement the same three methods.
"""

from __future__ import annotations

import hashlib
import os
import uuid
from pathlib import Path
from typing import BinaryIO

from app.core.errors import EmptyFileError, FileTooLargeError

CHUNK = 1024 * 1024


class LocalStorage:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def path(self, key: str) -> Path:
        p = (self.root / key).resolve()
        if self.root.resolve() not in p.parents:
            raise ValueError("invalid storage key")
        return p

    def save_stream(self, stream: BinaryIO, ext: str, max_bytes: int) -> tuple[str, int, str]:
        """Stream to disk while hashing; enforce the size limit without buffering in memory."""
        key_id = uuid.uuid4().hex
        safe_ext = "".join(ch for ch in ext.lower() if ch.isalnum())[:8] or "bin"
        key = f"{key_id[:2]}/{key_id[2:4]}/{key_id}.{safe_ext}"
        dest = self.path(key)
        dest.parent.mkdir(parents=True, exist_ok=True)
        h = hashlib.sha256()
        size = 0
        tmp = dest.with_suffix(dest.suffix + ".part")
        try:
            with open(tmp, "wb") as out:
                while True:
                    chunk = stream.read(CHUNK)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > max_bytes:
                        raise FileTooLargeError(f"File exceeds the {max_bytes // (1024 * 1024)} MB upload limit.")
                    h.update(chunk)
                    out.write(chunk)
            if size == 0:
                raise EmptyFileError("The file is empty.")
            os.replace(tmp, dest)
        finally:
            if tmp.exists():
                tmp.unlink(missing_ok=True)
        return key, size, h.hexdigest()

    def delete(self, key: str) -> None:
        try:
            self.path(key).unlink(missing_ok=True)
        except ValueError:
            pass
