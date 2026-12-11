"""Store small observations independently of research downloads and index snapshots."""

from contextlib import closing
from dataclasses import asdict, replace
from functools import cache
import json
import sqlite3

from ...core.catalog.load import BUNDLED_CATALOG
from ...core.provenance import digest

BUNDLED_AUDIT = BUNDLED_CATALOG / "public_file_evidence.json"


def file_key(file):
    """Tie evidence to the exact source revision and destination path in a plan."""
    return digest([file.path, asdict(file.locations[0])])


@cache
def bundled_evidence():
    if not BUNDLED_AUDIT.is_file():
        return {}
    with BUNDLED_AUDIT.open(encoding="utf-8") as stream:
        return json.load(stream)


class AuditStore:
    """Store inspected sizes, formats and headers keyed to the source file."""

    def __init__(self, data_dir):
        self.path = data_dir / "participant-archive" / "file-inspections.sqlite3"

    def records(self, record_id):
        """Return local observations first when they supersede packaged public evidence."""
        observations = dict(bundled_evidence().get(record_id, {}))
        if self.path.is_file():
            with closing(sqlite3.connect(self.path, timeout=5)) as connection:
                exists = connection.execute(
                    "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = 'inspections'"
                ).fetchone()
                if not exists:
                    return observations
                observations.update(
                    (key, json.loads(payload))
                    for key, payload in connection.execute(
                        "SELECT file_key, payload FROM inspections WHERE record_id = ?", (record_id,)
                    )
                )
        return observations

    def save(self, record_id, key, observation):
        """Commit a complete result after the temporary file has been deleted."""
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=5)) as connection, connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS inspections (record_id, file_key, payload, "
                "PRIMARY KEY (record_id, file_key))"
            )
            connection.execute(
                "INSERT OR REPLACE INTO inspections VALUES (?, ?, ?)",
                (record_id, key, json.dumps(observation)),
            )

    def estimate(self, plan):
        """Supply measured sizes for files whose providers did not report them."""
        if all(file.size is not None for file in plan.files):
            return plan
        observations = self.records(plan.record_id)
        if not observations:
            return plan
        return replace(plan, files=tuple(
            replace(file, size=observed["size_bytes"])
            if file.size is None and file.locations and (observed := observations.get(file_key(file)))
            else file
            for file in plan.files
        ))
