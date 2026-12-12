"""Browse the curated catalog and review provider observations."""

from dataclasses import asdict
import json
import sys

from . import emit_json


def add_parser(commands):
    """Add read-only catalog commands and developer source checks."""
    catalog = commands.add_parser("catalog", help="Query the catalog")
    sub = catalog.add_subparsers(dest="catalog_command", required=True)
    listing = sub.add_parser("list", help="Search resources")
    listing.add_argument("--query", default="")
    for field in ("category", "provider", "access", "kind"):
        listing.add_argument(f"--{field}")
    listing.add_argument("--release", help="HBN release number")
    listing.add_argument("--data-type", action="append", default=[], help="Require a measurement key; repeat")
    listing.add_argument("--observed", action="store_true", help="Require participant evidence in the installed archive")
    listing.add_argument("--all-access", action="store_true", help="Ignore saved provider visibility settings")
    listing.add_argument("--json", action="store_true", help="Output full records as JSON")
    show = sub.add_parser("show", help="Show a resolved resource")
    show.add_argument("record_id")
    references = sub.add_parser("references", help="Show research citations and source links")
    references.add_argument("record_id")
    fields = sub.add_parser("fields", help="Show published and observed field lists for a resource")
    fields.add_argument("record_id")
    sub.add_parser("summary", help="Show catalog counts and scope")
    sub.add_parser("types", help="Show measurement keys for catalog and cohort queries")
    sub.add_parser("releases", help="List HBN release notes and dataset IDs")
    sub.add_parser("sources", help="List provider documentation links")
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


def run(app, args):
    """Dispatch a catalog command using the shared catalog and maintenance APIs."""
    catalog = app.catalog
    if args.catalog_command == "summary":
        emit_json(catalog.summary.as_dict())
    elif args.catalog_command == "show":
        emit_json(app.resolve(args.record_id))
    elif args.catalog_command == "references":
        info = app.guide.for_resource(args.record_id)
        emit_json({
            "resource": info.record["name"],
            "references": [asdict(item) for item in info.references],
            "sources": [asdict(item) for item in info.sources],
            "dates": [asdict(item) for item in info.dates],
            "access": info.access_note,
            "license": info.license_note,
        })
    elif args.catalog_command in {"types", "releases", "sources"}:
        emit_json(catalog.section("data_types" if args.catalog_command == "types" else args.catalog_command))
    elif args.catalog_command == "fields":
        emit_json([asdict(entry) for entry in app.field_inventory.for_resource(args.record_id)])
    elif args.catalog_command in ("check", "sync", "rebuild"):
        report = app.maintenance.check_catalog(
            targets=args.target,
            inventory=args.inventory,
            rebuild=args.catalog_command == "rebuild",
            progress=lambda target: print(f"Checking {target}", file=sys.stderr),
        )
        changes = app.repository.changes(report)
        snapshot = (
            app.maintenance.apply_catalog(report) if args.catalog_command != "check" else report.base_snapshot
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
        emit_json({"snapshot": app.maintenance.restore_catalog(args.snapshot)})
    else:
        search = catalog.search if args.all_access else app.browse_resources
        records = search(
            args.query,
            category=args.category,
            provider=args.provider,
            access=args.access,
            kind=args.kind,
            release=args.release,
            data_types=args.data_type,
        )
        if args.observed:
            evidence = app.archive.observed_resources()
            records = [{**record, "archive_evidence": evidence[record["id"]]}
                       for record in records if record["id"] in evidence]
        if args.json:
            emit_json(records)
        else:
            for record in records:
                print(f"{record['id']}\t{record['category']}\t{record['name']}")
            print(f"{len(records)} matching source records", file=sys.stderr)
    return 0
