"""Read the identifiers and download locations exposed by individual sources."""

import csv
from hashlib import sha256
from io import StringIO
import math
from pathlib import PurePosixPath
from urllib.parse import urlsplit

from ..core.identity import normalize
from ..core.provenance import digest, now
from ..core.source_policy import PARTICIPANT_AVAILABILITY_TABLE
from ..providers.http import HTTPClient
from ..research.download_plan import is_public_table

# Only read tables the catalog identifies as participant metadata. Other CSVs
# can use a documented mapping rather than guessing what their ID column means.
ID_HEADERS = {
    "participantid",
    "participants",
    "participant",
    "identifier",
    "identifiers",
    "eid",
    "subjectid",
    "id",
}
TABLE_LIMIT = 16 * 1024**2
PUBLIC_AGE_SOURCE = PARTICIPANT_AVAILABILITY_TABLE


def supports_table(record):
    """Recognize directly listed participant metadata tables."""
    contract = record.get("data_contract", {})
    return is_public_table(record) and (
        "participant_metadata" in record.get("data_type_ids", ())
        or contract.get("expected_key") == ["participant_id"]
    )


def release_listing(session, record, *, signed_in=False):
    """Keep archive membership and exact locations without downloading scan data."""
    archives = (
        session.discover_release(record) if signed_in else session.public_release_archives(record)
    )
    return {
        "record_id": record["id"],
        "version": "nitrc-" + digest([record["target_url"], [item.key for item in archives]])[:24],
        "checked_at": now(),
        "origin": "release_archive",
        "entries": [
            {
                "participant": item.participant,
                "path": item.key,
                "locator": item.locator,
                "role": "archive",
                "state": "membership_only",
            }
            for item in archives
        ],
    }


def table_listing(record, *, client=None):
    """Read a small table in memory and retain its GUIDs and source location."""
    url = record["url"]
    raw = (client or HTTPClient(timeout=10, max_bytes=TABLE_LIMIT)).get(url)
    name = PurePosixPath(urlsplit(url).path).name
    rows = csv.DictReader(
        StringIO(raw.decode("utf-8-sig"), newline=""),
        delimiter="\t" if name.endswith(".tsv") else ",",
    )
    fields = rows.fieldnames or []
    id_columns = [
        field for field in fields if "".join(c for c in field.lower() if c.isalnum()) in ID_HEADERS
    ]
    if len(id_columns) != 1 or len(fields) != len(set(fields)):
        raise ValueError("Participant ID column could not be established for this table.")
    identifier = id_columns[0]
    participants = {}
    for row in rows:
        if None in row or any(value is None for value in row.values()):
            raise ValueError("Metadata table contains a malformed row.")
        if participant := normalize(row[identifier]):
            ages = participants.setdefault(participant, set())
            if record["id"] == PUBLIC_AGE_SOURCE and (age := _age(row.get("Age"))) is not None:
                ages.add(age)
    if not participants:
        raise ValueError("No recognized HBN participant IDs in the metadata table.")
    checksum = sha256(raw).hexdigest()
    return {
        "record_id": record["id"],
        "version": "sha256-" + checksum,
        "checked_at": now(),
        "origin": "metadata_table",
        "entries": [
            {
                "participant": pid,
                "path": name,
                "locator": {"kind": "http", "url": url},
                "size": len(raw),
                "role": "table",
                "types": ["participant_metadata"],
                "state": "row_observed",
                "ages": sorted(participants[pid]),
                "detail": {"sha256": checksum},
            }
            for pid in sorted(participants)
        ],
    }


def _age(value):
    """Accept only known numeric ages in years and exclude missing-value codes."""
    try:
        age = float(value)
    except (ValueError, TypeError):
        return None
    return age if math.isfinite(age) and 0 <= age <= 120 else None
