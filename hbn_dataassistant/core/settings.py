"""Persistent user settings, independent of Qt."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path

from ..providers.urls import is_public_https
from .catalog.load import BUNDLED_CATALOG
from .files import atomic_json
from .paths import default_data_directory, prepare_runtime, project_root, runtime_directory


class SettingsError(Exception):
    """Report an invalid or inaccessible application settings file."""

    pass


def config_path() -> Path:
    """Return the default settings file for the current runtime."""
    return runtime_directory() / "settings.json"


def default_catalog_dir() -> Path:
    """Locate the catalog shipped with the Python package."""
    return BUNDLED_CATALOG


def _catalog_path(saved: str) -> Path:
    """Resolve the bundled catalog or migrate a recognizable old default."""
    bundled = default_catalog_dir().resolve()
    if saved == "bundled":
        return bundled

    path = Path(saved).expanduser().resolve()
    root = project_root()
    if root is not None and path == root / "catalog":
        return bundled

    # A missing default from a moved checkout is not a custom catalog.
    # Do not silently substitute an existing catalog file or a custom path.
    checkout_names = {"hbn-dataassistant"}
    if root is not None:
        checkout_names.add(root.name.casefold())
    old_checkout = (
        path.name.casefold() == "catalog"
        and path.parent.name.casefold() in checkout_names
    )
    old_package = (
        path.name == "resources" and path.parent.name == "hbn_dataassistant"
    )
    if (old_checkout or old_package) and not any(
        (path / name).exists() for name in ("catalog.json", "data_catalog.json")
    ):
        logging.getLogger(__name__).info(
            "Using the bundled catalog instead of the former location %s.", path
        )
        return bundled
    return path


@dataclass(frozen=True)
class Settings:
    """Validated paths and user preferences shared by the desktop and command line."""

    catalog_dir: Path
    data_dir: Path
    theme: str = "light"
    check_on_startup: bool = False
    index_manifest_url: str = ""
    show_unavailable_loris: bool = True
    show_unavailable_nitrc: bool = True

    def __post_init__(self):
        """Resolve paths and check the values before they can be used or saved."""
        object.__setattr__(self, "catalog_dir", Path(self.catalog_dir).expanduser().resolve())
        object.__setattr__(self, "data_dir", Path(self.data_dir).expanduser().resolve())
        if not isinstance(self.check_on_startup, bool):
            raise SettingsError("Startup check must be a boolean.")
        if not all(isinstance(value, bool) for value in (self.show_unavailable_loris, self.show_unavailable_nitrc)):
            raise SettingsError("Provider visibility settings must be booleans.")
        if not isinstance(self.index_manifest_url, str):
            raise SettingsError("Index manifest URL must be a string.")
        if self.index_manifest_url and not is_public_https(self.index_manifest_url):
            raise SettingsError(
                "Index manifest URL must be a public HTTPS URL without credentials or query parameters."
            )
        if self.theme not in {"light", "dark"}:
            raise SettingsError("Theme must be light or dark.")

    @classmethod
    def defaults(cls, runtime_dir: Path | None = None) -> Settings:
        """Choose the bundled catalog and the runtime's default research data folder."""
        directory = runtime_dir if runtime_dir is not None else runtime_directory()
        return cls(default_catalog_dir(), default_data_directory(directory))

    def as_dict(self) -> dict:
        """Return settings with their resolved paths for the API and CLI."""
        return {
            "catalog_dir": str(self.catalog_dir),
            "data_dir": str(self.data_dir),
            "theme": self.theme,
            "check_on_startup": self.check_on_startup,
            "index_manifest_url": self.index_manifest_url,
            "show_unavailable_loris": self.show_unavailable_loris,
            "show_unavailable_nitrc": self.show_unavailable_nitrc,
        }


class SettingsStore:
    """Read and write the runtime's preferences independently of the desktop app."""

    def __init__(self, path: str | Path | None = None, *, runtime_dir: str | Path | None = None):
        """Choose an explicit settings file or prepare one in the runtime directory."""
        if path is not None and runtime_dir is not None:
            raise ValueError("Specify either a settings file or a runtime directory.")
        self.path = (
            Path(path).expanduser().resolve()
            if path is not None
            else prepare_runtime(runtime_dir) / "settings.json"
        )

    def load(self) -> Settings:
        """Read validated settings or use defaults when the file is absent."""
        if not self.path.exists():
            return Settings.defaults(self.path.parent)
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(payload, dict) or not {"catalog_dir", "data_dir", "theme"} <= set(
                payload
            ) <= {
                "catalog_dir", "data_dir", "theme", "check_on_startup", "index_manifest_url",
                "show_unavailable_loris", "show_unavailable_nitrc",
            }:
                raise ValueError("Unexpected settings fields")
            if not all(
                isinstance(payload[key], str) and payload[key].strip()
                for key in ("catalog_dir", "data_dir", "theme")
            ):
                raise ValueError("Settings values must be nonempty strings")
            saved_catalog = payload["catalog_dir"]
            payload["catalog_dir"] = _catalog_path(saved_catalog)
            return Settings(**payload)
        except (OSError, ValueError, TypeError, SettingsError) as exc:
            raise SettingsError(
                f"Invalid settings file {self.path}: {exc}. Correct or rename the file."
            ) from exc

    def save(self, settings: Settings) -> None:
        """Save validated settings atomically so a failed write preserves the previous file."""
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            payload = settings.as_dict()
            if settings.catalog_dir == default_catalog_dir().resolve():
                payload["catalog_dir"] = "bundled"
            atomic_json(self.path, payload)
        except OSError as exc:
            raise SettingsError(f"Cannot save settings to {self.path}: {exc}") from exc
