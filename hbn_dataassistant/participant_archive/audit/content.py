"""Identify formats and table fields without extracting archives or retaining values."""

from collections import Counter
import csv
import gzip
import json
from pathlib import PurePosixPath
import tarfile
import zipfile

from ...core.files import safe_relative
from ...core.identity import TOKEN, classify, normalize
from ...research.tables import identifier_column, read_table

HEADER_LIMIT = 128 * 1024
MAX_MEMBER_HEADERS = 100
MAX_TAR_BYTES = 2 * 1024**3
ARCHIVES = (".zip", ".tar", ".tar.gz", ".tgz", ".tar.xz", ".tar.bz2")
BIDS_SIDECARS = {
    "dataset_description", "participants", "events", "channels", "electrodes",
    "coordsystem", "eeg", "eyetrack", "t1w", "t2w", "bold", "dwi", "epi",
}
TABLE_NAMES = {
    "events": "Event tables", "channels": "Channel tables",
    "electrodes": "Electrode tables", "brainmeasures": "FreeSurfer whole-brain tables",
    "regionsurfacestats": "FreeSurfer regional tables",
}


def _format(name):
    lower = name.lower()
    for ending in (*ARCHIVES, ".nii.gz", ".tsv.gz", ".csv.gz"):
        if lower.endswith(ending):
            return ending
    return PurePosixPath(lower).suffix or "(no extension)"


def is_appledouble(name):
    """Recognize the resource-fork entries macOS adds alongside ZIP members."""
    path = PurePosixPath(name)
    return "__MACOSX" in path.parts and path.name.startswith("._")


def _table_fields(stream, kind):
    line = stream.readline(HEADER_LIMIT + 1)
    if not line or len(line) > HEADER_LIMIT:
        raise ValueError("Table header is empty or exceeds the header budget")
    fields = next(csv.reader([line.decode("utf-8-sig")], delimiter="\t" if kind == ".tsv" else ",", strict=True))
    if not any(fields):
        raise ValueError("Table has no named fields")
    if any(TOKEN.search(value.upper()) for value in fields):
        return []
    return [value or f"(unnamed column {i})" for i, value in enumerate(fields, 1)]


def _table_name(path, default):
    stem = PurePosixPath(path).stem.rsplit("_", 1)[-1].lower()
    return TABLE_NAMES.get(stem, default)


def _bids_fields(path):
    """Read keys from a recognized BIDS sidecar within the metadata budget."""
    stem = path.stem.lower()
    kind = stem if stem in BIDS_SIDECARS else stem.rsplit("_", 1)[-1]
    if kind not in BIDS_SIDECARS or path.stat().st_size > HEADER_LIMIT:
        return {}
    with path.open(encoding="utf-8-sig") as stream:
        payload = json.load(stream)
    if not isinstance(payload, dict):
        return {}
    keys = [key for key in payload if not TOKEN.search(key.upper())]
    return {f"BIDS {kind.replace('_', ' ')} metadata": keys} if keys else {}


class ArchiveContents:
    """Accumulate counts and bounded field lists with no individual member paths."""

    def __init__(self, allowed, cancelled, *, member_entries=None, sample_headers=False, full_contents=False):
        self.allowed = allowed
        self.cancelled = cancelled
        self.formats = Counter()
        self.measurements = Counter()
        self.fields = {}
        self.members = 0
        self._headers = 0
        self._unpacked = 0
        self.header_failures = 0
        self.header_skips = 0
        self.headerless_tables = 0
        self.resource_forks = 0
        self.complete = True
        self.member_entries = member_entries
        self.sample_headers = sample_headers
        self._sampled = set()
        self.full_contents = full_contents

    def check(self):
        if self.cancelled():
            raise InterruptedError("Inspection cancelled")

    def add(self, name, size, opener, *, read_header=True):
        """Record a safe file name and read one bounded line from delimited tables."""
        self.check()
        while name.startswith("./"):
            name = name[2:]
        safe_relative(name)
        kind = _format(name)
        self.members += 1
        self._unpacked += size
        self.formats[kind] += 1
        measurement = classify(name, self.allowed)[0]
        if measurement:
            self.measurements[measurement] += 1
        if self.member_entries is not None:
            self.member_entries.append((name, size, measurement))
        if is_appledouble(name):
            self.resource_forks += 1
        elif read_header and kind.removesuffix(".gz") in {".csv", ".tsv"}:
            self.read_header(name, kind, opener)

    def read_header(self, name, kind, opener):
        """Record one verified member header or count why it could not be read."""
        table_kind = kind.removesuffix(".gz")
        title = _table_name(name.removesuffix(".gz"), f"{table_kind[1:].upper()} tables in archive")
        if ((self.sample_headers and (title in self._sampled or len(self._sampled) >= 4))
                or (not self.full_contents and self._headers >= MAX_MEMBER_HEADERS)):
            self.header_skips += 1
            return
        self._sampled.add(title)
        self._headers += 1
        try:
            with opener() as stream:
                if kind.endswith(".gz"):
                    with gzip.GzipFile(fileobj=stream) as expanded:
                        fields = _table_fields(expanded, table_kind)
                else:
                    fields = _table_fields(stream, kind)
        except InterruptedError:
            raise
        except (ValueError, csv.Error, OSError, RuntimeError, EOFError):
            self.header_failures += 1
            return
        if fields:
            self.fields.setdefault(title, {}).update(dict.fromkeys(fields))
        else:
            self.headerless_tables += 1

    def read_zip(self, archive, *, read_headers=True):
        """Record all ordinary member names and lengths from a ZIP directory."""
        for member in archive.infolist():
            self.check()
            symlink = (member.external_attr >> 16) & 0o170000 == 0o120000
            if not member.is_dir() and not symlink:
                self.add(member.filename, member.file_size, lambda: archive.open(member), read_header=read_headers)

    def report(self):
        return {
            "members": self.members,
            "unpacked_bytes": self._unpacked,
            "formats": dict(self.formats),
            "measurements": dict(self.measurements),
            "fields": {name: list(fields) for name, fields in self.fields.items()},
            "headers_read": self._headers - self.header_failures - self.headerless_tables,
            "header_failures": self.header_failures,
            "headers_skipped": self.header_skips,
            "headerless_tables": self.headerless_tables,
            "resource_forks": self.resource_forks,
            "member_scan_complete": self.complete,
        }


def _inspect_members(path, kind, report):
    if kind == ".zip":
        with zipfile.ZipFile(path) as archive:
            report.read_zip(archive)
    else:
        expanded = 0
        with tarfile.open(path, "r|*") as archive:
            for member in archive:
                report.check()
                expanded += member.size + 512
                if expanded > MAX_TAR_BYTES and not report.full_contents:
                    report.complete = False
                    break
                if member.isfile():
                    report.add(member.name, member.size, lambda: archive.extractfile(member))


def inspect_contents(path, allowed, cancelled, *, member_entries=None, full_contents=False):
    """Inspect one temporary file and return format evidence suitable for the catalog."""
    kind = _format(path.name)
    if kind in ARCHIVES:
        report = ArchiveContents(allowed, cancelled, member_entries=member_entries, full_contents=full_contents)
        _inspect_members(path, kind, report)
        return {"format": kind, **report.report()}
    if kind in {".csv", ".tsv"}:
        with path.open("rb") as stream:
            fields = _table_fields(stream, kind)
        if not fields:
            result = {"format": kind, "header_present": False}
            try:
                table = read_table(path, "participant_id", cancelled=cancelled, headerless_ids=True)
            except ValueError:
                return result
            return {**result, "participant_list_rows": len(table.rows)}
        return {
            "format": kind, "fields": {_table_name(path.name, "Participant or measurement table"): fields},
            **_participant_rows(path, kind, fields, cancelled),
        }
    if kind == ".json" and (fields := _bids_fields(path)):
        return {"format": kind, "fields": fields}
    return {"format": kind}


def _participant_rows(path, kind, fields, cancelled):
    """Verify that a table can be filtered by HBN ID without exposing IDs or values."""
    try:
        key = fields.index(identifier_column(fields))
    except ValueError:
        return {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = csv.reader(stream, delimiter="\t" if kind == ".tsv" else ",")
        next(rows)
        matched = unresolved = malformed = 0
        for row in rows:
            if cancelled():
                raise InterruptedError("Inspection cancelled")
            if len(row) != len(fields):
                malformed += 1
            elif normalize(row[key]):
                matched += 1
            else:
                unresolved += 1
    return {
        "hbn_participant_rows": matched,
        "unresolved_rows": unresolved,
        "malformed_rows": malformed,
    }
