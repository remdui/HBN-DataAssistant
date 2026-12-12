"""Build an index from versioned manifests or explicitly described local data.

The builder records positive evidence, not negative assumptions. Missing from
an index is unknown, even when a particular file listing was complete.
"""

import csv
import hashlib
import io
import json
import math
import re
from pathlib import Path

from ..core.archives import archive_members
from ..core.files import safe_relative, sha256
from ..core.provenance import canonical, digest, now
from ..core.source_policy import MANIFEST_ROUTES, PUBLIC_ACCESS, has_public_manifest
from ..providers.urls import public_locator_url
from . import database
from ..core.identity import normalize, path_identity, entities, classify


def record_types(record):
    """Read the data types the catalog permits this resource to establish."""
    types = set(record.get("data_type_ids", []))
    if record["route"] == "instrument":
        types.add("phenotype")
    return types


def _reported_counts(headers, patterns):
    """Resolve published acquisition columns against the exact table header."""
    counts = {}
    for data_type, pattern in patterns.items():
        columns = tuple(column for column in headers if re.fullmatch(pattern, column))
        if not columns:
            raise ValueError(f"No published acquisition columns found for {data_type}")
        counts[data_type] = columns
    return counts


def _has_acquisition_count(row, columns):
    """A positive integer is evidence of a reported acquisition."""
    return any(value.isascii() and value.isdecimal() and int(value) > 0
               for value in (row[column].strip() for column in columns))


class IndexBuilder:
    """Convert cached manifests and authorized local inputs into participant evidence."""

    def __init__(self, repository, store):
        """Bind the builder to a catalog repository and participant snapshot store."""
        self.repository = repository
        self.store = store
        self.catalog = repository.catalog
        self.types = {row["id"] for row in self.catalog.section("data_types")}
        self.primary_suffixes = self.catalog.primary_file_suffixes()

    def _record(self, rid):
        """Look up a catalog resource and reject unresolved competition identities."""
        record = self.catalog.get(rid)
        if record["category"] == "competition" or record["route"] == "competition_listing":
            raise ValueError(
                "Competition identifiers require a verified crosswalk; automatic indexing refused"
            )
        return record

    def _source(self, db, record, provider, version, evidence_id, scope, origin, detail):
        """Record a versioned source and its acquisition and access provenance."""
        sid = digest([record["id"], version, evidence_id, origin])
        profile = self.catalog.section("access_profiles")[record["access"]]
        policy = (
            "prohibited"
            if "prohibited" in (record.get("commercial_use"), profile.get("commercial_use"))
            else "unknown"
        )
        db.execute(
            "INSERT INTO sources VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                sid,
                record["id"],
                provider,
                version,
                evidence_id,
                scope,
                record["access"],
                policy,
                origin,
                canonical(detail),
            ),
        )
        return sid

    @staticmethod
    def _file(db, source_id, path, locator, size, role, detail=None):
        """Record a file once per source and relative path."""
        safe_relative(path)
        fid = digest([source_id, path])
        db.execute(
            "INSERT INTO files VALUES (?,?,?,?,?,?,?)",
            (fid, source_id, path, canonical(locator), size, role, canonical(detail or {})),
        )
        return fid

    @staticmethod
    def _participant(db, source_id, pid, raw, evidence="normalized_guid"):
        """Associate a source identifier with its verified HBN participant."""
        db.execute("INSERT OR IGNORE INTO participants VALUES (?)", (pid,))
        db.execute(
            "INSERT OR IGNORE INTO identifiers VALUES (?,?,?,?)", (pid, source_id, raw, evidence)
        )
        if (
            db.execute(
                "SELECT participant_id FROM identifiers WHERE source_id=? AND source_identifier=?",
                (source_id, raw),
            ).fetchone()[0]
            != pid
        ):
            raise ValueError("Conflicting participant identifier")

    @staticmethod
    def _evidence(db, pid, fid, dtype, evidence_type, state, acquisition=None, row=0, variable=""):
        """Record why a participant and file support a membership or availability claim."""
        db.execute(
            "INSERT OR IGNORE INTO evidence VALUES (?,?,?,?,?,?,?,?)",
            (pid, fid, dtype, acquisition, evidence_type, row, variable, state),
        )

    def _index_path(self, db, source_id, record, path, locator, size, origin, detail=None):
        """Identify the participant and data type that can be established from a path."""
        pid = path_identity(path)
        dtype, role = classify(path, record_types(record), primary_suffixes=self.primary_suffixes)
        fid = self._file(db, source_id, path, locator, size, role, detail)
        if not pid:
            return False, False
        self._participant(
            db, source_id, pid, "sub-" + pid if "sub-" + pid in path else pid, "path_guid"
        )
        # Membership alone does not establish a scan or recording. Even a
        # primary file path is inferred availability, not readable data/QC.
        acquisition = None
        if dtype:
            info = entities(path)
            if dtype in {
                "t1w",
                "t2w",
                "bold",
                "dwi",
                "fmap",
                "native_eeg",
                "bids_eeg",
                "eeg_downsampled",
            }:
                # Never collapse two separate files with absent session/run labels.
                acquisition = digest([source_id, pid, dtype, path])
                db.execute(
                    "INSERT INTO acquisitions VALUES (?,?,?,?,?)",
                    (acquisition, pid, source_id, dtype, canonical(info)),
                )
        self._evidence(
            db,
            pid,
            fid,
            dtype or "",
            origin,
            "file_observed" if dtype else "membership_only",
            acquisition,
        )
        return True, bool(dtype)

    def _coverage(self, snapshot, targets):
        """Describe cached, missing, stale, and unsupported manifests for this build."""
        observations = {row["target"]: row for row in self.repository.observations(snapshot)}
        checks = (
            {row["target"]: row for row in self.repository.status()}
            if snapshot == self.repository.active
            else {}
        )
        coverage = []
        for record in self.catalog.search():
            if record["route"] not in MANIFEST_ROUTES:
                if record_types(record):
                    if record["route"] in (
                        "instrument",
                        "manual_export",
                        "legacy_export",
                        "nitrc_release",
                        "openneuro_snapshot",
                        "http_file",
                        "competition_listing",
                        "s3_object",
                        "provider_listing",
                    ):
                        coverage.append(
                            {"record_id": record["id"], "status": "not_indexed_by_manifest_builder"}
                        )
                continue
            target = record["id"] + ":files"
            row = observations.get(target)
            if targets and record["id"] not in targets:
                status = "not_selected"
            elif record["access"] not in PUBLIC_ACCESS:
                status = "restricted"
            elif row is None:
                status = "not_discovered"
            else:
                status = "indexed"
            # A newer lightweight observation does not invalidate older evidence,
            # but the index must disclose that its file listing may be stale.
            latest = observations.get(record["id"])
            if row and latest and status == "indexed":
                old_version = row["metadata"].get("version") or row["metadata"].get("commit")
                new_version = latest["metadata"].get("version") or latest["metadata"].get("commit")
                if old_version and new_version and old_version != new_version:
                    status = "indexed_older_version"
            if row and row["metadata"].get("submodules") and status.startswith("indexed"):
                status = "indexed_partial_tree"
            entry = {"record_id": record["id"], "target": target, "status": status}
            if target in checks and checks[target]["error"]:
                entry["latest_check_error"] = checks[target]["error"]
                entry["latest_check_at"] = checks[target]["checked_at"]
            coverage.append(entry)
        return observations, coverage

    def build_public(
        self,
        *,
        snapshot=None,
        targets=None,
        participant_tables=False,
        metadata_tables=(),
        client=None,
        progress=None,
        cancelled=None,
        activate=True,
    ):
        """Index stored public manifests; no network or data downloads.

        Public candidate means public-source input, not redistribution approval.
        A release artifact requires a separate explicit review for each source.
        """
        snapshot = snapshot or self.repository.active
        # Catalog snapshots of a different baseline cannot be interpreted with
        # the current scientific definitions.
        if self.repository.baseline(snapshot) != {
            key: self.catalog.section(key) for key in self.catalog.sections
        }:
            raise ValueError("Catalog snapshot belongs to a different baseline")
        if targets is not None:
            targets = set(targets)
            for rid in targets:
                record = self._record(rid)
                if not has_public_manifest(record):
                    raise ValueError(f"No supported public manifest for {rid}")
        observations, coverage = self._coverage(snapshot, targets)
        if participant_tables or metadata_tables:
            from ..providers.http import HTTPClient

            client = client or HTTPClient(max_bytes=64 * 1024**2)
        table_specs = []
        scope = "public_candidate"
        cancelled = cancelled or (lambda: False)
        with self.store.staging(scope) as path:
            with database.connect(path, readonly=False) as db:
                database.initialize(
                    db,
                    {
                        "scope": scope,
                        "schema_version": database.SCHEMA_VERSION,
                        "catalog_snapshot": snapshot,
                        "catalog_baseline": self.catalog.fingerprint,
                        "created_at": now(),
                        "coverage": coverage,
                    },
                )
                for item in coverage:
                    if not item["status"].startswith("indexed"):
                        continue
                    if cancelled():
                        raise InterruptedError("Index build cancelled")
                    rid = item["record_id"]
                    if progress:
                        progress(rid)
                    record = self._record(rid)
                    obs = observations[item["target"]]
                    stats, participant_table = self._index_manifest(
                        db, snapshot, record, obs, item["status"], cancelled
                    )
                    item.update(stats)
                    if participant_tables and participant_table is not None:
                        table_specs.append(participant_table)
                for spec in metadata_tables:
                    record = self._record(spec["record_id"])
                    if (
                        record["route"] != "http_file"
                        or record["access"] not in PUBLIC_ACCESS
                        or "participant_metadata" not in record.get("data_type_ids", [])
                    ):
                        raise ValueError(
                            "Only curated public participant metadata files may be selected"
                        )
                    table_specs.append(
                        (
                            record,
                            "content-hash",
                            {
                                "relative_path": record["url"].rsplit("/", 1)[-1],
                                "locator": {"kind": "http", "url": record["url"]},
                            },
                            spec,
                        )
                    )
                for record, version, row, spec in table_specs:
                    if cancelled():
                        raise InterruptedError("Index build cancelled")
                    if progress:
                        progress(record["id"] + " (participant table)")
                    db.execute("SAVEPOINT public_table")
                    try:
                        entry = self._public_table(
                            db, record, version, row, spec, client, cancelled
                        )
                    except InterruptedError:
                        raise
                    except Exception as exc:
                        db.execute("ROLLBACK TO public_table")
                        entry = {
                            "record_id": record["id"],
                            "status": "public_table_failed",
                            "error": f"{type(exc).__name__}: {str(exc)[:240]}",
                        }
                    finally:
                        db.execute("RELEASE public_table")
                    coverage.append(entry)
                db.execute(
                    "UPDATE metadata SET value=? WHERE key=?", (canonical(coverage), "coverage")
                )
                if not db.execute("SELECT 1 FROM participants LIMIT 1").fetchone():
                    failures = [r["error"] for r in coverage if r.get("error")]
                    message = "No participant IDs found. Discover and apply file inventories first."
                    if failures:
                        message += " Public table errors: " + "; ".join(failures)
                    raise ValueError(message)
                if cancelled():
                    raise InterruptedError("Index build cancelled")
            return self.store.publish(scope, path, activate=activate)

    def _index_manifest(self, db, snapshot, record, observation, status, cancelled):
        """Record one cached inventory and identify its optional participant table."""
        metadata = observation["metadata"]
        version = (
            metadata.get("version") or metadata.get("commit") or "listing-" + observation["id"]
        )
        source = self._source(
            db,
            record,
            observation["provider"],
            version,
            observation["id"],
            status,
            "manifest",
            {
                "target": observation["target"],
                "source": observation["source"],
                "observed_at": observation["observed_at"],
                "metadata": metadata,
            },
        )
        count = linked = typed = 0
        participant_table = None
        for row in self.repository.files(observation["target"], snapshot):
            if cancelled():
                raise InterruptedError("Index build cancelled")
            if row.get("dua_required") or row["locator"]["kind"] not in (
                "http",
                "s3",
                "repository",
            ):
                raise ValueError("Restricted or unsupported manifest entry")
            path = row["relative_path"]
            detail = {
                key: value
                for key, value in row.items()
                if key not in ("relative_path", "locator", "size_bytes", "record_id")
            }
            has_participant, has_type = self._index_path(
                db,
                source,
                record,
                path,
                row["locator"],
                row.get("size_bytes"),
                "manifest_path",
                detail,
            )
            if observation["provider"] in ("nemar", "s3") and path == "participants.tsv":
                participant_table = (record, version, row, {"id_column": "participant_id"})
            count += 1
            linked += has_participant
            typed += has_type
        if count != observation["file_count"]:
            raise ValueError(f"Manifest count changed for {record['id']}")
        return {"files": count, "linked_files": linked, "typed_files": typed}, participant_table

    def _public_table(self, db, record, version, file, spec, client, cancelled):
        """Fetch only a small, explicitly recognized participant metadata table.

        The public index stores membership and configured positive flags only,
        never demographic or clinical values. A table observation requires its
        own redistribution review, independent of the manifest observation.
        """
        url = public_locator_url(file["locator"])
        raw = client.get(url)
        if len(raw) > 64 * 1024**2 or (
            file.get("size_bytes") is not None and len(raw) != file["size_bytes"]
        ):
            raise ValueError("Unexpected participant table size")
        checksum = hashlib.sha256(raw).hexdigest()
        if file.get("sha256") and checksum != file["sha256"].lower():
            raise ValueError("Participant table checksum mismatch")
        if version == "content-hash":
            version = "sha256-" + checksum
        flags = spec.get("availability_columns", {})
        count_patterns = spec.get("availability_counts", {})
        if (set(flags) | set(count_patterns)) - self.types:
            raise ValueError("Unknown metadata flag data type")
        consent = spec.get("commercial_use")
        if consent:
            contract = record.get("data_contract", {})
            column = contract.get("commercial_use_column", "Commercial_Use")
            if (
                contract.get("grain") != "participant_availability"
                or column not in contract.get("documented_columns", ())
                or consent.get("column") != column
            ):
                raise ValueError(
                    "Public commercial-use mapping must match the column documented in the catalog"
                )
        if consent and set(consent["values"].values()) - {"allowed", "prohibited", "unknown"}:
            raise ValueError("Invalid commercial-use mapping")
        identifier = spec["id_column"]
        rows = csv.DictReader(
            io.StringIO(raw.decode("utf-8-sig")),
            delimiter="\t" if file["relative_path"].endswith(".tsv") else ",",
        )
        headers = rows.fieldnames or []
        counts = _reported_counts(headers, count_patterns)
        required = (
            {identifier}
            | {flag["column"] for flag in flags.values()}
            | ({consent["column"]} if consent else set())
        )
        if len(headers) != len(set(headers)) or not required <= set(headers):
            raise ValueError("Participant table headers differ from configured fields")
        sid = self._source(
            db,
            record,
            record["provider"],
            version,
            digest([url, checksum, spec]),
            "public_table_rows",
            "public_table",
            {
                "source": url,
                "sha256": checksum,
                "id_column": identifier,
                "availability_columns": flags,
                "availability_count_columns": counts,
                "commercial_use_mapping": consent,
                "observed_at": now(),
            },
        )
        fid = self._file(
            db, sid, file["relative_path"], file["locator"], len(raw), "table", {"sha256": checksum}
        )
        typed_table = "participant_metadata" in record.get("data_type_ids", ())
        valid = skipped = 0
        for i, row in enumerate(rows, 1):
            if cancelled():
                raise InterruptedError("Index build cancelled")
            if None in row or any(v is None for v in row.values()):
                raise ValueError(f"Malformed participant table row {i}")
            raw_id = row[identifier].strip()
            pid = normalize(raw_id)
            if not pid:
                skipped += 1
                continue
            valid += 1
            self._participant(db, sid, pid, raw_id)
            self._evidence(
                db, pid, fid, "participant_metadata" if typed_table else "", "public_table_row",
                "row_observed" if typed_table else "membership_only", row=i,
            )
            if consent:
                code = consent["values"].get(row[consent["column"]].strip(), "unknown")
                db.execute("INSERT INTO permissions VALUES (?,?,?,?)", (pid, fid, i, code))
            reported = {
                dtype for dtype, flag in flags.items()
                if row[flag["column"]].strip() in {str(v) for v in flag["positive_values"]}
            }
            reported.update(dtype for dtype, columns in counts.items() if _has_acquisition_count(row, columns))
            for dtype in sorted(reported):
                self._evidence(db, pid, fid, dtype, "metadata_flag", "reported_available", row=i)
        if not valid:
            raise ValueError("Participant table contains no recognized HBN GUIDs")
        return {
            "record_id": record["id"],
            "status": "public_table_rows",
            "valid_rows": valid,
            "unresolved_rows": skipped,
        }

    def build_private(
        self, specifications, *, listings=(), progress=None, cancelled=None, activate=True
    ):
        """Index local folders, archives or tables into a separate private snapshot.

        Each specification identifies an HBN catalog resource and an explicit
        input path. Tables also require a verified identifier column and, for
        variable availability, explicit missing codes. No values are copied
        except explicitly selected age/sex/site/QC attributes.
        """
        cancelled = cancelled or (lambda: False)
        scope = "private"
        with self.store.staging(scope) as path:
            with database.connect(path, readonly=False) as db:
                database.initialize(
                    db,
                    {
                        "scope": scope,
                        "schema_version": database.SCHEMA_VERSION,
                        "catalog_snapshot": self.repository.active,
                        "catalog_baseline": self.catalog.fingerprint,
                        "created_at": now(),
                        "coverage": [],
                    },
                )
                coverage = []
                for listing in listings:
                    if cancelled():
                        raise InterruptedError("Archive build cancelled")
                    coverage.append(self._archive_listing(db, listing, cancelled))
                for spec in specifications:
                    if cancelled():
                        raise InterruptedError("Index build cancelled")
                    record = self._record(spec["record_id"])
                    root = Path(spec["path"]).expanduser().resolve(strict=True)
                    if progress:
                        progress(record["id"])
                    if spec.get("kind") == "table":
                        coverage.append(self._table(db, record, root, spec, cancelled))
                    elif spec.get("kind") == "files":
                        coverage.append(self._local_files(db, record, root, spec, cancelled))
                    else:
                        raise ValueError("Local input kind must be table or files")
                db.execute(
                    "UPDATE metadata SET value=? WHERE key=?", (canonical(coverage), "coverage")
                )
                if not db.execute("SELECT 1 FROM participants LIMIT 1").fetchone():
                    raise ValueError("No recognized participant identifiers in local inputs")
            return self.store.publish(scope, path, activate=activate)

    def _archive_listing(self, db, listing, cancelled):
        """Record listing or table evidence collected for the offline participant archive."""
        record = self._record(listing["record_id"])
        source = self._source(
            db,
            record,
            record["provider"],
            listing["version"],
            digest(listing),
            "archive_evidence",
            listing["origin"],
            {"checked_at": listing["checked_at"]},
        )
        files = {}
        for item in listing["entries"]:
            if cancelled():
                raise InterruptedError("Archive build cancelled")
            pid = item["participant"]
            if normalize(pid) != pid:
                raise ValueError("Invalid participant in archive evidence")
            path = item["path"]
            if path not in files:
                files[path] = self._file(
                    db,
                    source,
                    path,
                    item["locator"],
                    item.get("size"),
                    item["role"],
                    item.get("detail"),
                )
            self._participant(db, source, pid, pid)
            evidence = item["state"]
            types = set(item.get("types", ())) & record_types(record)
            for dtype in types or ("",):
                self._evidence(db, pid, files[path], dtype, listing["origin"], evidence)
            for row, age in enumerate(item.get("ages", ()), 1):
                db.execute(
                    "INSERT INTO attributes VALUES (?,?,?,?,?)",
                    (pid, files[path], row, "age", str(age)),
                )
        return {
            "record_id": record["id"],
            "status": listing["origin"],
            "participants": len({item["participant"] for item in listing["entries"]}),
            "files": len(files),
        }

    def _local_files(self, db, record, root, spec, cancelled):
        # Store a metadata fingerprint, not a purported content checksum. Do not
        # follow symlinks: a DataLad annex link is not necessarily local content.
        """Record a stable local file listing and optional archive member evidence."""
        if root.is_dir():
            paths = [
                p
                for p in root.rglob("*")
                if p.is_file()
                and not p.is_symlink()
                and not any(part.startswith(".") for part in p.relative_to(root).parts)
            ]
            base = root.parent if path_identity(root.name) else root
        else:
            paths, base = [root], root.parent
        files = sorted(
            (p.relative_to(base).as_posix(), p.stat().st_size, p.stat().st_mtime_ns) for p in paths
        )
        evidence_id = digest([str(base), files, bool(spec.get("archives"))])
        version = spec.get("version") or "local-listing-" + evidence_id
        sid = self._source(
            db,
            record,
            record["provider"],
            version,
            evidence_id,
            "local_listing",
            "local",
            {"root": str(base)},
        )
        linked = typed = members = 0
        for rel, size, mtime in files:
            if cancelled():
                raise InterruptedError("Index build cancelled")
            full = base / rel
            if full.is_symlink() or full.stat().st_mtime_ns != mtime or full.stat().st_size != size:
                raise ValueError(f"Local file changed while indexing: {rel}")
            locator = {"kind": "local", "path": rel}
            a, b = self._index_path(
                db, sid, record, rel, locator, size, "local_path", {"mtime_ns": mtime}
            )
            linked += a
            typed += b
            if spec.get("archives") and rel.lower().endswith((".zip", ".tar", ".tar.gz", ".tgz")):
                for name, length in archive_members(full):
                    if cancelled():
                        raise InterruptedError("Index build cancelled")
                    virtual = rel + "/" + name
                    a, b = self._index_path(
                        db,
                        sid,
                        record,
                        virtual,
                        {"kind": "local_archive_member", "archive": rel, "member": name},
                        length,
                        "archive_header",
                    )
                    linked += a
                    typed += b
                    members += 1
        return {
            "record_id": record["id"],
            "status": "local_listing",
            "files": len(files),
            "archive_members": members,
            "linked_files": linked,
            "typed_files": typed,
        }

    def _table(self, db, record, path, spec, cancelled):
        """Index table membership and configured metadata using explicit column mappings."""
        if path.suffix.lower() not in (".csv", ".tsv"):
            raise ValueError(
                "Table indexing supports CSV and TSV; convert other formats explicitly"
            )
        dtype = spec.get("data_type")
        if dtype not in self.types or dtype not in record_types(record):
            raise ValueError("Explicit table data_type must match the catalog resource")
        identifier = spec["id_column"]
        variables = spec.get("variables", {})
        if variables != "all" and not isinstance(variables, dict):
            raise ValueError("variables must be a mapping or the string all")
        dictionary_hash = sha256(spec["dictionary"]["path"]) if spec.get("dictionary") else None
        dictionary = load_dictionary(spec["dictionary"]) if spec.get("dictionary") else {}
        if dictionary_hash and sha256(spec["dictionary"]["path"]) != dictionary_hash:
            raise ValueError("Codebook changed during indexing")
        mapping = spec.get("identifier_mapping", {})
        for raw, entry in mapping.items():
            pid = normalize(entry.get("participant_id", ""))
            if (
                not pid
                or not isinstance(entry.get("evidence"), str)
                or not entry["evidence"].strip()
            ):
                raise ValueError(
                    "Explicit identifier mappings require a canonical GUID and documented evidence"
                )
            if normalize(raw) not in (None, pid):
                raise ValueError("Explicit mapping conflicts with an existing HBN GUID")
        attributes = spec.get("attributes", {})
        flags = spec.get("availability_columns", {})
        consent = spec.get("commercial_use")
        if consent and set(consent["values"].values()) - {"allowed", "prohibited", "unknown"}:
            raise ValueError("Invalid commercial-use mapping")
        if set(attributes) - {"age", "sex", "site", "quality", "commercial_use"}:
            raise ValueError("Unsupported attribute; clinical measurement values are not copied")
        if not set(flags) <= self.types:
            raise ValueError("Unknown availability data type")
        if variables and "missing_codes" not in spec:
            raise ValueError("Specify instrument missing_codes explicitly (empty list is allowed)")
        missing = {str(v).strip() for v in spec.get("missing_codes", [])} | {""}
        checksum = sha256(path)
        version = spec.get("version") or "sha256-" + checksum
        sid = self._source(
            db,
            record,
            record["provider"],
            version,
            digest([checksum, spec, dictionary_hash]),
            "table_rows",
            "local",
            {
                "root": str(path.parent),
                "sha256": checksum,
                "id_column": identifier,
                "missing_codes": sorted(missing),
                "attributes": attributes,
                "availability_columns": flags,
                "dictionary_sha256": dictionary_hash,
            },
        )
        fid = self._file(
            db, sid, path.name, {"kind": "local", "path": path.name}, path.stat().st_size, "table"
        )
        valid = skipped = 0
        with path.open(encoding=spec.get("encoding", "utf-8-sig"), newline="") as stream:
            rows = csv.DictReader(
                stream,
                delimiter=spec.get("delimiter", "\t" if path.suffix.lower() == ".tsv" else ","),
            )
            headers = rows.fieldnames or []
            excluded = (
                {identifier}
                | set(attributes.values())
                | {f["column"] for f in flags.values()}
                | set(spec.get("exclude_columns", []))
                | ({consent["column"]} if consent else set())
            )
            if variables == "all":
                variables = {
                    name: dict(dictionary.get(name, {})) for name in headers if name not in excluded
                }
            else:
                variables = {
                    name: {**dictionary.get(name, {}), **definition}
                    for name, definition in variables.items()
                }
            required = (
                {identifier}
                | set(variables)
                | set(attributes.values())
                | {f["column"] for f in flags.values()}
                | ({consent["column"]} if consent else set())
            )
            if len(headers) != len(set(headers)) or not required <= set(headers):
                raise ValueError("Missing or duplicate table headers; verify the export schema")
            for name, definition in variables.items():
                if not isinstance(definition, dict):
                    raise ValueError("Variable definitions must be JSON objects")
                db.execute(
                    "INSERT INTO variables VALUES (?,?,?)", (sid, name, canonical(definition))
                )
            for row_number, row in enumerate(rows, 1):
                if cancelled():
                    raise InterruptedError("Index build cancelled")
                if None in row or any(v is None for v in row.values()):
                    raise ValueError(f"Malformed table row {row_number}")
                raw = row[identifier].strip()
                pid = normalize(raw)
                evidence = "normalized_guid"
                if raw in mapping:
                    pid = normalize(mapping[raw]["participant_id"])
                    evidence = mapping[raw]["evidence"]
                if not pid:
                    skipped += 1
                    db.execute(
                        "INSERT INTO unresolved_identifiers VALUES (?,?,?,?)",
                        (sid, fid, row_number, raw),
                    )
                    continue
                valid += 1
                self._participant(db, sid, pid, raw, evidence)
                self._evidence(db, pid, fid, dtype, "table_row", "row_observed", row=row_number)
                if consent:
                    code = consent["values"].get(row[consent["column"]].strip(), "unknown")
                    db.execute(
                        "INSERT INTO permissions VALUES (?,?,?,?)", (pid, fid, row_number, code)
                    )
                for name, definition in variables.items():
                    codes = missing | {str(v).strip() for v in definition.get("missing_codes", [])}
                    present = row[name].strip() not in codes
                    self._evidence(
                        db,
                        pid,
                        fid,
                        dtype,
                        "table_cell",
                        "value_present" if present else "value_missing",
                        row=row_number,
                        variable=name,
                    )
                for name, column in attributes.items():
                    value = row[column].strip()
                    if value not in missing:
                        if name == "age":
                            number = float(value)
                            if not math.isfinite(number) or not 0 <= number <= 120:
                                raise ValueError(
                                    f"Invalid age in row {row_number}; age must be in years"
                                )
                        db.execute(
                            "INSERT INTO attributes VALUES (?,?,?,?,?)",
                            (pid, fid, row_number, name, value),
                        )
                for flagged_type, flag in flags.items():
                    if row[flag["column"]].strip() in {str(v) for v in flag["positive_values"]}:
                        self._evidence(
                            db,
                            pid,
                            fid,
                            flagged_type,
                            "metadata_flag",
                            "reported_available",
                            row=row_number,
                        )
        if sha256(path) != checksum:
            raise ValueError("Table changed during indexing")
        return {
            "record_id": record["id"],
            "status": "table_rows",
            "valid_rows": valid,
            "unresolved_rows": skipped,
            "variables": len(variables),
        }


def load_dictionary(spec):
    """Parse an explicitly mapped CSV/TSV codebook; do not infer definitions."""
    path = Path(spec["path"])
    if path.suffix.lower() not in (".csv", ".tsv"):
        raise ValueError("Convert codebooks to CSV or TSV before indexing")
    with path.open(encoding=spec.get("encoding", "utf-8-sig"), newline="") as stream:
        rows = csv.DictReader(stream, delimiter="\t" if path.suffix.lower() == ".tsv" else ",")
        fields = spec.get("fields", {})
        required = {spec["name_column"]} | set(fields.values())
        if not required <= set(rows.fieldnames or []):
            raise ValueError("Codebook columns do not match specification")
        result = {}
        for row in rows:
            name = row[spec["name_column"]].strip()
            if not name or name in result:
                raise ValueError("Blank or duplicate codebook variable name")
            result[name] = {key: row[column] for key, column in fields.items() if row[column]}
        return result


def load_local_specifications(path):
    """Resolve input and codebook paths relative to a local JSON specification."""
    path = Path(path).resolve()
    specs = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(specs, list) or not specs:
        raise ValueError("Local indexing specification must be a nonempty JSON list")
    for spec in specs:
        spec["path"] = str((path.parent / Path(spec["path"]).expanduser()).resolve())
        if spec.get("dictionary"):
            spec["dictionary"]["path"] = str(
                (path.parent / Path(spec["dictionary"]["path"]).expanduser()).resolve()
            )
    return specs
