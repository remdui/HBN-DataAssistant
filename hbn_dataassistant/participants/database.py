"""SQLite format for independently versioned participant index snapshots."""

from contextlib import contextmanager, closing
from pathlib import Path
import json
import os
import sqlite3
import tempfile

from ..core.files import atomic_json as atomic_json, sha256 as sha256
from ..core.provenance import canonical

SCHEMA_VERSION = 1
SCHEMA = """
CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE sources (
    id TEXT PRIMARY KEY, record_id TEXT NOT NULL, provider TEXT NOT NULL,
    version TEXT NOT NULL, evidence_id TEXT NOT NULL, scope TEXT NOT NULL,
    access TEXT NOT NULL, commercial_use TEXT NOT NULL, origin TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE TABLE participants (id TEXT PRIMARY KEY);
CREATE TABLE identifiers (
    participant_id TEXT NOT NULL REFERENCES participants(id),
    source_id TEXT NOT NULL REFERENCES sources(id), source_identifier TEXT NOT NULL, evidence TEXT NOT NULL,
    PRIMARY KEY (source_id, source_identifier)
);
CREATE TABLE files (
    id TEXT PRIMARY KEY, source_id TEXT NOT NULL REFERENCES sources(id),
    path TEXT NOT NULL, locator TEXT NOT NULL, size_bytes INTEGER CHECK(size_bytes >= 0),
    role TEXT NOT NULL, detail TEXT NOT NULL, UNIQUE(source_id, path)
);
CREATE TABLE acquisitions (
    id TEXT PRIMARY KEY, participant_id TEXT NOT NULL REFERENCES participants(id),
    source_id TEXT NOT NULL REFERENCES sources(id), data_type TEXT NOT NULL,
    entities TEXT NOT NULL
);
CREATE TABLE variables (
    source_id TEXT NOT NULL REFERENCES sources(id), name TEXT NOT NULL,
    definition TEXT NOT NULL, PRIMARY KEY(source_id, name)
);
CREATE TABLE evidence (
    participant_id TEXT NOT NULL REFERENCES participants(id),
    file_id TEXT NOT NULL REFERENCES files(id), data_type TEXT NOT NULL,
    acquisition_id TEXT REFERENCES acquisitions(id),
    evidence_type TEXT NOT NULL, row_number INTEGER NOT NULL DEFAULT 0,
    variable TEXT NOT NULL DEFAULT '', state TEXT NOT NULL,
    PRIMARY KEY(participant_id, file_id, data_type, row_number, variable)
);
CREATE TABLE unresolved_identifiers (
    source_id TEXT NOT NULL REFERENCES sources(id), file_id TEXT NOT NULL REFERENCES files(id),
    row_number INTEGER NOT NULL, source_identifier TEXT NOT NULL,
    PRIMARY KEY(source_id, file_id, row_number)
);
CREATE TABLE permissions (
    participant_id TEXT NOT NULL REFERENCES participants(id),
    file_id TEXT NOT NULL REFERENCES files(id), row_number INTEGER NOT NULL,
    commercial_use TEXT NOT NULL CHECK(commercial_use IN ('allowed','prohibited','unknown')),
    PRIMARY KEY(participant_id,file_id,row_number)
);
CREATE TABLE attributes (
    participant_id TEXT NOT NULL REFERENCES participants(id),
    file_id TEXT NOT NULL REFERENCES files(id), row_number INTEGER NOT NULL,
    name TEXT NOT NULL, value TEXT NOT NULL,
    PRIMARY KEY(participant_id, file_id, row_number, name)
);
CREATE INDEX evidence_type ON evidence(data_type, participant_id);
CREATE INDEX evidence_participant ON evidence(participant_id);
CREATE INDEX acquisitions_type ON acquisitions(data_type,participant_id);
CREATE INDEX permissions_participant ON permissions(participant_id);
CREATE INDEX evidence_file ON evidence(file_id);
CREATE INDEX files_source ON files(source_id);
CREATE INDEX attributes_name ON attributes(name, participant_id);
"""


@contextmanager
def connect(path, *, readonly=True):
    """Open an index database with foreign keys enforced and writes opt-in."""
    path = Path(path).resolve()
    db = (
        sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) if readonly else sqlite3.connect(path)
    )
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA trusted_schema=OFF")
    try:
        with db:
            yield db
    finally:
        db.close()


def initialize(db, metadata):
    """Create the schema and record the provenance for a new index."""
    db.executescript(SCHEMA)
    db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
    db.executemany(
        "INSERT INTO metadata VALUES (?,?)",
        ((key, canonical(value)) for key, value in metadata.items()),
    )


def metadata(db):
    """Decode provenance and coverage fields from the index's metadata table."""
    return {row["key"]: json.loads(row["value"]) for row in db.execute("SELECT * FROM metadata")}


def validate(db):
    """Reject incompatible schemas, unexpected SQL objects and broken references."""
    with closing(sqlite3.connect(":memory:")) as expected:
        expected.executescript(SCHEMA)
        query = (
            "SELECT type,name,sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY name"
        )
        if [tuple(r) for r in db.execute(query)] != expected.execute(query).fetchall():
            raise ValueError("Participant index schema does not match this software")
    if db.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
        raise ValueError("Unsupported participant index schema version")
    if (
        db.execute("PRAGMA quick_check").fetchone()[0] != "ok"
        or db.execute("PRAGMA foreign_key_check").fetchone()
    ):
        raise ValueError("Participant index integrity check failed")
    info = metadata(db)
    if info.get("scope") not in ("public_candidate", "private"):
        raise ValueError("Invalid participant index scope")
    if info["scope"] == "public_candidate":
        if any(
            db.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone()
            for table in ("attributes", "variables", "unresolved_identifiers")
        ):
            raise ValueError(
                "Clinical variables or attributes are not allowed in public candidates"
            )
        if db.execute(
            "SELECT 1 FROM sources WHERE origin NOT IN ('manifest','public_table','public_archive') OR access NOT IN ('public','public_anonymous_s3','public_subject_license','public_noncommercial') LIMIT 1"
        ).fetchone():
            raise ValueError("Restricted source in public candidate")
        if db.execute(
            "SELECT 1 FROM evidence WHERE variable != '' OR state IN ('value_present','value_missing') LIMIT 1"
        ).fetchone():
            raise ValueError("Variable-level availability is restricted to private indexes")
        from urllib.parse import urlsplit
        from ..core.validation import safe_relative

        for row in db.execute("SELECT path,locator FROM files"):
            safe_relative(row["path"])
            locator = json.loads(row["locator"])
            if locator.get("kind") not in ("http", "s3", "repository"):
                raise ValueError("Local or unsupported locator in public candidate")
            if locator["kind"] == "http":
                url = urlsplit(locator["url"])
                if (
                    url.scheme != "https"
                    or not url.hostname
                    or url.username
                    or url.password
                    or url.query
                ):
                    raise ValueError("Non-public HTTP locator in public candidate")
            elif locator["kind"] == "s3":
                safe_relative(locator["key"])
                if not locator.get("bucket"):
                    raise ValueError("Missing S3 bucket")
            elif not locator.get("commit"):
                raise ValueError("Missing repository revision")
    # The identifier and evidence vocabulary is intentionally small. An
    # imported artifact must not silently introduce a different namespace.
    from .identity import normalize

    if any(normalize(row[0]) != row[0] for row in db.execute("SELECT id FROM participants")):
        raise ValueError("Unrecognized canonical participant identifier")
    if not isinstance(info.get("coverage"), list) or not all(
        isinstance(info.get(key), str)
        for key in ("catalog_snapshot", "catalog_baseline", "created_at")
    ):
        raise ValueError("Missing participant index provenance")
    if db.execute(
        "SELECT 1 FROM evidence WHERE state NOT IN ('membership_only','file_observed','row_observed','value_present','value_missing','reported_available') LIMIT 1"
    ).fetchone():
        raise ValueError("Unknown participant evidence state")
    return info


class SnapshotStore:
    """Immutable databases plus an atomic pointer per scope.

    Old snapshots remain queryable. Failed or cancelled builds never replace
    the active index. The index hash identifies the exact SQLite bytes.
    """

    def __init__(self, directory):
        """Locate the directory containing all snapshots for one catalog."""
        self.directory = Path(directory)

    def folder(self, scope):
        """Find the directory for one supported index scope."""
        if scope not in ("public_candidate", "private"):
            raise ValueError("Unknown index scope")
        return self.directory / scope

    def active(self, scope):
        """Read the active snapshot ID, or return None for an empty scope."""
        pointer = self.folder(scope) / "active.json"
        return (
            json.loads(pointer.read_text(encoding="utf-8"))["snapshot"]
            if pointer.exists()
            else None
        )

    def path(self, scope, snapshot):
        """Validate a snapshot ID and find its database file."""
        if (
            not isinstance(snapshot, str)
            or len(snapshot) != 64
            or any(c not in "0123456789abcdef" for c in snapshot)
        ):
            raise ValueError("Invalid participant snapshot identifier")
        path = self.folder(scope) / (snapshot + ".sqlite3")
        if not path.is_file():
            raise FileNotFoundError(path)
        return path

    @contextmanager
    def staging(self, scope):
        """Provide a temporary database path and clean it up after the build."""
        folder = self.folder(scope)
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd, name = tempfile.mkstemp(dir=folder, suffix=".tmp")
        os.close(fd)
        try:
            yield Path(name)
        finally:
            Path(name).unlink(missing_ok=True)

    def publish(self, scope, temporary, *, activate=True):
        """Verify a staged database and activate it by its content hash."""
        with connect(temporary) as db:
            if validate(db)["scope"] != scope:
                raise ValueError("Index scope mismatch")
        snapshot = sha256(temporary)
        path = self.folder(scope) / (snapshot + ".sqlite3")
        if path.exists():
            if sha256(path) != snapshot:
                raise ValueError("Existing snapshot is damaged")
        else:
            os.replace(temporary, path)
        if activate:
            atomic_json(self.folder(scope) / "active.json", {"snapshot": snapshot})
        return snapshot

    def restore(self, scope, snapshot):
        """Verify an existing snapshot before changing the active pointer."""
        path = self.path(scope, snapshot)
        if sha256(path) != snapshot:
            raise ValueError("Participant index checksum mismatch")
        with connect(path) as db:
            if validate(db)["scope"] != scope:
                raise ValueError("Index scope mismatch")
        atomic_json(self.folder(scope) / "active.json", {"snapshot": snapshot})

    def history(self, scope):
        """List all stored snapshot IDs in the selected scope."""
        return sorted(p.stem for p in self.folder(scope).glob("*.sqlite3"))
