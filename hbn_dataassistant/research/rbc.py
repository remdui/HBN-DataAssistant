"""Read RBC's precomputed FreeSurfer tables without downloading whole outputs.

The regional table format is documented by PennLINC/freesurfer_tabulate.
Preserve the atlas, hemisphere, session and original whole-brain field names.
"""

from collections import defaultdict
import math
from pathlib import Path

from ..core.files import readable_input_file
from ..core.identity import entities, path_identity
from .tables import Table, read_table

REGIONAL = {"GrayVol": "volume_mm3", "SurfArea": "area_mm2", "ThickAvg": "thickness_mm"}
OPTIONAL_REGIONAL = (
    "NumVert", "ThickStd", "MeanCurv", "GausCurv", "FoldInd", "CurvInd",
    "Mean_wgpct", "StdDev_wgpct", "Min_wgpct", "Max_wgpct", "Range_wgpct", "SNR_wgpct",
    "Mean_piallgi", "StdDev_piallgi", "Min_piallgi", "Max_piallgi", "Range_piallgi",
)
REGIONAL_STATS_SUFFIX = "_regionsurfacestats.tsv"
WHOLE_BRAIN_SUFFIX = "_brainmeasures.tsv"
TABLE_SUFFIXES = (REGIONAL_STATS_SUFFIX, WHOLE_BRAIN_SUFFIX)
DOWNLOAD_SUFFIXES = (
    *TABLE_SUFFIXES,
    *(suffix.removesuffix(".tsv") + ".json" for suffix in TABLE_SUFFIXES),
)


def offers_precomputed_tables(record: dict) -> bool:
    """Offer the RBC table filter for collections documented to contain statistics."""
    return record["provider"] == "rbc" and "freesurfer_stats" in record.get("data_type_ids", ())


def _regional(row):
    """Keep atlas and hemisphere in each measurement name to distinguish regions."""
    fields = ("atlas", "hemisphere", "StructName")
    if not all(row.get(field) for field in fields):
        raise ValueError("Missing atlas, hemisphere or region in RBC table")
    if row["hemisphere"] not in ("lh", "rh"):
        raise ValueError("Unexpected RBC hemisphere")
    label = ".".join(row[field] for field in fields)
    result = {f"{label}.{name}": _number(row[key]) for key, name in REGIONAL.items()}
    for key in OPTIONAL_REGIONAL:
        if (number := _number(row.get(key))) is not None:
            result[f"{label}.{key}"] = number
    return result


def _number(value):
    """Keep finite measurements, including true zero values."""
    number = float(value) if value is not None else None
    return number if number is not None and math.isfinite(number) else None


def _scan_key(relative, session):
    """Use the source filename to keep repeated runs in the same folder distinct."""
    path = Path(relative)
    suffix = REGIONAL_STATS_SUFFIX if path.name.endswith(REGIONAL_STATS_SUFFIX) else WHOLE_BRAIN_SUFFIX
    if not session and (label := entities(relative).get("ses")):
        session = f"ses-{label}"
    return str(path.parent), path.name.removesuffix(suffix), session or ""


def read_rbc(root, missing_codes=(), cancelled=lambda: False, *, participant_id=None):
    """One row per participant/output/session; repeated outputs remain distinct."""
    root = Path(root)
    paths = [root] if root.is_file() else sorted(root.rglob("*.tsv"))
    groups, hashes = defaultdict(dict), {}
    unlinked_files = 0
    for path in paths:
        if cancelled():
            raise InterruptedError("RBC table reading cancelled")
        if not path.name.endswith(TABLE_SUFFIXES):
            continue
        if not readable_input_file(root.parent if root.is_file() else root, path):
            continue
        relative = path.name if root.is_file() else path.relative_to(root).as_posix()
        pid_from_path = path_identity(relative)
        if participant_id is not None and pid_from_path != participant_id:
            continue
        if pid_from_path is None:
            if root.is_file():
                raise ValueError(f"{path.name}: no HBN participant ID in the filename.")
            unlinked_files += 1
            continue
        table = read_table(path, "subject_id", ("NaN", "n/a", *missing_codes), cancelled=cancelled)
        required = {"session_id"}
        regional = path.name.endswith(REGIONAL_STATS_SUFFIX)
        if regional:
            required.update(("atlas", "hemisphere", "StructName", *REGIONAL))
        if not required <= set(table.columns):
            raise ValueError(f"Unrecognized RBC table format: {path.name}")
        hashes[relative] = table.provenance["sha256"]
        for row in table.rows:
            pid = row["participant_id"]
            if pid_from_path != pid:
                raise ValueError(f"RBC filename and table identifier disagree: {path.name}")
            key = (pid, *_scan_key(relative, row["session_id"]))
            features = (
                _regional(row)
                if regional
                else {
                    "brain." + name: row[name]
                    for name in table.columns
                    if name not in ("participant_id", "session_id")
                }
            )
            if groups[key].keys() & features.keys():
                raise ValueError(
                    f"Repeated RBC measure in {path.name}; select a single output revision"
                )
            groups[key].update(features)
    if not groups and participant_id is None:
        raise ValueError("No supported RBC FreeSurfer tables found")
    columns = sorted({name for row in groups.values() for name in row})
    rows = tuple(
        {"participant_id": pid, "output_id": output, "scan_label": scan,
         "session_id": session or None, **features}
        for (pid, output, scan, session), features in sorted(groups.items())
    )
    provenance = {"source_sha256": hashes}
    if unlinked_files:
        provenance["files_without_hbn_id"] = unlinked_files
    return Table(("participant_id", "output_id", "session_id", "scan_label", *columns), rows, provenance)
