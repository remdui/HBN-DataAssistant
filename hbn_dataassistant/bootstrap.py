"""Development launcher: check dependencies before importing the application.

Only this module may invoke pip. The installed CLI and public API never do.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tomllib
from pathlib import Path


class BootstrapError(Exception):
    """Report a startup problem with the interpreter or its dependencies."""

    pass


def requirements(root: Path, gui: bool) -> list[str]:
    """Read the package requirements, including Qt only for desktop startup."""
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    return project["dependencies"] + (project["optional-dependencies"]["gui"] if gui else [])


def missing_requirements(specs: list[str]) -> list[str]:
    # packaging is itself checked, so a pristine virtual environment works.
    """Return requirements that the current interpreter cannot satisfy."""
    try:
        from packaging.requirements import Requirement
        from importlib.metadata import version, PackageNotFoundError
    except ImportError:
        return specs[:]
    missing = []
    for spec in specs:
        requirement = Requirement(spec)
        try:
            installed = version(requirement.name)
            if not requirement.specifier.contains(installed, prereleases=False):
                missing.append(spec)
        except PackageNotFoundError:
            missing.append(spec)
    return missing


def probe(gui: bool) -> bool:
    """Check imports in a fresh process, including Qt's system libraries when requested."""
    modules = "import jsonschema, packaging" + (
        "; from PySide6 import QtCore, QtGui, QtWidgets" if gui else ""
    )
    return subprocess.run([sys.executable, "-c", modules], check=False).returncode == 0


def in_venv() -> bool:
    """Check whether installing into this interpreter stays inside a virtual environment."""
    return sys.prefix != getattr(sys, "base_prefix", sys.prefix)


def venv_python(root: Path) -> Path:
    """Locate the project environment's interpreter on Windows or Unix."""
    return root / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def ensure(root: Path, *, gui: bool, no_install: bool, argv: list[str]) -> int | None:
    """Return a child process exit code if relaunched; otherwise None."""
    specs = requirements(root, gui)
    missing = missing_requirements(specs)
    if not missing and probe(gui):
        return None
    if no_install:
        raise BootstrapError(
            "Dependencies missing, incompatible, or not importable. Install with: "
            + ('python -m pip install -e ".[gui]"' if gui else "python -m pip install -e .")
        )
    if not in_venv():
        interpreter = venv_python(root)
        if not interpreter.is_file():
            print("Creating project-local .venv (system Python will not be modified).", flush=True)
            subprocess.run([sys.executable, "-m", "venv", str(root / ".venv")], check=True)
        if not interpreter.is_file():
            raise BootstrapError("Project virtual environment has no Python interpreter.")
        return subprocess.call([str(interpreter), str(root / "main.py"), *argv])
    if not missing:
        raise BootstrapError(
            "Installed dependencies cannot be imported. See the import error above; "
            "on Linux, check Qt system libraries or recreate the virtual environment."
        )
    print(
        "Installing required dependencies into the active virtual environment:\n  "
        + "\n  ".join(missing),
        flush=True,
    )
    subprocess.run(
        [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", *specs], check=True
    )
    # Fresh process avoids stale module metadata and binary modules after pip.
    return subprocess.call([sys.executable, str(root / "main.py"), "--no-install", *argv])
