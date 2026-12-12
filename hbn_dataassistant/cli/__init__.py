"""Command-line adapter. Dependencies are managed by the caller or main.py."""

from __future__ import annotations

import argparse
import json
import logging
import sys
import sqlite3
from pathlib import Path

from .. import __version__


def build_parser() -> argparse.ArgumentParser:
    """Define the desktop, catalog, participant, and workspace entry points."""
    parser = argparse.ArgumentParser(
        prog="hbn", description="HBN-DataAssistant: source catalog and desktop interface"
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "--runtime-dir", type=Path, help="Use this directory for settings and local databases"
    )
    parser.add_argument(
        "--catalog-dir", type=Path, help="Use this catalog directory for the current invocation"
    )
    parser.add_argument("--data-dir", type=Path, help="Use this data folder for the current invocation")
    parser.add_argument(
        "--no-install",
        action="store_true",
        help="main.py: do not automatically install dependencies",
    )
    parser.add_argument("--verbose", action="store_true", help="Enable diagnostic logging")
    parser.add_argument("--developer-mode", action="store_true", help="Enable source and archive maintenance")
    commands = parser.add_subparsers(dest="command")
    gui = commands.add_parser("gui", help="Open the desktop application (default)")
    gui.add_argument("--developer-mode", action="store_true", default=argparse.SUPPRESS)
    validate = commands.add_parser("validate", help="Validate curated catalog offline")
    validate.add_argument(
        "--self-test", action="store_true", help="Run catalog validator negative tests"
    )
    from .catalog import add_parser as add_catalog_parser

    add_catalog_parser(commands)
    from .participants import add_parser

    add_parser(commands)
    from .workspace import add_parser as add_workspace_parser

    add_workspace_parser(commands)
    from .archive import add_parser as add_archive_parser

    add_archive_parser(commands)
    from . import access, fields

    access.add_parser(commands)
    fields.add_parser(commands)
    settings = commands.add_parser("settings", help="Read or save workspace settings")
    settings.add_argument("action", choices=["show", "set"], default="show", nargs="?")
    settings.add_argument("--data-dir", type=Path, default=argparse.SUPPRESS)
    settings.add_argument("--catalog-dir", type=Path, default=argparse.SUPPRESS)
    settings.add_argument("--theme", choices=("light", "dark"))
    settings.add_argument("--check-on-startup", action=argparse.BooleanOptionalAction, default=None)
    for provider in ("loris", "nitrc"):
        settings.add_argument(f"--show-unavailable-{provider}", action=argparse.BooleanOptionalAction, default=None)
    return parser


def emit_json(value) -> None:
    """Print machine-readable results to standard output."""
    print(json.dumps(value, indent=2, ensure_ascii=True))


def _maintenance_command(args):
    """Keep live source checks and release creation on the maintainer path."""
    return (
        args.command == "catalog" and args.catalog_command in {"check", "sync", "rebuild", "restore"}
        or args.command == "archive" and args.archive_command in {
            "update", "rebuild", "inspect", "audit", "members", "stage-release", "bundle", "rebase-release",
        }
        or args.command == "participants" and args.participant_command in {
            "build", "index-local", "restore", "review-template", "export", "import", "install-release",
        }
    )


def run(args: argparse.Namespace) -> int:
    """Open the requested runtime and dispatch to the selected command."""
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,
    )
    if _maintenance_command(args) and not args.developer_mode:
        print("Source maintenance requires --developer-mode before the command.", file=sys.stderr)
        return 2
    try:
        from ..api import Application, CatalogError, SettingsError, SettingsStore, SnapshotConflict
    except ImportError as exc:
        print(
            f"HBN-DataAssistant dependency unavailable: {exc}. Install the package dependencies first.",
            file=sys.stderr,
        )
        return 1
    try:
        if args.command == "settings":
            return _settings(args, SettingsStore)
        app = Application(catalog_dir=args.catalog_dir, data_dir=args.data_dir,
                          runtime_dir=args.runtime_dir, developer_mode=args.developer_mode)
        catalog = app.catalog
        if args.command in (None, "gui"):
            logging.getLogger(__name__).info(
                "Catalog %s: %s records validated offline",
                catalog.summary.version,
                catalog.summary.records,
            )
            from ..gui.window import launch

            return launch(app, developer_mode=args.developer_mode)
        if args.command == "workspace":
            from .workspace import run as run_workspace

            return run_workspace(app, args)
        if args.command == "participants":
            from .participants import run as run_participants

            return run_participants(app, args)
        if args.command == "archive":
            from .archive import run as run_archive

            return run_archive(app, args)
        if args.command == "access":
            from .access import run as run_access

            return run_access(app, args)
        if args.command == "fields":
            from .fields import run as run_fields

            return run_fields(app, args)
        if args.command == "validate":
            emit_json(
                {
                    **catalog.summary.as_dict(),
                    "validation": "passed_offline",
                    **({"negative_tests_passed": catalog.self_test()} if args.self_test else {}),
                }
            )
        else:
            from .catalog import run as run_catalog

            return run_catalog(app, args)
        return 0
    except KeyboardInterrupt:
        print("Cancelled.", file=sys.stderr)
        return 130
    except (
        CatalogError,
        SettingsError,
        SnapshotConflict,
        KeyError,
        ImportError,
        OSError,
        ValueError,
        TypeError,
        sqlite3.Error,
    ) as exc:
        print(f"HBN-DataAssistant: {exc}", file=sys.stderr)
        return 1


def _settings(args, store_class):
    """Keep normal invocations read-only and validate settings before saving."""
    from dataclasses import replace
    from ..core.catalog import Catalog

    store = store_class(runtime_dir=args.runtime_dir)
    settings = store.load()
    changes = {name: getattr(args, name) for name in (
        "catalog_dir", "data_dir", "theme", "check_on_startup",
        "show_unavailable_loris", "show_unavailable_nitrc",
    ) if getattr(args, name) is not None}
    if args.action == "set":
        if not changes:
            raise ValueError("Provide at least one setting to change.")
        if changes.keys() & {"catalog_dir", "check_on_startup"} and not args.developer_mode:
            raise PermissionError("Enable --developer-mode to change catalog maintenance settings.")
        settings = replace(settings, **changes)
        Catalog(settings.catalog_dir)
        store.save(settings)
    else:
        settings = replace(settings, **changes)
    emit_json({**settings.as_dict(), "settings_file": str(store.path), "runtime_dir": str(store.path.parent)})
    return 0


def main(argv: list[str] | None = None) -> int:
    """Parse command-line arguments and return an exit status."""
    args = build_parser().parse_args(argv)
    return run(args)
