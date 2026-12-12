"""Path validation and atomic writes shared by local stores and downloads."""

import hashlib
from contextlib import contextmanager, closing
import json
import os
from pathlib import Path
import tempfile
import sqlite3


def readable_input_file(root: Path, path: Path) -> bool:
    """Allow ordinary files and retrieved annex objects inside the same input repository."""
    if not path.is_file():
        return False
    if not path.is_symlink():
        return True
    annex = root.resolve() / ".git" / "annex" / "objects"
    return annex in path.resolve().parents


def safe_relative(path: str) -> None:
    """Reject paths that cannot safely be used relative to a dataset root."""
    if (
        path.startswith("/")
        or "\\" in path
        or ":" in path
        or any(part in ("", ".", "..") for part in path.split("/"))
        or any(ord(character) < 32 for character in path)
    ):
        raise ValueError(f"Unsafe relative path: {path!r}")


def sha256(path: str | Path) -> str:
    """Hash a file without loading it into memory."""
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def atomic_json(path: str | Path, value: object) -> None:
    """Replace a JSON file in one step after writing it in the same directory."""
    path = Path(path)
    fd, filename = tempfile.mkstemp(dir=path.parent, prefix=".hbn-", suffix=".json")
    temporary = Path(filename)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, indent=2, ensure_ascii=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


@contextmanager
def registry_write(path: Path):
    """Serialize a local registry's read-modify-write cycle across processes."""
    lock = path.with_suffix(".lock.sqlite3")
    with closing(sqlite3.connect(lock, timeout=15)) as connection:
        connection.execute("BEGIN IMMEDIATE")
        yield
