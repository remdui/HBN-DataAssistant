"""Store small observations independently of research downloads and index snapshots."""

from contextlib import closing
from dataclasses import asdict, replace
from functools import cache
import gzip
import json
import sqlite3

from ...core.catalog.load import BUNDLED_CATALOG
from ...core.provenance import digest, now
from .repository_sizes import apply_sizes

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
                rows = connection.execute(
                    "SELECT file_key, payload FROM inspections WHERE record_id = ?", (record_id,)
                )
                for key, payload in rows:
                    local = json.loads(payload)
                    bundled = observations.get(key, {})
                    if local.get("checked_at", "") >= bundled.get("checked_at", ""):
                        observations[key] = local
        return observations

    def save(self, record_id, key, observation, *, members=None):
        """Commit a complete result after the temporary file has been deleted."""
        self._save(record_id, {key: observation}, members=(key, members) if members is not None else None)

    def _save(self, record_id, observations, *, members=None):
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=5)) as connection, connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS inspections (record_id, file_key, payload, "
                "PRIMARY KEY (record_id, file_key))"
            )
            connection.executemany(
                "INSERT OR REPLACE INTO inspections VALUES (?, ?, ?)",
                ((record_id, key, json.dumps(value)) for key, value in observations.items()),
            )
            if members is None:
                exists = connection.execute(
                    "SELECT 1 FROM sqlite_schema WHERE name = 'members' AND type = 'table'"
                ).fetchone()
                if exists:
                    connection.executemany(
                        "DELETE FROM members WHERE record_id = ? AND file_key = ?",
                        ((record_id, key) for key in observations),
                    )
            else:
                key, entries = members
                connection.execute(
                    "CREATE TABLE IF NOT EXISTS members (record_id, file_key, entries, "
                    "PRIMARY KEY (record_id, file_key))"
                )
                connection.execute(
                    "INSERT OR REPLACE INTO members VALUES (?, ?, ?)",
                    (record_id, key, gzip.compress(json.dumps(entries).encode("utf-8"), mtime=0)),
                )

    def members(self, record_id, key):
        """Return the private member map from a complete local inspection, if present."""
        if not self.path.is_file():
            return None
        with closing(sqlite3.connect(self.path, timeout=5)) as connection:
            exists = connection.execute(
                "SELECT 1 FROM sqlite_schema WHERE name = 'members' AND type = 'table'"
            ).fetchone()
            if not exists:
                return None
            row = connection.execute(
                "SELECT entries FROM members WHERE record_id = ? AND file_key = ?", (record_id, key)
            ).fetchone()
        return json.loads(gzip.decompress(row[0])) if row else None

    def record_download(self, plan, receipt):
        """Learn exact sizes from the completed receipt without opening research files."""
        if all(file.size is not None for file in plan.files):
            return
        prior = self.records(plan.record_id)
        observations = {}
        checked_at = now()
        for file in plan.files:
            if file.size is not None or not file.locations or file.path not in receipt:
                continue
            key = file_key(file)
            received = receipt[file.path]
            old = prior.get(key, {})
            if old.get("sha256") == received["sha256"] and old.get("size_bytes") == received["size_bytes"]:
                continue
            if old.get("etag") and old["etag"] == received.get("etag") and old["size_bytes"] == received["size_bytes"]:
                # The range inspection already describes this exact archived object.
                continue
            observations[key] = {
                "version": plan.version, "checked_at": checked_at, "evidence": "measured_download",
                "size_bytes": received["size_bytes"], "sha256": received["sha256"],
            }
        if observations:
            self._save(plan.record_id, observations)

    def estimate(self, plan):
        """Supply measured or pinned sizes for files missing a manifest length."""
        plan = apply_sizes(plan)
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
