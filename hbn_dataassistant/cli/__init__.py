"""Command-line adapter. Dependencies are managed by the caller or main.py."""

from __future__ import annotations

import argparse
import json
import logging
import sys
import sqlite3
from pathlib import Path


def build_parser() -> argparse.ArgumentParser:
    """Define the desktop, catalog, participant, and workspace entry points."""
    parser = argparse.ArgumentParser(
        prog="hbn", description="HBN-DataAssistant: source catalog and desktop interface"
    )
    parser.add_argument(
        "--runtime-dir", type=Path, help="Use this directory for settings and local databases"
    )
    parser.add_argument(
        "--catalog-dir", type=Path, help="Use this catalog directory for the current invocation"
    )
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
    catalog = commands.add_parser("catalog", help="Query the catalog")
    sub = catalog.add_subparsers(dest="catalog_command", required=True)
    listing = sub.add_parser("list", help="Search resources")
    listing.add_argument("--query", default="")
    for field in ("category", "provider", "access", "kind"):
        listing.add_argument(f"--{field}")
    listing.add_argument("--json", action="store_true", help="Output full records as JSON")
    show = sub.add_parser("show", help="Show a resolved resource")
    show.add_argument("record_id")
    references = sub.add_parser("references", help="Show research citations and source links")
    references.add_argument("record_id")
    sub.add_parser("summary", help="Show catalog counts and scope")
    for name in ("check", "sync", "rebuild"):
        command = sub.add_parser(name, help=f"{name.capitalize()} public source metadata")
        command.add_argument(
            "--target",
            action="append",
            help="Catalog resource ID or portal; repeat to select multiple",
        )
        command.add_argument(
            "--inventory", action="store_true", help="Enumerate file manifests (may be large)"
        )
    sub.add_parser("snapshots", help="List immutable local snapshots")
    sub.add_parser("status", help="Show local catalog and last synchronization results")
    observed = sub.add_parser("observations", help="Show observed upstream metadata")
    observed.add_argument("--snapshot")
    files = sub.add_parser("files", help="Emit stored file manifest as JSON Lines")
    files.add_argument("target")
    files.add_argument("--snapshot")
    restore = sub.add_parser("restore", help="Activate an earlier snapshot of the current baseline")
    restore.add_argument("snapshot")
    from .participants import add_parser

    add_parser(commands)
    from .workspace import add_parser as add_workspace_parser

    add_workspace_parser(commands)
    from .archive import add_parser as add_archive_parser

    add_archive_parser(commands)
    settings = commands.add_parser("settings", help="Inspect effective settings")
    settings.add_argument("action", choices=["show"], default="show", nargs="?")
    return parser


def emit_json(value) -> None:
    """Print machine-readable results to standard output."""
    print(json.dumps(value, indent=2, ensure_ascii=True))


def _maintenance_command(args):
    """Keep live source checks and release creation on the maintainer path."""
    return (
        args.command == "catalog" and args.catalog_command in {"check", "sync", "rebuild", "restore"}
        or args.command == "archive" and args.archive_command in {
            "update", "rebuild", "inspect", "audit", "stage-release", "bundle", "rebase-release",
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
            from dataclasses import replace

            store = SettingsStore(runtime_dir=args.runtime_dir)
            settings = store.load()
            if args.catalog_dir is not None:
                settings = replace(settings, catalog_dir=args.catalog_dir)
            emit_json(
                {
                    **settings.as_dict(),
                    "settings_file": str(store.path),
                    "runtime_dir": str(store.path.parent),
                }
            )
            return 0
        app = Application(catalog_dir=args.catalog_dir, runtime_dir=args.runtime_dir)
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
        if args.command == "validate":
            emit_json(
                {
                    **catalog.summary.as_dict(),
                    "validation": "passed_offline",
                    **({"negative_tests_passed": catalog.self_test()} if args.self_test else {}),
                }
            )
        elif args.catalog_command == "summary":
            emit_json(catalog.summary.as_dict())
        elif args.catalog_command == "show":
            emit_json(app.resolve(args.record_id))
        elif args.catalog_command == "references":
            from dataclasses import asdict

            info = app.guide.for_resource(args.record_id)
            emit_json({
                "resource": info.record["name"],
                "references": [asdict(item) for item in info.references],
                "sources": [asdict(item) for item in info.sources],
            })
        elif args.catalog_command in ("check", "sync", "rebuild"):
            targets = args.target
            inventory = args.inventory or args.catalog_command == "rebuild"
            if args.catalog_command == "rebuild" and not targets:
                from ..core.discovery import supported_targets

                targets = supported_targets(catalog)
            report = app.check_updates(
                targets=targets,
                inventory=inventory,
                progress=lambda target: print(f"Checking {target}", file=sys.stderr),
            )
            changes = app.repository.changes(report)
            snapshot = (
                app.synchronize(report) if args.catalog_command != "check" else report.base_snapshot
            )
            emit_json(
                {
                    "snapshot": snapshot,
                    "applied": args.catalog_command != "check",
                    "changes": changes,
                    "errors": report.errors,
                }
            )
            return 2 if report.errors else 0
        elif args.catalog_command == "snapshots":
            emit_json(app.repository.history())
        elif args.catalog_command == "status":
            emit_json({"snapshot": app.repository.active, "checks": app.repository.status()})
        elif args.catalog_command == "observations":
            emit_json(app.repository.observations(args.snapshot))
        elif args.catalog_command == "files":
            for row in app.repository.files(args.target, args.snapshot):
                print(json.dumps(row, ensure_ascii=True))
        elif args.catalog_command == "restore":
            app.repository.restore(args.snapshot)
            emit_json({"snapshot": app.repository.active})
        else:
            records = catalog.search(
                args.query,
                category=args.category,
                provider=args.provider,
                access=args.access,
                kind=args.kind,
            )
            if args.json:
                emit_json(records)
            else:
                for record in records:
                    print(f"{record['id']}\t{record['category']}\t{record['name']}")
                print(f"{len(records)} matching source records", file=sys.stderr)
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


def main(argv: list[str] | None = None) -> int:
    """Parse command-line arguments and return an exit status."""
    args = build_parser().parse_args(argv)
    return run(args)
