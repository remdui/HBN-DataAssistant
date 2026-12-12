"""Read-only queries over pinned public and private participant snapshots."""

from dataclasses import dataclass
from pathlib import Path
import json
import csv
import math

from ..core.files import atomic_json
from ..core.provenance import canonical
from . import database
from .indexing import IndexBuilder
from ..core.identity import normalize

# A metadata flag and a tabular row have different evidential strength from
# a primary imaging file. Missing values and membership alone never qualify.
POSITIVE = ("file_observed", "row_observed", "value_present", "reported_available")


def _record_exclusion(record_ids):
    """Build a SQL condition for queries joining the source as s."""
    placeholders = ",".join("?" for _ in record_ids)
    return f" AND s.record_id NOT IN ({placeholders})" if record_ids else ""


def _matching_acquisitions(db, condition, excluded):
    """Match task and acquisition entities on the same recorded acquisition."""
    rows = db.execute(
        """SELECT a.participant_id,a.entities FROM acquisitions a
        JOIN sources s ON s.id=a.source_id WHERE a.data_type=?""" + _record_exclusion(excluded),
        (condition["data_type"], *excluded),
    )
    entities = {key: str(value) for key, value in condition.items() if key != "data_type"}
    for participant_id, encoded in rows:
        values = json.loads(encoded)
        if all(values.get(key) == value for key, value in entities.items()):
            yield participant_id


def _unique_attribute_matches(db, record_id, name, value):
    """Select participants with one distinct value for an attribute in a source."""
    return {
        row[0]
        for row in db.execute(
            """
            SELECT a.participant_id FROM attributes a
            JOIN files f ON f.id=a.file_id JOIN sources s ON s.id=f.source_id
            WHERE s.record_id=? AND a.name=?
            GROUP BY a.participant_id
            HAVING count(DISTINCT a.value)=1 AND min(a.value)=?
            """,
            (record_id, name, str(value)),
        )
    }


def _age_matches(db, record_id, age):
    """Exclude ambiguous repeated ages and compare verified ages as numbers."""
    return {
        row[0]
        for row in db.execute(
            """
            SELECT a.participant_id FROM attributes a
            JOIN files f ON f.id=a.file_id JOIN sources s ON s.id=f.source_id
            WHERE s.record_id=? AND a.name='age'
            GROUP BY a.participant_id
            HAVING count(DISTINCT CAST(a.value AS REAL))=1
                AND min(CAST(a.value AS REAL)) BETWEEN ? AND ?
            """,
            (record_id, *age),
        )
    }


def _id_batches(participant_ids):
    """Keep SQL queries below SQLite's parameter limit on older installations."""
    ids = sorted(set(participant_ids))
    for offset in range(0, len(ids), 500):
        yield ids[offset : offset + 500]


@dataclass(frozen=True)
class Cohort:
    """A participant selection tied to its criteria and exact index snapshots."""

    index: "ParticipantIndex"
    participant_ids: tuple[str, ...]
    snapshots: dict
    criteria: dict

    def count(self):
        """Return the number of participants in the saved selection."""
        return len(self.participant_ids)

    def summary(self, *, include_ids=False):
        """Report participant counts by source, with participant IDs on request."""
        sources = self.index.records_for(self.participant_ids, self.snapshots)
        sources.update(dict.fromkeys(self.criteria.get("live_resource_versions", ()), self.count()))
        return {
            "participants": self.count(), "sources": sources,
            **({"ids": self.participant_ids} if include_ids else {}),
        }

    def availability(self):
        """Read observed data types for the cohort from its pinned snapshots."""
        return self.index.availability(self.participant_ids, snapshots=self.snapshots)

    def files(self, *, data_types=None, record_ids=None):
        """Iterate file evidence for the cohort, optionally limited by data type."""
        return self.index.files(
            self.participant_ids,
            snapshots=self.snapshots,
            data_types=data_types,
            record_ids=record_ids,
        )

    def download_size(self, *, data_types=None):
        """Estimate primary/associated manifest bytes, not a download plan.

        A shared table is counted once. Different provider copies are not
        presumed identical. Local files and archive members are excluded.
        Unknown sizes stay unknown. Companion selection is not automatic.
        """
        rows = (
            r
            for r in self.files(data_types=data_types)
            if r["locator"]["kind"] in ("s3", "http", "repository")
        )
        # Distinct unversioned paths can refer to the same mutable S3 object;
        # never deduplicate across different observed source revisions.
        unique = {}
        for row in rows:
            key = (
                row["version"],
                canonical(row["locator"]),
                row["source_id"] if row["locator"]["kind"] == "repository" else "",
            )
            if row["locator"]["kind"] == "repository":
                key += (row["path"],)
            if key in unique and unique[key] != row["size_bytes"]:
                unique[key] = None
            else:
                unique[key] = row["size_bytes"]
        return {
            "files": len(unique),
            "known_bytes": sum(v for v in unique.values() if v is not None),
            "unknown_size_files": sum(v is None for v in unique.values()),
        }

    def save(self, path):
        """Save the selection, criteria, and snapshot IDs together as local JSON."""
        atomic_json(
            Path(path),
            {
                "schema_version": 1,
                "snapshots": self.snapshots,
                "criteria": self.criteria,
                "participant_ids": list(self.participant_ids),
                "notice": "Local research selection; do not redistribute restricted participant information.",
            },
        )

    def export_availability(self, path):
        """Export evidence states, not imputed Boolean absence or measurements."""
        availability = self.availability()
        types = sorted(self.index.types)
        with Path(path).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["participant_id", *types])
            for pid, row in availability.items():
                writer.writerow([pid, *(";".join(row.get(dtype, ["unknown"])) for dtype in types)])

    def export_files(self, path, *, data_types=None):
        """Export associated file evidence; this is not yet a download plan."""
        with Path(path).open("w", encoding="utf-8") as stream:
            for row in self.files(data_types=data_types):
                stream.write(json.dumps(row, ensure_ascii=True) + "\n")


class ParticipantIndex:
    """Build and query local indexes of participant-level availability."""

    def __init__(self, repository, directory, *, bundled_directory=None, snapshot_selector=None):
        """Open the store and use the catalog's data types for future queries."""
        self.repository = repository
        self.store = database.SnapshotStore(directory)
        self.bundled_store = (
            database.SnapshotStore(bundled_directory) if bundled_directory else None
        )
        self.snapshot_selector = snapshot_selector
        self.builder = IndexBuilder(repository, self.store)
        self.types = {row["id"] for row in repository.catalog.section("data_types")}

    def build(self, **kwargs):
        """Build and activate a public-source candidate snapshot."""
        return self.builder.build_public(**kwargs)

    def index_local(self, specifications, **kwargs):
        """Index authorized local files or tables in a private snapshot."""
        return self.builder.build_private(specifications, **kwargs)

    def snapshots(self, *, include_private=False):
        """Return active snapshot IDs, with private scope included on request."""
        if self.snapshot_selector is not None and (chosen := self.snapshot_selector()) is not None:
            return {
                scope: snapshot
                for scope, snapshot in chosen.items()
                if include_private or scope != "private"
            }
        scopes = ("public_candidate", "private") if include_private else ("public_candidate",)
        return {scope: snapshot for scope in scopes if (snapshot := self.store.active(scope))}

    def snapshot_history(self, scope):
        """Return the active ID and all stored IDs for a public or private scope."""
        return {"active": self.store.active(scope), "history": self.store.history(scope)}

    def restore(self, scope, snapshot):
        """Validate and activate an earlier participant snapshot."""
        self.store.restore(scope, snapshot)

    def _paths(self, snapshots):
        """Resolve a pinned set of scope and snapshot pairs to database paths."""
        for scope, snapshot in snapshots.items():
            yield scope, self.snapshot_path(scope, snapshot)

    def _superseded_records(self, snapshots):
        """Identify bundled sources replaced by a newer pinned public listing."""
        if "bundled" not in snapshots or "public_candidate" not in snapshots:
            return ()
        path = self.snapshot_path("public_candidate", snapshots["public_candidate"])
        with database.connect(path) as db:
            return tuple(row[0] for row in db.execute("SELECT DISTINCT record_id FROM sources"))

    def snapshot_path(self, scope, snapshot):
        """Resolve public release evidence separately from user-collected evidence."""
        if scope == "bundled" and self.bundled_store is not None:
            return self.bundled_store.path("public_candidate", snapshot)
        return self.store.path(scope, snapshot)

    def status(self, *, include_private=False):
        """Report aggregate counts and coverage for active snapshots."""
        result = []
        for scope, path in self._paths(self.snapshots(include_private=include_private)):
            with database.connect(path) as db:
                info = database.metadata(db)
                result.append(
                    {
                        **info,
                        "scope": scope,
                        "snapshot": path.stem,
                        "catalog_is_current": info["catalog_snapshot"] == self.repository.active,
                        "participants": db.execute("SELECT count(*) FROM participants").fetchone()[
                            0
                        ],
                        "files": db.execute("SELECT count(*) FROM files").fetchone()[0],
                        "sources": db.execute("SELECT count(*) FROM sources").fetchone()[0],
                        "reviewed_release": (path.parent / (path.stem + ".manifest.json")).exists(),
                    }
                )
        return result

    def sources(self, *, snapshots=None):
        """Show the recorded sources and versions for the chosen snapshots."""
        snapshots = self.snapshots() if snapshots is None else snapshots
        result = []
        for scope, path in self._paths(snapshots):
            with database.connect(path) as db:
                result.extend(
                    {**dict(row), "detail": json.loads(row["detail"]), "index_scope": scope}
                    for row in db.execute("SELECT * FROM sources ORDER BY record_id")
                )
        return result

    def release_members(self, modality, snapshots):
        """Return participants listed in a native archive of the requested modality."""
        records = {
            record["id"]
            for record in self.repository.catalog.search()
            if record.get("modality") == modality and record["route"] == "nitrc_release"
        }
        participants = set()
        superseded = self._superseded_records(snapshots)
        for scope, path in self._paths(snapshots):
            excluded = superseded if scope == "bundled" else ()
            with database.connect(path) as db:
                participants.update(
                    row[0]
                    for row in db.execute(
                        """SELECT DISTINCT e.participant_id, s.record_id FROM evidence e
                        JOIN files f ON f.id=e.file_id JOIN sources s ON s.id=f.source_id
                        WHERE (s.origin='release_archive' OR
                        (s.record_id='archive_s3' AND f.role='archive' AND f.path LIKE ?))"""
                        + _record_exclusion(excluded),
                        (modality + "/%", *excluded),
                    )
                    if row[1] in records or row[1] == "archive_s3"
                )
        return participants

    def records_for(self, participant_ids, snapshots):
        """Count distinct selected participants observed in each source."""
        members = self.record_members(participant_ids, snapshots)
        return {rid: len(participants) for rid, participants in members.items()}

    def record_members(self, participant_ids, snapshots, *, observed_only=False):
        """Return sets of participant IDs by resource without reading full file inventories."""
        members = {}
        superseded = self._superseded_records(snapshots)
        for scope, path in self._paths(snapshots):
            excluded = superseded if scope == "bundled" else ()
            with database.connect(path) as db:
                for batch in _id_batches(participant_ids):
                    columns = ",".join("?" for _ in batch)
                    evidence = (
                        " AND e.state IN ('file_observed','row_observed','value_present','membership_only')"
                        if observed_only else ""
                    )
                    rows = db.execute(
                        f"""SELECT DISTINCT s.record_id,e.participant_id FROM evidence e
                        JOIN files f ON f.id=e.file_id JOIN sources s ON s.id=f.source_id
                        WHERE e.participant_id IN ({columns})""" + evidence + _record_exclusion(excluded),
                        (*batch, *excluded),
                    )
                    for record_id, participant in rows:
                        members.setdefault(record_id, set()).add(participant)
        return members

    def availability(self, participant_ids=None, *, snapshots=None):
        """Return positive evidence by participant and data type."""
        snapshots = self.snapshots() if snapshots is None else snapshots
        batches = [None] if participant_ids is None else list(_id_batches(participant_ids))
        output = {}
        superseded = self._superseded_records(snapshots)
        for scope, path in self._paths(snapshots):
            excluded = superseded if scope == "bundled" else ()
            with database.connect(path) as db:
                for batch in batches:
                    where = (
                        ""
                        if batch is None
                        else " WHERE id IN (" + ",".join("?" for _ in batch) + ")"
                    )
                    for row in db.execute("SELECT id FROM participants" + where, batch or []):
                        output.setdefault(row[0], {})
                    sql = """SELECT DISTINCT e.participant_id,e.data_type,e.state FROM evidence e
                        JOIN files f ON f.id=e.file_id JOIN sources s ON s.id=f.source_id
                        WHERE e.data_type != '' AND e.state IN (?,?,?,?)"""
                    params = list(POSITIVE)
                    if batch is not None:
                        sql += " AND participant_id IN (" + ",".join("?" for _ in batch) + ")"
                        params.extend(batch)
                    for row in db.execute(sql + _record_exclusion(excluded), (*params, *excluded)):
                        output[row[0]].setdefault(row[1], set()).add(row[2])
        return {
            pid: {dtype: sorted(states) for dtype, states in sorted(types.items())}
            for pid, types in sorted(output.items())
        }

    def select(
        self,
        *,
        require=(),
        records=(),
        variables=(),
        participant=None,
        age=None,
        age_source=None,
        sex=None,
        site=None,
        attribute_source=None,
        acquisitions=(),
        release=None,
        quality=None,
        quality_source=None,
        include_private=False,
        snapshots=None,
        allow_reported=False,
    ):
        """Select an intersection of positive observations across index scopes.

        Variables are (record_id, column) pairs. Attribute filtering requires
        an explicit resource to prevent silently mixing age at scan/assessment.
        Different records or repeated assessments can satisfy distinct filters;
        this is not an acquisition-level or same-visit join.
        """
        require, records, variables = (
            tuple(require),
            tuple(records),
            tuple(tuple(v) for v in variables),
        )
        if set(require) - self.types:
            raise ValueError("Unknown required data type")
        for rid in records:
            self.repository.catalog.get(rid)
        if any(len(v) != 2 for v in variables):
            raise ValueError("Variable filter requires (resource ID, column)")
        if age is not None:
            if (
                not age_source
                or len(age) != 2
                or not all(math.isfinite(float(x)) for x in age)
                or not 0 <= age[0] <= age[1] <= 120
            ):
                raise ValueError("Age filter requires a resource and an ordered range in years")
        acquisitions = tuple(dict(value) for value in acquisitions)
        for condition in acquisitions:
            if condition.get("data_type") not in self.types or set(condition) - {
                "data_type",
                "task",
                "ses",
                "run",
                "acq",
                "dir",
                "echo",
            }:
                raise ValueError(
                    "Acquisition filter requires a data type and supported BIDS entities"
                )
        if quality is not None and not quality_source:
            raise ValueError("Quality filter requires an explicit QC source and code")
        if (sex is not None or site is not None) and not attribute_source:
            raise ValueError("Sex/site filtering requires an explicit attribute source")
        snapshots = dict(
            self.snapshots(include_private=include_private) if snapshots is None else snapshots
        )
        states = POSITIVE if allow_reported else POSITIVE[:-1]
        placeholders = ",".join("?" for _ in states)
        population = set()
        by_type = {dtype: set() for dtype in require}
        by_record = {rid: set() for rid in records}
        by_variable = {v: set() for v in variables}
        by_age, by_attributes, by_quality, by_release = set(), set(), set(), set()
        by_acquisition = [set() for _ in acquisitions]
        release_records = (
            {
                r["id"]
                for r in self.repository.catalog.search()
                if str(r.get("release")) == str(release)
            }
            if release is not None
            else set()
        )
        superseded = self._superseded_records(snapshots)
        for scope, path in self._paths(snapshots):
            excluded = superseded if scope == "bundled" else ()
            with database.connect(path) as db:
                population.update(r[0] for r in db.execute("SELECT id FROM participants"))
                for dtype in require:
                    by_type[dtype].update(
                        r[0]
                        for r in db.execute(
                            f"""SELECT DISTINCT e.participant_id FROM evidence e
                            JOIN files f ON f.id=e.file_id JOIN sources s ON s.id=f.source_id
                            WHERE e.data_type=? AND e.state IN ({placeholders})"""
                            + _record_exclusion(excluded),
                            (dtype, *states, *excluded),
                        )
                    )
                for condition, matches in zip(acquisitions, by_acquisition):
                    matches.update(_matching_acquisitions(db, condition, excluded))
                if release is not None:
                    by_release.update(
                        row[0]
                        for row in db.execute(
                            "SELECT DISTINCT e.participant_id,s.record_id FROM evidence e JOIN files f ON f.id=e.file_id JOIN sources s ON s.id=f.source_id"
                        )
                        if row[1] in release_records and row[1] not in excluded
                    )
                if quality is not None and quality_source not in excluded:
                    by_quality.update(
                        _unique_attribute_matches(db, quality_source, "quality", quality)
                    )
                for rid in records:
                    if rid in excluded:
                        continue
                    by_record[rid].update(
                        r[0]
                        for r in db.execute(
                            """SELECT DISTINCT e.participant_id FROM evidence e
                        JOIN files f ON f.id=e.file_id JOIN sources s ON s.id=f.source_id
                        WHERE s.record_id=?""",
                            (rid,),
                        )
                    )
                for rid, column in variables:
                    if rid in excluded:
                        continue
                    by_variable[(rid, column)].update(
                        r[0]
                        for r in db.execute(
                            """SELECT DISTINCT e.participant_id FROM evidence e
                        JOIN files f ON f.id=e.file_id JOIN sources s ON s.id=f.source_id
                        WHERE s.record_id=? AND e.variable=? AND e.state='value_present' """,
                            (rid, column),
                        )
                    )
                if age is not None and age_source not in excluded:
                    by_age.update(_age_matches(db, age_source, age))
                if (sex is not None or site is not None) and attribute_source not in excluded:
                    # Both values must be supported by this snapshot.
                    conditions = [
                        _unique_attribute_matches(db, attribute_source, name, value)
                        for name, value in (("sex", sex), ("site", site))
                        if value is not None
                    ]
                    by_attributes.update(set.intersection(*conditions))
        for group in (
            *by_type.values(),
            *by_record.values(),
            *by_variable.values(),
            *by_acquisition,
        ):
            population.intersection_update(group)
        if age is not None:
            population.intersection_update(by_age)
        if sex is not None or site is not None:
            population.intersection_update(by_attributes)
        if release is not None:
            population.intersection_update(by_release)
        if quality is not None:
            population.intersection_update(by_quality)
        if participant:
            population = {
                pid for pid in population if participant.upper().removeprefix("SUB-") in pid
            }
        criteria = dict(
            require=list(require),
            records=list(records),
            variables=list(variables),
            participant=participant,
            age=age,
            age_source=age_source,
            sex=sex,
            site=site,
            attribute_source=attribute_source,
            allow_reported=allow_reported,
            acquisitions=list(acquisitions),
            release=release,
            quality=quality,
            quality_source=quality_source,
        )
        return Cohort(self, tuple(sorted(population)), snapshots, criteria)

    def files(self, participant_ids, *, snapshots=None, data_types=None, record_ids=None):
        """Iterate associated files and their evidence for the requested participants."""
        snapshots = self.snapshots() if snapshots is None else snapshots
        batches = list(_id_batches(participant_ids))
        types = None if data_types is None else set(data_types)
        records = tuple(sorted(set(record_ids or ())))
        superseded = set(self._superseded_records(snapshots))
        for scope, path in self._paths(snapshots):
            with database.connect(path) as db:
                for batch in batches:
                    sql = (
                        """SELECT DISTINCT f.*,s.record_id,s.provider,s.version,s.access,s.commercial_use,
                        e.participant_id,e.data_type,e.state,e.evidence_type
                        FROM evidence e JOIN files f ON f.id=e.file_id JOIN sources s ON s.id=f.source_id
                        WHERE e.participant_id IN ("""
                        + ",".join("?" for _ in batch)
                        + ")"
                    )
                    if records:
                        sql += " AND s.record_id IN (" + ",".join("?" for _ in records) + ")"
                    for row in db.execute(sql + " ORDER BY f.id", (*batch, *records)):
                        if scope == "bundled" and row["record_id"] in superseded:
                            continue
                        if types is None or row["data_type"] in types:
                            yield {
                                **dict(row),
                                "locator": json.loads(row["locator"]),
                                "detail": json.loads(row["detail"]),
                                "index_scope": scope,
                                "collection_status": "unknown",
                                "release_status": (
                                    "listed" if scope == "public_candidate" else "unknown"
                                ),
                                "quality_status": "unknown",
                            }

    def manifest_root_files(self, record_id, version, scope, snapshots):
        """Read dataset-level paths from the same public manifest as the selected recordings."""
        if scope not in {"public_candidate", "bundled"}:
            return
        with database.connect(self.snapshot_path(scope, snapshots[scope])) as db:
            for row in db.execute(
                """SELECT DISTINCT f.*,s.record_id,s.provider,s.version,s.access,s.commercial_use
                FROM files f JOIN sources s ON s.id=f.source_id
                WHERE s.record_id=? AND s.version=? AND s.origin='manifest' AND f.path NOT LIKE '%/%'
                ORDER BY f.path""",
                (record_id, version),
            ):
                yield {
                    **dict(row), "locator": json.loads(row["locator"]), "detail": json.loads(row["detail"]),
                    "index_scope": scope, "evidence_type": "manifest_path",
                }

    def has_published_manifest(self, record_id, snapshots):
        """Check whether pinned public evidence includes a listing for a resource."""
        for scope, path in self._paths(snapshots):
            if scope == "private":
                continue
            with database.connect(path) as db:
                if db.execute(
                    "SELECT 1 FROM sources WHERE record_id=? AND origin='manifest' LIMIT 1",
                    (record_id,),
                ).fetchone():
                    return True
        return False

    def published_collection(self, record_id, snapshots, *, suffixes=()):
        """Return the files and known participants in one complete published manifest."""
        for scope in ("public_candidate", "bundled"):
            if scope not in snapshots:
                continue
            with database.connect(self.snapshot_path(scope, snapshots[scope])) as db:
                sources = db.execute(
                    "SELECT id,version FROM sources WHERE record_id=? AND origin='manifest'",
                    (record_id,),
                ).fetchall()
                if not sources:
                    continue
                status = next((
                    entry["status"] for entry in database.metadata(db)["coverage"]
                    if entry["record_id"] == record_id
                ), "")
                complete = status in {"indexed", "indexed_older_version"}
                if len(sources) != 1 or not (complete or (suffixes and status == "indexed_partial_tree")):
                    raise ValueError("This source has a partial file listing. Choose a cohort or use the provider.")
                source_id, version = sources[0]
                rows = [
                    {**dict(row), "locator": json.loads(row["locator"]),
                     "detail": json.loads(row["detail"]), "index_scope": scope,
                     "evidence_type": "manifest_path"}
                    for row in db.execute(
                        """SELECT f.*,s.record_id,s.provider,s.version,s.access,s.commercial_use
                        FROM files f JOIN sources s ON s.id=f.source_id
                        WHERE s.id=? ORDER BY f.path""",
                        (source_id,),
                    )
                ]
                ids = {row[0] for row in db.execute(
                    """SELECT DISTINCT e.participant_id,f.path FROM evidence e
                    JOIN files f ON f.id=e.file_id WHERE f.source_id=?""",
                    (source_id,),
                ) if not suffixes or row[1].endswith(suffixes)}
                return version, rows, tuple(sorted(ids))
        raise ValueError("The installed archive has no file listing for this collection. See Source coverage.")

    def participant(self, participant_id, *, snapshots=None):
        """Inspect one participant's observed data, acquisitions, and use evidence."""
        pid = normalize(participant_id)
        if not pid:
            raise ValueError("Unrecognized HBN GUID")
        snapshots = self.snapshots() if snapshots is None else snapshots
        availability = self.availability([pid], snapshots=snapshots)
        if pid not in availability:
            raise KeyError(pid)
        detail = {
            "id": pid,
            "availability": availability[pid],
            "snapshots": snapshots,
            "files": [],
            "attributes": [],
            "acquisitions": [],
            "variables": [],
            "identifiers": [],
            "commercial_use_evidence": [],
        }
        detail["files"] = list(self.files([pid], snapshots=snapshots))
        for scope, path in self._paths(snapshots):
            with database.connect(path) as db:
                for row in db.execute("SELECT * FROM acquisitions WHERE participant_id=?", (pid,)):
                    detail["acquisitions"].append(
                        {**dict(row), "entities": json.loads(row["entities"]), "index_scope": scope}
                    )
                for row in db.execute(
                    """SELECT a.*,s.record_id,s.version FROM attributes a JOIN files f ON f.id=a.file_id
                    JOIN sources s ON s.id=f.source_id WHERE a.participant_id=?""",
                    (pid,),
                ):
                    detail["attributes"].append({**dict(row), "index_scope": scope})
                for row in db.execute(
                    """SELECT e.variable,e.state,e.row_number,e.file_id,s.record_id,s.version,v.definition
                    FROM evidence e JOIN files f ON f.id=e.file_id JOIN sources s ON s.id=f.source_id
                    JOIN variables v ON v.source_id=s.id AND v.name=e.variable WHERE e.participant_id=?""",
                    (pid,),
                ):
                    detail["variables"].append(
                        {
                            **dict(row),
                            "definition": json.loads(row["definition"]),
                            "index_scope": scope,
                        }
                    )
                detail["identifiers"].extend(
                    dict(row)
                    for row in db.execute(
                        "SELECT * FROM identifiers WHERE participant_id=?", (pid,)
                    )
                )
                detail["commercial_use_evidence"].extend(
                    {**dict(row), "index_scope": scope}
                    for row in db.execute(
                        """SELECT p.*,s.record_id,s.version FROM permissions p JOIN files f ON f.id=p.file_id
                    JOIN sources s ON s.id=f.source_id WHERE p.participant_id=?""",
                        (pid,),
                    )
                )
        policies = {row["commercial_use"] for row in detail["commercial_use_evidence"]}
        detail["participant_consent"] = (
            "prohibited"
            if "prohibited" in policies
            else "allowed" if policies == {"allowed"} else "unknown"
        )
        detail["commercial_use_notice"] = (
            "Participant consent does not establish a license for any dataset. Check source and participant restrictions independently."
        )
        return detail

    def load_cohort(self, path):
        """Re-evaluate a saved cohort against its original snapshots and verify membership."""
        document = json.loads(Path(path).read_text(encoding="utf-8"))
        if document.get("schema_version") != 1:
            raise ValueError("Unsupported cohort schema")
        cohort = self.select(snapshots=document["snapshots"], **document["criteria"])
        if list(cohort.participant_ids) != document["participant_ids"]:
            raise ValueError("Cohort membership no longer matches pinned index and criteria")
        return cohort
