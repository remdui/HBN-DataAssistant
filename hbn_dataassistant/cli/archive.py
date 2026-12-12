"""Rebuild, refresh and query the offline HBN participant archive."""

import json
from pathlib import Path
import sys


def add_parser(commands):
    """Expose the archive's researcher and maintainer operations."""
    sub = commands.add_parser("archive", help="Work with the offline participant archive")
    actions = sub.add_subparsers(dest="archive_command", required=True)
    actions.add_parser("status", help="Show observed sources and coverage gaps")
    actions.add_parser("initialize", help="Install the bundled archive offline if needed")
    show = actions.add_parser("show", help="Inspect evidence for one participant")
    show.add_argument("participant")
    show.add_argument("--cohort", type=Path, help="Use evidence pinned to a saved cohort")
    actions.add_parser("rebuild", help="Rebuild from saved observations, offline")
    stage = actions.add_parser(
        "stage-release", help="Prepare a public archive candidate and review form"
    )
    stage.add_argument("destination", type=Path)
    stage.add_argument("--target", action="append", default=[])
    bundle = actions.add_parser("bundle", help="Package a reviewed public archive")
    bundle.add_argument("candidate", type=Path)
    bundle.add_argument("destination", type=Path)
    bundle.add_argument("--approvals", type=Path, required=True)
    rebase = actions.add_parser("rebase-release", help="Carry a reviewed bundle across unrelated catalog edits")
    rebase.add_argument("previous_catalog", type=Path)
    rebase.add_argument("destination", type=Path)
    update = actions.add_parser("update", help="Refresh metadata and downloadable file listings")
    scope = update.add_mutually_exclusive_group()
    scope.add_argument("--target", action="append", help="Check a catalog resource ID; repeat")
    scope.add_argument("--public-tables", action="store_true", help="Load public tables for offline filters")
    update.add_argument(
        "--refresh", action="store_true", help="Recheck previously observed sources"
    )
    update.add_argument(
        "--signed-in", action="store_true", help="Use your NITRC session for native listings"
    )
    inspect = actions.add_parser(
        "inspect", help="Inspect and discard native archives within a transfer budget"
    )
    inspect.add_argument("record_id")
    inspect.add_argument(
        "participant", nargs="*", help="Participant IDs in the release"
    )
    inspect.add_argument("--release", action="store_true", help="Resume a release-wide inspection")
    inspect.add_argument("--max-mib", type=int, default=64)
    inspect.add_argument("--authorized", action="store_true", required=True)
    audit = actions.add_parser("audit", help="Inspect downloadable files and discard the raw copies")
    audit.add_argument("resources", nargs="*", help="Catalog resource IDs")
    bulk = audit.add_mutually_exclusive_group()
    bulk.add_argument("--public-tables", action="store_true", help="Include every listed public CSV or TSV")
    bulk.add_argument("--public-files", action="store_true", help="Include every direct public file")
    audit_scope = audit.add_mutually_exclusive_group()
    audit_scope.add_argument("--cohort", type=Path, help="Inspect a saved cohort for collection resources")
    audit_scope.add_argument("--full-collection", action="store_true", help="Inspect listed collection files")
    audit.add_argument("--max-mib", type=int, default=64, help="Total transfer budget")
    audit.add_argument("--per-file-mib", type=int, default=16, help="Per-file transfer budget")
    audit.add_argument("--refresh", action="store_true", help="Reinspect files with existing evidence")
    audit.add_argument("--full-contents", action="store_true", help="Read all supported headers in downloaded archives")
    audit.add_argument("--authorized", action="store_true", required=True)
    members = actions.add_parser("members", help="Read a locally inspected archive's exact file list")
    members.add_argument("record_id")
    members.add_argument("--file-key", help="File key printed by archive audit for a collection")
    select = actions.add_parser("select", help="Find participants and their available sources")
    select.add_argument("--participant")
    select.add_argument("--modality", action="append", default=[], help="Require a modality key, such as MRI or EEG")
    select.add_argument("--require-type", action="append", default=[])
    select.add_argument("--require-resource", action="append", default=[], metavar="RESOURCE_ID")
    select.add_argument("--check-listings", action="store_true", help="Check selected public resources missing from the archive")
    select.add_argument("--observed-only", action="store_true", help="Exclude availability reported only in HBN metadata")
    select.add_argument(
        "--age",
        nargs=2,
        type=float,
        metavar=("MIN", "MAX"),
        help="Inclusive range in the HBN public metadata table",
    )
    select.add_argument(
        "--filter", nargs=4, action="append", default=[], metavar=("INPUT", "COLUMN", "OP", "VALUE")
    )
    select.add_argument("--ids", action="store_true", help="Include participant IDs")
    select.add_argument("--save", type=Path, help="Save a cohort for workspace download")
    export = actions.add_parser("export", help="Save a quick participant table as CSV or TSV")
    export.add_argument("destination", type=Path)
    export.add_argument("--cohort", type=Path, help="Export a saved cohort instead of the full archive")
    export.add_argument("--measurements", action="store_true", help="Add observed measurement availability")
    export.add_argument(
        "--reported-measurements", action="store_true", help="Add separate columns for HBN-reported measurements"
    )
    export.add_argument("--datasets", action="store_true", help="Add one column per dataset")
    export.add_argument(
        "--field", nargs=2, action="append", default=[], metavar=("RESOURCE", "COLUMN"),
        help="Include an original field from a public HBN table; repeat",
    )
    export.add_argument(
        "--zero-for-unknown", action="store_true", help="Use 0 for missing archive evidence"
    )
    export.add_argument(
        "--load-public", action="store_true", help="Fetch selected public tables if they are missing"
    )
    plan = actions.add_parser("plan", help="Review the exact files for a saved cohort")
    plan.add_argument("cohort", type=Path)
    plan.add_argument("resources", nargs="+", help="One or more catalog resource IDs")
    plan.add_argument(
        "--destination", type=Path, help="Show new bytes and free space at this folder"
    )
    plan.add_argument(
        "--probe-sizes",
        action="store_true",
        help="Check missing HTTP sizes without downloading data",
    )
    plan.add_argument(
        "--include-files", action="store_true", help="Include filenames in the output"
    )
    download = actions.add_parser(
        "download", help="Download several chosen resources for one cohort"
    )
    download.add_argument("cohort", type=Path)
    download.add_argument("destination", type=Path)
    download.add_argument("resources", nargs="+", help="One or more catalog resource IDs")
    download.add_argument("--authorized", action="store_true", required=True)
    for action in (plan, download):
        action.add_argument(
            "--features-only",
            action="append",
            default=[],
            metavar="RESOURCE",
            help="Get only precomputed FreeSurfer tables for this resource; repeat",
        )


def run(app, args):
    """Run an archive command without importing the desktop interface."""
    from ..research import Filter

    archive = app.archive
    command = args.archive_command

    def progress(message):
        print(message, file=sys.stderr)

    if command == "update":
        targets = args.target or ()
        result = app.maintenance.update_archive(
            public_tables=args.public_tables,
            targets=targets,
            refresh=args.refresh,
            signed_in=args.signed_in,
            progress=progress,
        )
        if args.public_tables:
            targets = tuple(record["id"] for record in archive.field_tables.records())
    elif command == "rebuild":
        result = app.maintenance.rebuild_archive(progress=progress)
    elif command == "stage-release":
        result = app.maintenance.stage_release(args.destination, targets=args.target, progress=progress)
    elif command == "bundle":
        result = app.maintenance.bundle_release(args.candidate, args.destination, approvals=args.approvals)
    elif command == "rebase-release":
        result = app.maintenance.rebase_release(args.previous_catalog, args.destination)
    elif command == "inspect":
        if args.release == bool(args.participant):
            raise ValueError("Provide participant IDs or choose --release.")
        result = app.maintenance.inspect_release(
            args.record_id, participants=None if args.release else args.participant,
            max_bytes=args.max_mib * 1024**2,
            authorized=args.authorized,
            progress=progress,
        )
    elif command == "audit":
        result = app.maintenance.audit_files(
            args.resources, public_tables=args.public_tables, public_files=args.public_files,
            cohort=app.load_cohort(args.cohort) if args.cohort else None,
            max_bytes=args.max_mib * 1024**2, per_file_bytes=args.per_file_mib * 1024**2,
            authorized=args.authorized, refresh=args.refresh, progress=progress,
            full_collection=args.full_collection, full_contents=args.full_contents,
        )
    elif command == "members":
        result = app.maintenance.archive_members(args.record_id, key=args.file_key)
    elif command == "select":
        cohort = archive.select(
            participant=args.participant,
            require=args.require_type,
            records=args.require_resource,
            check_listings=args.check_listings,
            include_reported=not args.observed_only,
            progress=progress,
            modalities=args.modality,
            age=args.age,
            filters=[Filter(*rule) for rule in args.filter],
        )
        result = cohort.summary(include_ids=args.ids)
        if args.save:
            cohort.save(args.save)
    elif command == "show":
        result = archive.participant(
            args.participant, cohort=app.load_cohort(args.cohort) if args.cohort else None,
        )
    elif command == "export":
        columns = {}
        for resource, column in args.field:
            columns.setdefault(resource, []).append(column)
        path = archive.export_participants(
            args.destination, cohort=app.load_cohort(args.cohort) if args.cohort else None,
            measurements=args.measurements, reported_measurements=args.reported_measurements,
            resources=args.datasets, columns=columns,
            zero_for_unknown=args.zero_for_unknown, load_public=args.load_public,
        )
        result = {"destination": str(path)}
    elif command in {"plan", "download"}:
        cohort = app.load_cohort(args.cohort)
        resources = tuple(dict.fromkeys(args.resources))
        features = set(args.features_only)
        if not features <= set(resources):
            raise ValueError(
                "Every --features-only resource must be in the requested resource list."
            )
        plans = [
            app.study.plan_download(rid, cohort=cohort, features_only=rid in features)
            for rid in resources
        ]
        result = []
        for request in plans:
            entry = app.study.download_sizes(request).summary() if command == "plan" else request.summary()
            if command == "plan" and args.include_files:
                entry["paths"] = [file.path for file in request.files]
            if command == "plan" and (args.destination or args.probe_sizes):
                root = args.destination or app.settings.data_dir / "downloads"
                space = entry["space"] = app.study.estimate_download(
                    request, root / request.record_id, probe_sizes=args.probe_sizes
                )
                entry.update(known_bytes=space["known_source_bytes"], unknown_sizes=space["unknown_source_files"])
            if command == "download":
                path = app.study.transfer(
                    request,
                    args.destination / request.record_id,
                    authorized=args.authorized,
                    progress=progress,
                    remember=True,
                )
                entry["destination"] = str(path)
            result.append(entry)
    else:
        result = archive.initialize(progress=progress)
    print(json.dumps(result, indent=2))
    if command == "update" and any(
        "last_error" in row and (not targets or row["record_id"] in targets)
        for row in result["coverage"]
    ):
        return 2
    if command == "audit" and any(row["status"] in {"failed", "unavailable"} for row in result["results"]):
        return 2
    return 0
