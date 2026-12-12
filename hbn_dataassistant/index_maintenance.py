"""Collect public participant metadata once and prepare an offline release.

Collection reads listings and small metadata tables. The bundle step requires
source-specific review.
"""

import argparse
from collections import Counter
import json
from pathlib import Path
import sys

from .api import Application
from .core.files import atomic_json
from .core.observations import CheckResult, Observation
from .core.source_plan import partition_listing, s3_groups
from .core.source_policy import public_manifest_records
from .participants import distribution


def coverage_gaps(status):
    """Report incomplete supported manifest scans, not absence of data."""
    gaps = []
    for row in status["coverage"]:
        if row.get("target") and row["status"] not in ("indexed", "restricted"):
            gaps.append(row)
        elif row.get("latest_check_error") or row["status"] == "public_table_failed":
            gaps.append(row)
    return gaps


def collect_s3_group(app, target, group, stored, checks, refresh):
    """Use one recursive listing for overlapping prefixes and reuse valid cached results."""
    keys = [record["id"] + ":files" for record in group]
    key = target + ":files"
    old = stored.get(key)
    if not refresh and all(
        k in stored
        and not checks.get(k, {}).get("error")
        and stored[k]["metadata"].get("listing") == "partitioned_recursive"
        and stored[k]["metadata"].get("enumerated_prefix") == app.catalog.get(target)["url"]
        for k in keys
    ):
        return None
    if (
        not refresh
        and old
        and not checks.get(key, {}).get("error")
        and old["metadata"].get("listing") == "recursive"
    ):
        print(f"{target}: partitioning stored recursive listing", file=sys.stderr)
        generated = {
            "file_id",
            "record_id",
            "version_or_snapshot",
            "discovered_at",
            "status",
            "dua_required",
            "commercial_use",
        }
        files = [
            {k: v for k, v in row.items() if k not in generated}
            for row in app.repository.files(key)
        ]
        report = CheckResult(
            app.repository.active,
            app.catalog.fingerprint,
            [Observation(key, "s3", target, old["source"], old["metadata"], files)],
            checked_at=old["observed_at"],
        )
    else:
        print(f"{target}: checking once for {len(group)} nested collections", file=sys.stderr)
        report = app.check_updates(
            targets=[target], inventory=True, progress=lambda label: print(label, file=sys.stderr)
        )
    if not report.errors:
        report.observations = partition_listing(report.observations[0], group)
    return report


def collect(app, output, *, refresh=False, metadata_config=None):
    """Commit each successful listing separately so an interrupted run resumes."""
    records = public_manifest_records(app.catalog)
    groups = s3_groups(records)
    roots = set(groups)
    targets = [r["id"] for r in records if r["id"] in roots or r["route"] != "s3_prefix"]
    targets += [r["id"] for r in records if r["route"] == "s3_prefix" and r["id"] not in roots]
    stored = {r["target"]: r for r in app.repository.observations()}
    checks = {r["target"]: r for r in app.repository.status()}
    errors, completed = {}, set()
    for number, target in enumerate(targets, 1):
        if target in completed:
            continue
        key = target + ":files"
        group = groups.get(target, ())
        if len(group) > 1:
            report = collect_s3_group(app, target, group, stored, checks, refresh)
            if report is None:
                completed.update(r["id"] for r in group)
                print(f"[{number}/{len(targets)}] {target}: cached partition", file=sys.stderr)
                continue
            if not report.errors:
                completed.update(r["id"] for r in group)
        else:
            if not refresh and key in stored and not checks.get(key, {}).get("error"):
                print(f"[{number}/{len(targets)}] {target}: cached", file=sys.stderr)
                continue
            print(f"[{number}/{len(targets)}] {target}: checking", file=sys.stderr)
            report = app.check_updates(
                targets=[target],
                inventory=True,
                progress=lambda label: print(label, file=sys.stderr),
            )
        app.synchronize(report)
        errors.update(report.errors)
        if report.errors:
            print(report.errors, file=sys.stderr)
    specifications = (
        json.loads(metadata_config.read_text(encoding="utf-8")) if metadata_config else ()
    )
    index = app.participants
    index.build(
        participant_tables=True,
        metadata_tables=specifications,
        progress=lambda label: print(f"Indexing {label}", file=sys.stderr),
    )
    status = index.status()[0]
    output.mkdir(parents=True, exist_ok=True)
    index.select().export_availability(output / "availability.csv")
    atomic_json(
        output / "coverage.json",
        {
            "status": status,
            "discovery_errors": errors,
            "supported_manifest_targets": targets,
            "coverage_gaps": coverage_gaps(status),
        },
    )
    atomic_json(output / "sources.json", index.sources())
    # Never overwrite a maintainer's completed review. This fresh template is
    # always tied to the exact source observations in the candidate.
    atomic_json(output / "review-template.json", distribution.review_template(index))
    print(
        json.dumps(
            {
                "snapshot": status["snapshot"],
                "participants": status["participants"],
                "files": status["files"],
                "sources": status["sources"],
                "coverage": dict(Counter(r["status"] for r in status["coverage"])),
                "discovery_errors": errors,
                "output": str(output),
            },
            indent=2,
        )
    )
    return 2 if errors or coverage_gaps(status) else 0


def bundle(app, approvals, *, allow_partial=False):
    """Export only a reviewed snapshot; do not silently publish partial scans."""
    index = app.participants
    status = index.status()
    if not status:
        raise ValueError("No participant index. Run collect first.")
    if coverage_gaps(status[0]) and not allow_partial:
        raise ValueError(
            "Supported-source coverage is incomplete. Inspect coverage.json; use --allow-partial only for an explicitly documented partial release."
        )
    if not status[0]["catalog_is_current"] and not allow_partial:
        raise ValueError(
            "The candidate was built from a different catalog snapshot. Run collect again."
        )
    destination = distribution.BUNDLED_INDEX
    manifest = distribution.export_index(
        index, destination, json.loads(approvals.read_text(encoding="utf-8"))
    )
    print(f"Reviewed index ready to package: {manifest}")
    return 0


def main(argv=None):
    """Run the collection or bundle command from a checkout or installed package."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--developer-mode", action="store_true", help="Enable archive maintenance")
    parser.add_argument("--runtime-dir", type=Path, help="Settings and database location")
    sub = parser.add_subparsers(dest="command", required=True)
    scan = sub.add_parser(
        "collect", help="Collect supported public manifests and generate a local candidate"
    )
    scan.add_argument("--refresh", action="store_true", help="Recheck already cached sources")
    scan.add_argument(
        "--metadata-config",
        type=Path,
        help="Verified mapping for additional public metadata tables",
    )
    scan.add_argument("--output", type=Path, help="Default: runtime/participant-index")
    package = sub.add_parser(
        "bundle", help="Bundle the reviewed public index into the Python package"
    )
    package.add_argument("--approvals", required=True, type=Path)
    package.add_argument(
        "--allow-partial",
        action="store_true",
        help="Explicitly allow a release with documented incomplete supported coverage",
    )
    args = parser.parse_args(argv)
    if not args.developer_mode:
        parser.error("this maintenance tool requires --developer-mode")
    try:
        app = Application(runtime_dir=args.runtime_dir, developer_mode=True)
        if args.command == "collect":
            return collect(
                app,
                args.output or app.runtime_dir / "participant-index",
                refresh=args.refresh,
                metadata_config=args.metadata_config,
            )
        return bundle(app, args.approvals, allow_partial=args.allow_partial)
    except (ValueError, OSError, KeyError) as exc:
        print(f"Participant index: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
