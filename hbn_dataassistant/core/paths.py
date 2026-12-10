"""Storage locations for source checkouts and installed packages."""

from __future__ import annotations

from contextlib import closing
import logging
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile


log = logging.getLogger(__name__)


def project_root() -> Path | None:
    """Find our source checkout, independently of the working directory."""
    root = Path(__file__).resolve().parents[2]
    if (root / "main.py").is_file() and (root / "pyproject.toml").is_file():
        return root
    return None


def user_directory() -> Path:
    """The platform-specific location used by earlier versions and wheels."""
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return (base / "hbn-dataassistant").expanduser().resolve()


def runtime_directory(override: str | Path | None = None) -> Path:
    """Resolve storage without creating directories or migrating data."""
    selected = (
        override
        if override is not None
        else (os.environ.get("HBN_RUNTIME_DIR") or os.environ.get("HBN_CONFIG_DIR"))
    )
    if selected is not None:
        return Path(selected).expanduser().resolve()
    root = project_root()
    if root is not None:
        return root / "runtime"
    return user_directory()


def default_data_directory(runtime: Path) -> Path:
    """Find the default download and research data directory for this runtime."""
    root = project_root()
    if root is not None and runtime == root / "runtime":
        return root / "data"
    return runtime / "data"


def _copy_catalog(source: Path, destination: Path) -> None:
    # SQLite's backup API includes committed changes still in the WAL.
    """Copy the SQLite database using its backup API so committed WAL data is included."""
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as old:
        with closing(sqlite3.connect(destination)) as new:
            old.backup(new)
            if new.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                raise ValueError("The existing catalog database failed its integrity check.")
    if os.name != "nt":
        destination.chmod(0o600)


def migrate_runtime(source: Path, destination: Path) -> bool:
    """Copy an old installation once, leaving the original as a backup.

    Close other HBN-DataAssistant processes first. Participant snapshots are
    immutable; their bytes must not change because their hashes are their IDs.
    No existing runtime directory is overwritten.
    """
    source, destination = source.resolve(), destination.resolve()
    if source == destination or destination.exists() or not source.is_dir():
        return False
    entries = [source / name for name in ("settings.json", "catalog.sqlite3", "participants")]
    if not any(path.exists() for path in entries):
        return False
    if source in destination.parents or destination in source.parents:
        raise ValueError("Migration source and destination must be separate directories.")
    # Do not follow links to external research storage or credentials.
    for path in entries:
        if path.is_symlink() or (path.is_dir() and any(p.is_symlink() for p in path.rglob("*"))):
            raise ValueError(
                f"Cannot migrate symbolic links in {path}. Use the existing runtime directory instead."
            )
    destination.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".hbn-migration-", dir=destination.parent))
    try:
        if entries[0].is_file():
            shutil.copy2(entries[0], stage / "settings.json")
        if entries[1].is_file():
            _copy_catalog(entries[1], stage / "catalog.sqlite3")
        if entries[2].is_dir():
            shutil.copytree(entries[2], stage / "participants")
        if destination.exists():
            raise FileExistsError(f"Runtime appeared during migration: {destination}")
        stage.rename(destination)
    finally:
        if stage.exists():
            shutil.rmtree(stage)
    log.info("Copied existing runtime from %s to %s; original retained.", source, destination)
    return True


def prepare_runtime(override: str | Path | None = None) -> Path:
    """Initialize storage; migrate only the default checkout on first use."""
    directory = runtime_directory(override)
    if override is None and not (
        os.environ.get("HBN_RUNTIME_DIR") or os.environ.get("HBN_CONFIG_DIR")
    ):
        root = project_root()
        if root is not None and directory == root / "runtime":
            migrate_runtime(user_directory(), directory)
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    return directory
