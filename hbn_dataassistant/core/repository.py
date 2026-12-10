"""Local SQLite catalog snapshots. The bundled catalog is never modified."""

from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3

from . import validation
from .files import safe_relative
from .observations import file_record
from .provenance import canonical, digest, now


class SnapshotConflict(Exception):
    """A preview or snapshot cannot be applied to the current catalog state."""

    pass


class CatalogRepository:
    """Store curated baselines and immutable observations in a local SQLite database."""

    def __init__(self, path, catalog):
        """Initialize the database and ensure this catalog has an active snapshot."""
        self.path = Path(path)
        self.catalog = catalog
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS baselines (
                    id TEXT PRIMARY KEY, document TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS observations (
                    id TEXT PRIMARY KEY, target TEXT NOT NULL, provider TEXT NOT NULL,
                    record_id TEXT, source TEXT NOT NULL, metadata TEXT NOT NULL,
                    observed_at TEXT NOT NULL, file_count INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS files (
                    observation_id TEXT NOT NULL REFERENCES observations(id),
                    path TEXT NOT NULL, document TEXT NOT NULL,
                    PRIMARY KEY (observation_id, path)
                );
                CREATE TABLE IF NOT EXISTS snapshots (
                    id TEXT PRIMARY KEY, baseline TEXT NOT NULL REFERENCES baselines(id),
                    created_at TEXT NOT NULL, parent TEXT REFERENCES snapshots(id)
                );
                CREATE TABLE IF NOT EXISTS membership (
                    snapshot TEXT NOT NULL REFERENCES snapshots(id), target TEXT NOT NULL,
                    observation_id TEXT NOT NULL REFERENCES observations(id),
                    PRIMARY KEY (snapshot, target)
                );
                CREATE TABLE IF NOT EXISTS active (
                    baseline TEXT PRIMARY KEY REFERENCES baselines(id),
                    snapshot TEXT NOT NULL REFERENCES snapshots(id)
                );
                CREATE TABLE IF NOT EXISTS checks (
                    baseline TEXT NOT NULL, target TEXT NOT NULL,
                    checked_at TEXT NOT NULL, error TEXT,
                    PRIMARY KEY (baseline, target)
                );
            """
            )
            db.execute("BEGIN IMMEDIATE")
            seed = {name: catalog.section(name) for name in catalog.sections}
            db.execute(
                "INSERT OR IGNORE INTO baselines VALUES (?, ?)",
                (catalog.fingerprint, canonical(seed)),
            )
            initial = digest([catalog.fingerprint, {}])
            db.execute(
                "INSERT OR IGNORE INTO snapshots VALUES (?, ?, ?, NULL)",
                (initial, catalog.fingerprint, now()),
            )
            db.execute("INSERT OR IGNORE INTO active VALUES (?, ?)", (catalog.fingerprint, initial))

    @contextmanager
    def connect(self):
        """Open a connection that commits on success and rolls back on error."""
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def _members(db, snapshot):
        """Read the mapping of target to observation ID for a stored snapshot."""
        if not db.execute("SELECT 1 FROM snapshots WHERE id=?", (snapshot,)).fetchone():
            raise KeyError(f"Unknown catalog snapshot: {snapshot}")
        return dict(
            db.execute(
                "SELECT target, observation_id FROM membership WHERE snapshot=?", (snapshot,)
            ).fetchall()
        )

    def _active(self, db):
        """Read the active snapshot ID using the caller's transaction."""
        return db.execute(
            "SELECT snapshot FROM active WHERE baseline=?", (self.catalog.fingerprint,)
        ).fetchone()[0]

    @property
    def active(self):
        """Return the active snapshot ID for the current curated baseline."""
        with self.connect() as db:
            return self._active(db)

    def baseline(self, snapshot=None):
        """Read the curated catalog document associated with a snapshot."""
        with self.connect() as db:
            row = db.execute(
                "SELECT document FROM baselines JOIN snapshots ON baselines.id=snapshots.baseline WHERE snapshots.id=?",
                (snapshot or self._active(db),),
            ).fetchone()
            if row is None:
                raise KeyError(snapshot)
            return json.loads(row[0])

    def observations(self, snapshot=None):
        """Return provider metadata for a snapshot without reading its file listings."""
        with self.connect() as db:
            snapshot = snapshot or self._active(db)
            self._members(db, snapshot)
            rows = db.execute(
                """SELECT o.* FROM membership m JOIN observations o ON o.id=m.observation_id
                                 WHERE m.snapshot=? ORDER BY m.target""",
                (snapshot,),
            )
            return [{**dict(row), "metadata": json.loads(row["metadata"])} for row in rows]

    def history(self):
        """List stored snapshots with the most recently created first."""
        with self.connect() as db:
            return [
                dict(row)
                for row in db.execute(
                    "SELECT * FROM snapshots ORDER BY created_at DESC, rowid DESC"
                )
            ]

    def status(self):
        """Return the most recent check time and error for each source target."""
        with self.connect() as db:
            return [
                dict(row)
                for row in db.execute(
                    "SELECT target, checked_at, error FROM checks WHERE baseline=? ORDER BY target",
                    (self.catalog.fingerprint,),
                )
            ]

    def files(self, target, snapshot=None):
        """Iterate the exact stored manifest. No network request or local download."""
        with self.connect() as db:
            members = self._members(db, snapshot or self._active(db))
            if target not in members:
                raise KeyError(target)
            for row in db.execute(
                "SELECT document FROM files WHERE observation_id=? ORDER BY path",
                (members[target],),
            ):
                yield json.loads(row[0])

    def changes(self, report):
        """Compare a discovery preview with the snapshot from which it was started."""
        if report.baseline != self.catalog.fingerprint:
            raise SnapshotConflict("Catalog baseline changed; repeat discovery")
        with self.connect() as db:
            members = self._members(db, report.base_snapshot)
        changes = []
        with self.connect() as db:
            for observation in report.observations:
                oid = digest([report.baseline, observation.fingerprint])
                previous = members.get(observation.target)
                change = (
                    "added" if previous is None else "unchanged" if previous == oid else "changed"
                )
                row = {
                    "target": observation.target,
                    "provider": observation.provider,
                    "change": change,
                    "file_count": len(observation.files),
                    "metadata": observation.metadata,
                }
                if previous and change == "changed":
                    old = db.execute(
                        "SELECT metadata, file_count FROM observations WHERE id=?", (previous,)
                    ).fetchone()
                    row["previous_metadata"] = json.loads(old["metadata"])
                    row["previous_file_count"] = old["file_count"]
                changes.append(row)
        return changes

    def apply(self, report):
        """Save a preview atomically if its starting snapshot is still active."""
        if report.baseline != self.catalog.fingerprint:
            raise SnapshotConflict("Catalog baseline changed; repeat discovery")
        schema = validation.validator("file_inventory")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            parent = self._active(db)
            if parent != report.base_snapshot:
                raise SnapshotConflict("Another process changed the catalog; repeat discovery")
            members = self._members(db, parent)
            seen = set()
            for observation in report.observations:
                if observation.target in seen or observation.target in report.errors:
                    raise ValueError("Duplicate or contradictory observation target")
                seen.add(observation.target)
                oid = digest([report.baseline, observation.fingerprint])
                self._record_observation(db, oid, observation, report.checked_at, schema)
                members[observation.target] = oid
            for target, error in [(o.target, None) for o in report.observations] + list(
                report.errors.items()
            ):
                db.execute(
                    "INSERT OR REPLACE INTO checks VALUES (?, ?, ?, ?)",
                    (report.baseline, target, report.checked_at, error),
                )
            snapshot = digest([report.baseline, members])
            if snapshot != parent:
                db.execute(
                    "INSERT OR IGNORE INTO snapshots VALUES (?, ?, ?, ?)",
                    (snapshot, report.baseline, now(), parent),
                )
                db.executemany(
                    "INSERT OR IGNORE INTO membership VALUES (?, ?, ?)",
                    ((snapshot, target, oid) for target, oid in members.items()),
                )
                db.execute(
                    "UPDATE active SET snapshot=? WHERE baseline=?", (snapshot, report.baseline)
                )
            return snapshot

    def _record_observation(self, db, observation_id, observation, checked_at, schema):
        """Store an observation and its validated files once per content ID."""
        if db.execute("SELECT 1 FROM observations WHERE id=?", (observation_id,)).fetchone():
            return
        db.execute(
            "INSERT INTO observations VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                observation_id,
                observation.target,
                observation.provider,
                observation.record_id,
                observation.source,
                canonical(observation.metadata),
                checked_at,
                len(observation.files),
            ),
        )
        if observation.files:
            version = observation.version
            for file in observation.files:
                path = file["relative_path"]
                safe_relative(path)
                record = file_record(self.catalog, observation.record_id, version, file, checked_at)
                schema.validate(record)
                db.execute(
                    "INSERT INTO files VALUES (?, ?, ?)", (observation_id, path, canonical(record))
                )

    def restore(self, snapshot):
        """Activate an earlier snapshot of the same curated baseline."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT baseline FROM snapshots WHERE id=?", (snapshot,)).fetchone()
            if not row or row[0] != self.catalog.fingerprint:
                raise SnapshotConflict(
                    "Only snapshots of the current curated baseline can be activated"
                )
            db.execute("UPDATE active SET snapshot=? WHERE baseline=?", (snapshot, row[0]))
