"""Application identity and the notices distributed with the project."""

from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path

APP_NAME = "HBN-DataAssistant"
DISTRIBUTION = "hbn-dataassistant"
AUTHOR = "Remy Duijsens"
LICENSE_NAME = "MIT License"
ARCHIVE_NOTICE = "hbn_dataassistant/resources/participant_archive/NOTICES.md"


def project_notice(filename: str) -> str:
    """Read a project notice from the checkout or the installed wheel."""
    checkout = Path(__file__).resolve().parents[1]
    try:
        if (checkout / "main.py").is_file() and (checkout / "pyproject.toml").is_file():
            return (checkout / filename).read_text(encoding="utf-8")
        return distribution(DISTRIBUTION).read_text(f"licenses/{filename}") or ""
    except (OSError, PackageNotFoundError):
        return ""
