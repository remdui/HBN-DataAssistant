"""CLI arguments and presentation. The participant services own all logic."""

from collections import Counter
import json
from pathlib import Path
import sys


def add_parser(commands):
    """Add commands for participant queries, snapshot management, and cohort export."""
    parser = commands.add_parser("participants", help="Build and query the participant index")
    sub = parser.add_subparsers(dest="participant_command", required=True)
    build = sub.add_parser(
        "build", help="Build a local public-source candidate from stored manifests"
    )
    build.add_argument("--snapshot", help="Catalog snapshot (default: active)")
    build.add_argument(
        "--target", action="append", help="Catalog resource ID; repeat to select multiple"
    )
    build.add_argument(
        "--discover",
        action="store_true",
        help="Discover selected public file manifests first (potentially large)",
    )
    build.add_argument(
        "--participant-tables",
        action="store_true",
        help="Fetch small public NEMAR/S3 participants.tsv files",
    )
    build.add_argument(
        "--summary", action="store_true", help="Show counts rather than individual coverage records"
    )
    build.add_argument(
        "--metadata-config", type=Path, help="JSON list of curated public metadata table mappings"
    )
    local = sub.add_parser(
        "index-local", help="Build a separate private index from local files and tables"
    )
    local.add_argument("config", type=Path, help="JSON list of local input specifications")
    local.add_argument(
        "--authorized",
        action="store_true",
        help="Confirm authorization to process these local research data",
    )
    for name in ("status", "sources"):
        command = sub.add_parser(name, help=f"Show index {name}")
        command.add_argument("--include-private", action="store_true")
        if name == "status":
            command.add_argument(
                "--summary",
                action="store_true",
                help="Show counts rather than individual coverage records",
            )
    for name in ("list", "show", "files", "select"):
        command = sub.add_parser(
            name,
            help={
                "list": "List indexed participants",
                "show": "Inspect a participant",
                "files": "List associated files as JSON Lines",
                "select": "Select and optionally save a cohort",
            }[name],
        )
        command.add_argument("--include-private", action="store_true")
        command.add_argument("--snapshot", help="Pin a public participant snapshot")
        command.add_argument("--private-snapshot", help="Pin a private participant snapshot")
        if name in ("show", "files"):
            command.add_argument("participant_id")
        if name == "files":
            command.add_argument("--type", action="append")
        if name in ("list", "select"):
            command.add_argument("--query", help="Partial HBN GUID")
            command.add_argument(
                "--require",
                action="append",
                default=[],
                help="Data type ID; all required types must be observed",
            )
            command.add_argument(
                "--record", action="append", default=[], help="Catalog resource membership"
            )
            command.add_argument(
                "--variable", nargs=2, action="append", default=[], metavar=("RESOURCE", "COLUMN")
            )
            command.add_argument("--age", nargs=2, type=float, metavar=("MIN", "MAX"))
            command.add_argument("--age-source")
            command.add_argument("--sex")
            command.add_argument("--site")
            command.add_argument("--attribute-source")
            command.add_argument(
                "--release", help="Membership in a catalog HBN release (not a visit)"
            )
            command.add_argument(
                "--acquisition",
                nargs=2,
                action="append",
                default=[],
                metavar=("TYPE", "TASK"),
                help="Require one acquisition with type and task",
            )
            command.add_argument("--quality", help="Exact code from an explicitly mapped QC table")
            command.add_argument("--quality-source")
            command.add_argument(
                "--allow-reported",
                action="store_true",
                help="Also accept explicitly mapped metadata availability flags",
            )
        if name == "list":
            command.add_argument(
                "--count",
                action="store_true",
                help="Only print the number of matching participants",
            )
        if name == "select":
            command.add_argument("--save", type=Path, help="Save the pinned cohort locally")
            command.add_argument(
                "--availability-csv", type=Path, help="Export local availability matrix"
            )
            command.add_argument(
                "--file-manifest", type=Path, help="Export associated file evidence as JSON Lines"
            )
            command.add_argument(
                "--estimate",
                action="store_true",
                help="Estimate known manifest bytes (not a complete download plan)",
            )
    load = sub.add_parser(
        "load-cohort", help="Reproduce a saved cohort against its pinned snapshots"
    )
    load.add_argument("path", type=Path)
    hist = sub.add_parser("snapshots", help="List stored participant snapshots")
    hist.add_argument("--include-private", action="store_true")
    restore = sub.add_parser("restore", help="Activate an earlier participant snapshot")
    restore.add_argument("snapshot")
    restore.add_argument("--private", action="store_true")
    sub.add_parser(
        "review-template", help="Output unapproved source-level redistribution review template"
    )
    export = sub.add_parser("export", help="Create reviewed public release artifacts")
    export.add_argument("directory", type=Path)
    export.add_argument(
        "--approvals",
        required=True,
        type=Path,
        help="Source-specific redistribution approvals JSON",
    )
    export.add_argument("--snapshot")
    install = sub.add_parser(
        "import", help="Install a reviewed public index from local release files"
    )
    install.add_argument("manifest", type=Path)
    for name in ("check-release", "install-release"):
        command = sub.add_parser(
            name, help="Check or install a published index from a trusted HTTPS manifest"
        )
        command.add_argument("url")


def _json(path):
    """Read a local JSON specification."""
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _emit(value):
    """Print structured participant command results."""
    print(json.dumps(value, indent=2, ensure_ascii=True))


def _summarize(status):
    """Replace per-resource coverage rows with counts by status."""
    return [
        {
            **{key: value for key, value in row.items() if key != "coverage"},
            "coverage_counts": dict(Counter(item["status"] for item in row["coverage"])),
        }
        for row in status
    ]


def _pinned(index, args):
    """Resolve requested snapshot IDs, including private data only when selected."""
    snapshots = index.snapshots(include_private=args.include_private or bool(args.private_snapshot))
    if args.snapshot:
        snapshots["public_candidate"] = args.snapshot
    if args.private_snapshot:
        snapshots["private"] = args.private_snapshot
    return snapshots


def run(app, args):
    """Dispatch a participant command against the application's local index."""
    from ..participants import distribution
    from ..participants.indexing import load_local_specifications

    index = app.participants
    command = args.participant_command
    progress = lambda label: print(f"Indexing {label}", file=sys.stderr)
    if command == "build":
        snapshot, errors = app.build_participant_index(
            snapshot=args.snapshot,
            targets=args.target,
            discover=args.discover,
            participant_tables=args.participant_tables,
            metadata_tables=_json(args.metadata_config) if args.metadata_config else (),
            progress=progress,
        )
        for target, error in errors.items():
            print(f"{target}: {error}", file=sys.stderr)
        status = index.status()
        _emit(
            {
                "snapshot": snapshot,
                "status": _summarize(status) if args.summary else status,
                "discovery_errors": errors,
            }
        )
        return (
            2
            if errors
            or any(c["status"] == "public_table_failed" for s in status for c in s["coverage"])
            else 0
        )
    if command == "index-local":
        if not args.authorized:
            raise ValueError("Confirm authorization for local research data with --authorized")
        specifications = load_local_specifications(args.config)
        _emit(
            {"snapshot": index.index_local(specifications, progress=progress), "scope": "private"}
        )
    elif command == "status":
        status = index.status(include_private=args.include_private)
        _emit(_summarize(status) if args.summary else status)
    elif command == "sources":
        _emit(index.sources(snapshots=index.snapshots(include_private=args.include_private)))
    elif command in ("list", "select"):
        cohort = index.select(
            require=args.require,
            records=args.record,
            variables=args.variable,
            participant=args.query,
            age=args.age,
            age_source=args.age_source,
            sex=args.sex,
            site=args.site,
            attribute_source=args.attribute_source,
            allow_reported=args.allow_reported,
            release=args.release,
            acquisitions=[{"data_type": dtype, "task": task} for dtype, task in args.acquisition],
            quality=args.quality,
            quality_source=args.quality_source,
            snapshots=_pinned(index, args),
        )
        if command == "list":
            if args.count:
                print(cohort.count())
            else:
                _emit({"snapshots": cohort.snapshots, "participants": cohort.availability()})
        else:
            if args.save:
                cohort.save(args.save)
            if args.availability_csv:
                cohort.export_availability(args.availability_csv)
            if args.file_manifest:
                cohort.export_files(args.file_manifest, data_types=args.require or None)
            result = {
                "snapshots": cohort.snapshots,
                "criteria": cohort.criteria,
                "count": cohort.count(),
                "participant_ids": cohort.participant_ids,
            }
            if args.estimate:
                result["estimated_manifest_size"] = cohort.download_size(
                    data_types=args.require or None
                )
            _emit(result)
    elif command == "show":
        _emit(index.participant(args.participant_id, snapshots=_pinned(index, args)))
    elif command == "files":
        participant = index.participant(args.participant_id, snapshots=_pinned(index, args))
        for row in index.files(
            [participant["id"]], snapshots=participant["snapshots"], data_types=args.type
        ):
            print(json.dumps(row, ensure_ascii=True))
    elif command == "snapshots":
        scopes = ("public_candidate", "private") if args.include_private else ("public_candidate",)
        _emit({scope: index.snapshot_history(scope) for scope in scopes})
    elif command == "restore":
        index.restore("private" if args.private else "public_candidate", args.snapshot)
        _emit({"snapshot": args.snapshot})
    elif command == "review-template":
        _emit(distribution.review_template(index))
    elif command == "export":
        _emit(
            {
                "manifest": str(
                    distribution.export_index(
                        index, args.directory, _json(args.approvals), snapshot=args.snapshot
                    )
                )
            }
        )
    elif command == "import":
        _emit({"snapshot": distribution.import_index(index, args.manifest)})
    elif command == "check-release":
        _emit(distribution.check_release(index, args.url))
    elif command == "install-release":
        _emit({"snapshot": distribution.install_release(index, args.url)})
    elif command == "load-cohort":
        cohort = index.load_cohort(args.path)
        _emit(
            {
                "count": cohort.count(),
                "snapshots": cohort.snapshots,
                "participant_ids": cohort.participant_ids,
            }
        )
    return 0
