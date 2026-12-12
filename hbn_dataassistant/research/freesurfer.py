"""Extract regional measures from existing FreeSurfer outputs, not MRI images."""

from collections import defaultdict
import hashlib
import math
from pathlib import Path, PurePosixPath
import tarfile
import zipfile

from ..core.identity import path_identity
from ..core.files import readable_input_file, safe_relative
from .tables import Table

STATS = {"aseg.stats", "lh.aparc.stats", "rh.aparc.stats"}
MAX_STATS_BYTES = 16 * 1024**2


def parse_stats(text, filename):
    """Return regional measures with units and hemisphere/atlas in column names."""
    prefix = filename.removesuffix(".stats")
    header, result = None, {}
    region_field = "StructName"
    metrics = (
        {"Volume_mm3": "volume_mm3"}
        if prefix == "aseg"
        else {"GrayVol": "volume_mm3", "SurfArea": "area_mm2", "ThickAvg": "thickness_mm"}
    )
    for line in text.splitlines():
        line = line.strip()
        if prefix == "aseg" and line.startswith("# Measure "):
            parts = [part.strip() for part in line.removeprefix("# Measure ").split(",")]
            if len(parts) == 5 and parts[4] in ("mm^3", "mm3"):
                value = float(parts[3])
                key = f"aseg.global.{parts[1]}.volume_mm3"
                if key in result or not math.isfinite(value):
                    raise ValueError(f"Duplicate or invalid FreeSurfer measure: {key}")
                result[key] = value
        elif line.startswith("# ColHeaders "):
            header = line.split()[2:]
            if region_field not in header or not metrics.keys() <= set(header):
                raise ValueError(f"Unexpected FreeSurfer columns in {filename}")
        elif line and not line.startswith("#"):
            if header is None or len(line.split()) != len(header):
                raise ValueError(f"Invalid FreeSurfer data row in {filename}")
            row = dict(zip(header, line.split()))
            for field, unit in metrics.items():
                key = f"{prefix}.{row[region_field]}.{unit}"
                value = float(row[field])
                if key in result or not math.isfinite(value):
                    raise ValueError(f"Duplicate or invalid FreeSurfer measure: {key}")
                result[key] = value
    if not any(not key.startswith("aseg.global.") for key in result):
        raise ValueError(f"No regional measurements in {filename}")
    return result


def _read(stream):
    """Read a FreeSurfer statistics member within the configured size limit."""
    value = stream.read(MAX_STATS_BYTES + 1)
    if len(value) > MAX_STATS_BYTES:
        raise ValueError("FreeSurfer statistics file exceeds size limit")
    return value.decode("utf-8")


def _archive(path, relative):
    """Read only recognized statistics members; never extract an archive."""
    if path.name.lower().endswith(".zip"):
        with zipfile.ZipFile(path) as archive:
            for member in archive.infolist():
                if member.is_dir() or PurePosixPath(member.filename).name not in STATS:
                    continue
                safe_relative(member.filename)
                with archive.open(member) as stream:
                    yield relative + "/" + member.filename, _read(stream)
    else:
        with tarfile.open(path, "r:*") as archive:
            for member in archive:
                if not member.isfile() or PurePosixPath(member.name).name not in STATS:
                    continue
                name = member.name.removeprefix("./")
                safe_relative(name)
                with archive.extractfile(member) as stream:
                    yield relative + "/" + name, _read(stream)


def _inputs(root, cancelled, participant_id=None):
    """Iterate the supported statistics files in a directory or archive."""
    paths = [root] if root.is_file() else sorted(root.rglob("*"))
    for path in paths:
        if cancelled():
            raise InterruptedError("FreeSurfer extraction cancelled")
        if not readable_input_file(root.parent if root.is_file() else root, path):
            continue
        relative = path.name if root.is_file() else path.relative_to(root).as_posix()
        owner = path_identity(root.name + "/" + relative)
        if participant_id is not None and owner is not None and owner != participant_id:
            continue
        if path.name in STATS:
            with path.open("rb") as stream:
                yield relative, _read(stream)
        elif path.name.lower().endswith((".zip", ".tar", ".tar.gz", ".tgz", ".tar.xz", ".tar.bz2")):
            yield from _archive(path, relative)


def read_freesurfer(root, cancelled=lambda: False, *, participant_id=None):
    """Keep one row per subject output directory; do not average repeated scans."""
    root = Path(root)
    groups = defaultdict(dict)
    digests = {}
    for relative, content in _inputs(root, cancelled, participant_id):
        if cancelled():
            raise InterruptedError("FreeSurfer extraction cancelled")
        pid = path_identity(root.name + "/" + relative)
        if not pid:
            raise ValueError(f"Unresolved participant in FreeSurfer path: {relative}")
        if participant_id is not None and pid != participant_id:
            continue
        digests[relative] = hashlib.sha256(content.encode("utf-8")).hexdigest()
        path = PurePosixPath(relative)
        output = str(path.parent.parent if path.parent.name == "stats" else path.parent)
        row = groups[(pid, output)]
        features = parse_stats(content, path.name)
        if row.keys() & features.keys():
            raise ValueError(f"Duplicate FreeSurfer measurements in {output}")
        row.update(features)
    if not groups and participant_id is None:
        raise ValueError("No supported FreeSurfer statistics files found")
    columns = sorted({key for row in groups.values() for key in row})
    return Table(
        ("participant_id", "output_id", *columns),
        tuple(
            {"participant_id": pid, "output_id": output, **features}
            for (pid, output), features in sorted(groups.items())
        ),
        {"stats_sha256": digests},
    )
