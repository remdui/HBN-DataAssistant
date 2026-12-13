"""Command-line access to the local research workspace."""

from dataclasses import asdict
import json
from pathlib import Path
import sys


def add_parser(commands):
    """Add workspace commands for input registration, downloads, selection, and export."""
    from ..research.output_formats import FORMATS
    from ..research.tables import TABLE_DELIMITERS, TEXT_ENCODINGS

    parser = commands.add_parser("workspace", help="Acquire, filter and export research data")
    sub = parser.add_subparsers(dest="workspace_command", required=True)
    sub.add_parser("list", help="List registered local inputs")
    register = sub.add_parser("add", help="Register a local file or directory")
    register.add_argument("name")
    register.add_argument("record_id")
    register.add_argument("path", type=Path)
    register.add_argument("--kind", required=True, choices=("table", "files", "freesurfer", "rbc", "bids_events"))
    register.add_argument("--version", required=True)
    register.add_argument("--id-column", default="")
    register.add_argument("--missing", action="append", default=[])
    register.add_argument("--encoding", choices=TEXT_ENCODINGS, default="auto")
    register.add_argument("--delimiter", choices=TABLE_DELIMITERS, default="auto")
    register.add_argument(
        "--authorized",
        action="store_true",
        required=True,
        help="Confirm authorization to use this local data",
    )
    edit = sub.add_parser("edit-table", help="Change how a registered participant table is read")
    edit.add_argument("name")
    edit.add_argument("--version")
    edit.add_argument("--id-column")
    edit.add_argument("--encoding", choices=TEXT_ENCODINGS)
    edit.add_argument("--delimiter", choices=TABLE_DELIMITERS)
    missing = edit.add_mutually_exclusive_group()
    missing.add_argument("--missing", action="append", help="Replace the missing codes; repeat")
    missing.add_argument("--clear-missing", action="store_true")
    remove = sub.add_parser("remove", help="Unregister an input without deleting data")
    remove.add_argument("name")
    for command in ("select", "export", "save-plan"):
        selection = sub.add_parser(
            command, help="Filter participants and optionally export their data"
        )
        selection.add_argument(
            "--input", action="append", help="Use only these registered inputs; repeat"
        )
        selection.add_argument(
            "--require", action="append", default=[], help="Require membership in input; repeat"
        )
        selection.add_argument(
            "--require-type",
            action="append",
            default=[],
            help="Require recognized local data type; repeat",
        )
        selection.add_argument(
            "--filter",
            nargs=4,
            action="append",
            default=[],
            metavar=("INPUT", "COLUMN", "OPERATOR", "VALUE"),
        )
        selection.add_argument("--cohort", type=Path, help="Limit to a saved participant cohort")
        selection.add_argument(
            "--numeric", nargs=2, action="append", default=[], metavar=("INPUT", "COLUMN"),
            help="Convert a measurement column to numeric values; repeat",
        )
        selection.add_argument(
            "--prepare", type=Path, action="append", default=[],
            help="Apply a JSON list of recoding or numeric preparation steps; repeat",
        )
        if command == "select":
            selection.add_argument("--ids", action="store_true")
        else:
            selection.add_argument("destination", type=Path)
            selection.add_argument("--merge", action="store_true")
            selection.add_argument("--matching-rows", action="store_true",
                                   help="Keep only assessment rows passing their table filters")
            selection.add_argument("--join-key", nargs=2, action="append", default=[],
                                   metavar=("INPUT", "COLUMN"), help="Match a field such as visit across tables")
            selection.add_argument("--primary-table", metavar="INPUT",
                                   help="Keep one row per observation in this input")
            selection.add_argument("--attach-by-participant", metavar="INPUT", action="append", default=[],
                                   help="Attach a table with one row per participant; repeat")
            selection.add_argument(
                "--attach-key", nargs=3, action="append", default=[],
                metavar=("INPUT", "PRIMARY_COLUMN", "INPUT_COLUMN"),
                help="Match participant ID plus this pair of fields; repeat for more fields or inputs",
            )
            selection.add_argument("--tables-only", action="store_true")
            selection.add_argument("--table-format", choices=FORMATS, default="csv")
            selection.add_argument("--container", choices=("folder", "zip"), default="folder")
            selection.add_argument("--file-layout", choices=("participant", "source"), default="participant")
            selection.add_argument(
                "--column", nargs=2, action="append", default=[], metavar=("INPUT", "COLUMN")
            )
            selection.add_argument("--model-split", action="store_true", help="Export training, tuning, and test assignments by participant")
            selection.add_argument("--tune-percent", type=int, help="Percentage for tuning, or 0 to skip")
            selection.add_argument("--test-percent", type=int, help="Percentage for testing when no group is held out")
            selection.add_argument("--split-seed", type=int, help="Seed for the participant split")
            selection.add_argument("--reuse-split", help="Keep assignments from an earlier participant split CSV or TSV")
            selection.add_argument(
                "--holdout", nargs=3, metavar=("INPUT", "COLUMN", "VALUE"),
                help="Use one recorded group, such as a scanner site, as the test set",
            )
            if command == "export":
                selection.add_argument("--dry-run", action="store_true", help="Show the estimated output and coverage")
    study = sub.add_parser("run", help="Run a complete study from a JSON plan")
    study.add_argument("config", type=Path)
    study.add_argument("--output", type=Path, help="Use a new output file or directory")
    study.add_argument(
        "--authorized", action="store_true", help="Confirm use of data in the study plan"
    )
    estimate = sub.add_parser(
        "estimate", help="Estimate download and dataset disk space from a JSON plan"
    )
    estimate.add_argument("config", type=Path)
    estimate.add_argument("--output", type=Path, help="Estimate space at a new destination")
    estimate.add_argument(
        "--probe-sizes",
        action="store_true",
        help="Check a bounded number of missing sizes with provider headers",
    )
    download = sub.add_parser("download", help="Download a file or selected participants’ archives")
    download.add_argument("record_id")
    download.add_argument("destination", type=Path)
    download.add_argument(
        "--participant",
        action="append",
        help="Select an HBN participant from a NITRC release; repeat",
    )
    download.add_argument(
        "--cohort", type=Path, help="Saved participant cohort for a collection or release"
    )
    download.add_argument(
        "--full-collection", action="store_true", help="Use the selected file types for all participants"
    )
    download.add_argument(
        "--repository-files-only", action="store_true",
        help="With --full-collection, include the listed repository files and leave linked datasets separate",
    )
    download.add_argument(
        "--table", action="store_true", help="Download a directly listed CSV or TSV"
    )
    download.add_argument(
        "--features-only",
        action="store_true",
        help="Only precomputed RBC FreeSurfer tables and their metadata",
    )
    download.add_argument("--events-only", action="store_true", help="Download BIDS task events and their JSON definitions")
    download.add_argument(
        "--suffix",
        action="append",
        default=[],
        help="Only paths with these suffixes; do not use for incomplete raw recordings",
    )
    download.add_argument(
        "--dry-run", action="store_true", help="Report file count and known transfer size"
    )
    download.add_argument(
        "--probe-sizes", action="store_true", help="Look up sizes without downloading file contents"
    )
    download.add_argument(
        "--authorized",
        action="store_true",
        help="Confirm that the source terms permit this download",
    )
    download.add_argument("--register", action="store_true", help="Add the downloaded data to the workspace")
    download.add_argument("--include-files", action="store_true", help="List selected paths in the report")
    sub.add_parser("datasets", help="List managed downloads and exports")
    case = sub.add_parser("participant-case", help="Review or export one participant's local case")
    case.add_argument("participant_id")
    case.add_argument("--cohort", type=Path, help="Reuse a saved cohort's source snapshots")
    case.add_argument("--output", type=Path, help="Write the case tables and file inventory to this ZIP")
    delete = sub.add_parser("delete-dataset", help="Delete only files in a recorded download or export")
    delete.add_argument("path", type=Path)
    delete.add_argument("--yes", action="store_true", required=True, help="Confirm removal at this path")
    listing = sub.add_parser(
        "list-release",
        help="List participants in a NITRC release",
        description=(
            "Use a saved NITRC session or set HBN_NITRC_USERNAME and HBN_NITRC_PASSWORD. "
            "Use --ids to include participant IDs."
        ),
    )
    listing.add_argument("record_id")
    listing.add_argument("--ids", action="store_true", help="Include participant IDs")


def run(app, args):
    """Dispatch a workspace command using the same research services as the desktop."""
    from ..research import Input

    workspace = app.workspace
    command = args.workspace_command
    if command == "participant-case":
        cohort = app.load_cohort(args.cohort) if args.cohort else None
        case = app.study.inspect_participant(args.participant_id, cohort=cohort)
        result = case.summary()
        if args.output:
            result["output"] = str(app.study.export_participant(case, args.output))
        print(json.dumps(result, indent=2))
    elif command == "list":
        print(json.dumps([asdict(item) for item in workspace.inputs()], indent=2))
    elif command == "add":
        workspace.register(
            Input(
                args.name,
                args.record_id,
                str(args.path),
                args.kind,
                args.version,
                args.id_column,
                tuple(args.missing),
                encoding=args.encoding,
                delimiter=args.delimiter,
            )
        )
    elif command == "remove":
        workspace.remove(args.name)
    elif command == "edit-table":
        from dataclasses import replace

        item = next((item for item in workspace.inputs() if item.name == args.name), None)
        if item is None:
            raise KeyError(args.name)
        changes = {
            name: getattr(args, name)
            for name in ("id_column", "version", "encoding", "delimiter")
            if getattr(args, name) is not None
        }
        if args.missing or args.clear_missing:
            changes["missing_codes"] = tuple(args.missing or ())
        if not changes:
            raise ValueError("Provide the table setting to change.")
        updated = replace(item, **changes)
        workspace.update_table(updated)
        print(json.dumps(asdict(updated), indent=2))
    elif command == "datasets":
        print(json.dumps(app.datasets.entries(), indent=2))
    elif command == "delete-dataset":
        removed = app.datasets.delete(args.path)
        print(json.dumps({"removed_files": len(removed)}, indent=2))
    elif command == "download":
        return download(app, args)
    elif command == "list-release":
        ids = app.study.release_participants(args.record_id)
        print(
            json.dumps({"participants": len(ids), **({"ids": ids} if args.ids else {})}, indent=2)
        )
    elif command == "run":
        result = app.study.run_file(args.config, destination=args.output, authorized=args.authorized, progress=_progress)
        print(json.dumps(result, indent=2))
    elif command == "estimate":
        print(
            json.dumps(app.study.estimate_file(
                args.config, destination=args.output, probe_sizes=args.probe_sizes,
            ), indent=2)
        )
    else:
        _select_or_export(app, args)

    return 0


def _progress(message):
    """Keep feedback out of the command's machine-readable output."""
    print(message, file=sys.stderr)


def _select_or_export(app, args):
    """Prepare a study selection for the standalone select and export commands."""
    from ..core.catalog.load import read_json
    from ..research import Filter

    study = app.study
    steps = []
    for path in args.prepare:
        plan = read_json(path)
        if not isinstance(plan, list):
            raise ValueError(f"{path.name}: provide a list of preparation steps.")
        steps.extend(plan)
    steps.extend(
        {"operation": "numeric_columns", "input": name, "columns": columns}
        for name, columns in _group_columns(args.numeric).items()
    )
    data = study.prepare(names=args.input, preprocessing=steps, progress=_progress)
    cohort = app.load_cohort(args.cohort) if args.cohort else None
    selection = study.select(
        data,
        cohort=cohort,
        require=args.require,
        require_types=args.require_type,
        filters=[Filter(*rule) for rule in args.filter],
    )
    if args.workspace_command == "select":
        print(json.dumps(selection.summary(include_ids=args.ids), indent=2))
        return
    keys = _group_columns(args.join_key) or None
    options = dict(
        merge=args.merge or bool(keys), join_keys=keys, matching_rows=args.matching_rows,
        anchor_join=_anchor_options(args),
        copy_files=not args.tables_only, columns=_group_columns(args.column),
        table_format=args.table_format, container=args.container, file_layout=args.file_layout,
    )
    if model_split := _model_split_options(args):
        options["model_split"] = model_split
    elif args.model_split:
        options["model_split"] = {}
    if args.workspace_command == "save-plan":
        print(study.save_plan(selection, args.destination, **options))
    elif args.dry_run:
        print(json.dumps(study.estimate_export(selection, args.destination, **options), indent=2))
    else:
        print(study.save(selection, args.destination, progress=_progress, **options))


def _group_columns(pairs):
    """Keep arguments in order for column selection and observation keys."""
    grouped = {}
    for name, column in pairs:
        grouped.setdefault(name, []).append(column)
    return grouped


def _anchor_options(args):
    """Translate repeated attachment options into the saved join configuration."""
    if not args.primary_table:
        if args.attach_by_participant or args.attach_key:
            raise ValueError("Choose --primary-table before attaching other inputs.")
        return None
    sources = {}
    for name in args.attach_by_participant:
        if name in sources:
            raise ValueError(f"{name}: specify --attach-by-participant once.")
        sources[name] = {}
    for name, anchor_field, field in args.attach_key:
        if name in args.attach_by_participant:
            raise ValueError(f"{name}: choose either --attach-by-participant or --attach-key.")
        pairs = sources.setdefault(name, {})
        if anchor_field in pairs:
            raise ValueError(f"{name}: match {anchor_field} once.")
        pairs[anchor_field] = field
    return {"anchor": args.primary_table, "keys": sources}


def _model_split_options(args):
    """Translate explicitly chosen flags into the shared split settings."""
    settings = {
        name: value
        for name, value in (("tune_percent", args.tune_percent), ("test_percent", args.test_percent),
                            ("seed", args.split_seed))
        if value is not None
    }
    if args.holdout:
        settings["holdout"] = dict(zip(("input", "column", "value"), args.holdout))
    if args.reuse_split:
        settings["assignment_file"] = args.reuse_split
    return settings


def download(app, args):
    """Print a download plan and transfer files only for a confirmed download."""
    study = app.study
    request = study.plan_download(
        args.record_id,
        cohort_path=args.cohort,
        table_only=args.table,
        features_only=args.features_only,
        events_only=args.events_only,
        suffixes=args.suffix,
        participant_ids=args.participant,
        full_collection=args.full_collection,
        repository_files_only=args.repository_files_only,
    )
    summary = request.summary()
    if args.include_files:
        summary["paths"] = [item.path for item in request.files]
    if args.dry_run or args.probe_sizes:
        space = summary["space"] = study.estimate_download(request, args.destination, probe_sizes=args.probe_sizes)
        summary.update(known_bytes=space["known_source_bytes"], unknown_sizes=space["unknown_source_files"])
    if not args.dry_run:
        path = study.transfer(
            request, args.destination, authorized=args.authorized, progress=_progress, remember=True,
        )
        summary["destination"] = str(path)
        if args.register:
            item = study.register_download(request, path)
            if item is None:
                _progress("Download complete. Register this file explicitly if it has a participant table.")
            summary["input"] = item.name if item else None
    print(json.dumps(summary, indent=2))
    return 0
