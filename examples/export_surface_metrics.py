"""Export an HBN FreeSurfer sample as one CSV row per scan and atlas region."""

import argparse
from collections import Counter, defaultdict
from dataclasses import replace
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from hbn_dataassistant.api import Application, Input
from hbn_dataassistant.core.files import atomic_json
from hbn_dataassistant.research.export_package import ExportPackage
from hbn_dataassistant.research.rbc import OPTIONAL_REGIONAL, REGIONAL, REGIONAL_STATS_SUFFIX


DEMOGRAPHICS = "rbc_participants"
FREESURFER = "rbc_freesurfer"
METRICS = (*REGIONAL.values(), *OPTIONAL_REGIONAL)
REGION_LABEL = re.compile(r"(.+?)\.(lh|rh)\.(.+)")
CSV_FIELDS = (
    "participant_id", "scan_number", "age", "sex", "acquisition_site",
    "session_id", "scan_label", "atlas", "hemisphere", "region",
    *METRICS,
)


def _session(row):
    """Compare BIDS session labels with or without the ses- prefix."""
    return (row.get("session_id") or "").removeprefix("ses-")


def _site(session):
    """Read the acquisition site from RBC's imaging session label."""
    match = re.fullmatch(r"HBNsite([A-Za-z0-9]+)", session)
    return match[1] if match else None


def _group_by_participant(table):
    result = defaultdict(list)
    for row in table.rows:
        result[row["participant_id"]].append(row)
    return result


def _sample(cohort, demographics, count):
    """Prefer one participant per documented MRI site before taking another."""
    first_at_site, candidates = {}, []
    for participant in cohort.participant_ids:
        matches = demographics.get(participant, ())
        if len(matches) == 1 and (site := _site(_session(matches[0]))):
            if matches[0].get("age") and matches[0].get("sex"):
                first_at_site.setdefault(site, participant)
                candidates.append(participant)
    chosen = tuple(dict.fromkeys((*first_at_site.values(), *candidates)))[:count]
    if not chosen:
        raise ValueError("The selection had no participants with usable RBC demographics and imaging sites.")
    return replace(cohort, participant_ids=tuple(sorted(chosen)))


def _scan_context(scans, demographics):
    """Match metadata by session and use participant-only matches for unambiguous single scans."""
    for number, scan in enumerate(scans, 1):
        session = _session(scan)
        matches = [row for row in demographics if _session(row) == session] if session else []
        if not session and len(scans) == len(demographics) == 1:
            matches = demographics
        match = matches[0] if len(matches) == 1 else {}
        session = session or _session(match)
        yield {
            "participant_id": scan["participant_id"], "scan_number": number,
            "age": match.get("age"), "sex": match.get("sex"),
            "session_id": session or None, "scan_label": scan["scan_label"],
            "acquisition_site": _site(session),
        }


def _regional_rows(scans, demographics):
    """Put all measured atlas regions on separate rows for easy import into analysis tools."""
    for participant, group in scans.items():
        for scan, context in zip(group, _scan_context(group, demographics[participant])):
            regions = {}
            for name, value in scan.items():
                label, _, measure = name.rpartition(".")
                if measure not in METRICS:
                    continue
                region = REGION_LABEL.fullmatch(label)
                if region is None:
                    raise ValueError(f"Unrecognized surface region label: {label}")
                regions.setdefault(region.groups(), {})[measure] = value
            for (atlas, hemisphere, region), values in sorted(regions.items()):
                yield {**context, "atlas": atlas, "hemisphere": hemisphere, "region": region, **values}


def export_sample(app, destination, *, limit, max_mib, cohort_path=None, authorized=False):
    """Download only checked tables, export the sample, and remove temporary inputs."""
    if authorized is not True:
        raise ValueError("Review RBC's data use terms and pass --authorized.")
    if limit < 1 or max_mib < 1:
        raise ValueError("Choose a positive participant limit and download budget.")
    destination = Path(destination).expanduser().resolve()
    if destination.exists():
        raise FileExistsError(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    study = app.study
    with TemporaryDirectory(prefix=".hbn-surface-", dir=destination.parent) as scratch:
        root = Path(scratch)
        metadata = study.plan_download(DEMOGRAPHICS, table_only=True)
        budget = max_mib * 1024**2
        if metadata.summary()["known_bytes"] > budget:
            raise ValueError("The RBC metadata table exceeds the download budget.")
        study.transfer(metadata, root / "metadata", authorized=True)
        demo_input = Input(
            "demographics", DEMOGRAPHICS, str(root / "metadata" / metadata.files[0].path),
            "table", metadata.version, "participant_id", ("n/a", "NaN"),
        )
        demo = study.prepare(inputs=[demo_input]).tables[demo_input.name]
        demographics = _group_by_participant(demo)
        cohort = app.load_cohort(cohort_path) if cohort_path else app.archive.select(
            records=[FREESURFER], check_listings=True
        )
        cohort = _sample(cohort, demographics, limit) if not cohort_path else replace(
            cohort, participant_ids=cohort.participant_ids[:limit]
        )
        regional = study.plan_download(FREESURFER, cohort=cohort, suffixes=[REGIONAL_STATS_SUFFIX])
        estimate = study.estimate_download(regional, root / "regions", probe_sizes=True)
        transfer_bytes = estimate["known_download_bytes"] + metadata.summary()["known_bytes"]
        if estimate["unknown_download_files"] or transfer_bytes > budget:
            raise ValueError("The sample exceeds the byte limit or has unknown sizes. Use a smaller --limit.")
        study.transfer(regional, root / "regions", authorized=True)
        rbc_input = Input("surface", FREESURFER, str(root / "regions"), "rbc", regional.version)
        table = study.prepare(inputs=[rbc_input]).tables[rbc_input.name]
        scans = _group_by_participant(table)
        rows = list(_regional_rows(scans, demographics))
        counts = Counter(row["acquisition_site"] for row in rows)
        with ExportPackage(destination, "folder", lambda: False) as package:
            package.table("surface_metrics.csv", CSV_FIELDS, rows)
            atomic_json(package.output / "provenance.json", {
                "surface_revision": regional.version,
                "demographics_revision": metadata.version,
                "surface_sources": table.provenance,
                "demographics_source": demo.provenance,
                "participants": len(scans), "scans": len(table.rows), "rows": len(rows),
                "atlas_count": len({row["atlas"] for row in rows}),
                "regional_rows_by_site": dict(sorted((site or "unknown", count) for site, count in counts.items())),
                "age": "RBC age in years at scan/intake, as reported by RBC.",
                "sex": "RBC self-reported sex.",
                "acquisition_site": "RBC HBN imaging session site code.",
                "scan_number": "Within-participant ordering of exported source labels.",
                "alignment": "Matched by participant and session when possible, or by participant for one scan and one metadata row.",
                "qc": "No additional QC exclusions applied.",
                "known_transfer_bytes": transfer_bytes,
            })
            package.publish()
    return destination / "surface_metrics.csv"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path, help="New folder for the CSV and its source details")
    parser.add_argument("--cohort", type=Path, help="Use a saved HBN cohort")
    parser.add_argument("--limit", type=int, default=4, choices=range(1, 25), metavar="N")
    parser.add_argument("--max-mib", type=int, default=24)
    parser.add_argument("--authorized", action="store_true")
    args = parser.parse_args()
    print(export_sample(
        Application(), args.destination, limit=args.limit, max_mib=args.max_mib,
        cohort_path=args.cohort, authorized=args.authorized,
    ))


if __name__ == "__main__":
    main()
