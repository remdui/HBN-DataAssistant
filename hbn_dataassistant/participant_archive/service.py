"""Build and query the archive without keeping research downloads."""

from contextlib import contextmanager, closing
from dataclasses import asdict, replace
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

from ..core.archives import archive_members
from ..core.discovery import Discovery
from ..core.files import atomic_json
from ..core.identity import classify, normalize, path_identity
from ..core.repository import CatalogRepository
from ..core.source_policy import has_public_manifest
from ..participants import Cohort, ParticipantIndex
from ..participants.indexing import record_types
from ..research.download_plan import public_listing
from ..research.downloads import Downloader
from ..research.filters import rules_by_table
from . import release
from .field_tables import FieldTables, PUBLIC_SOURCE_PREFIX
from .listings import PUBLIC_AGE_SOURCE, release_listing


def observed_resource_labels(coverage):
    """Distinguish observed participant membership from source documentation."""
    labels = {
        "release_archive": "Participant archives listed",
        "public_table_rows": "Table rows observed",
        "metadata_table": "Table rows observed",
        "indexed_archive_directory": "Recordings observed in the shared ZIP",
    }
    return {
        row["record_id"]: labels.get(row["status"], "Participant files observed")
        for row in coverage if row["status"] in labels or row.get("linked_files", 0)
    }


class ParticipantArchive:
    """A local record of HBN participants, observations and download locations."""

    def __init__(self, application):
        self.application = application
        self.catalog = application.catalog
        self.root = application.settings.data_dir / "participant-archive"
        self._index = None
        self.field_tables = FieldTables(self.catalog, self.root, audit=application.file_audit)

    @property
    def index(self):
        """Open the archive database in the configured data directory."""
        if self._index is None:
            self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
            repository = CatalogRepository(self.root / "sources.sqlite3", self.catalog)
            self._index = ParticipantIndex(
                repository,
                self.root / "snapshots",
                bundled_directory=self.root / "bundled",
                snapshot_selector=lambda: self._state().get("snapshots"),
            )
        return self._index

    def _state(self):
        path = self.root / "active-archive.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}

    def needs_initialization(self):
        """Detect a new installation or a release that explicitly changes the knowledge format."""
        state = self._state()
        return (
            state.get("generation") != release.generation()
            or state.get("catalog") != self.catalog.fingerprint
        )

    def initialize(self, *, progress=None, cancelled=lambda: False):
        """Install the offline seed and rebuild local evidence once per required generation."""
        if not self.needs_initialization():
            return self.status()
        with self._writer():
            return self._initialize(progress, cancelled)

    def _initialize(self, progress, cancelled):
        if not self.needs_initialization():
            return self.status()
        if progress:
            progress("Preparing the offline participant archive…")
        snapshots = self.index.snapshots(include_private=True)
        seed = release.install_seed(self.index, snapshots.pop("bundled", None))
        if seed:
            snapshots["bundled"] = seed
        return self._rebuild(progress, cancelled, snapshots=snapshots)

    @property
    def sources_path(self):
        """Keep downloaded listing evidence separate from the query database."""
        return self.root / "listings.json"

    def _listings(self):
        return (
            json.loads(self.sources_path.read_text(encoding="utf-8"))
            if self.sources_path.is_file()
            else {}
        )

    def records(self):
        """Return source records the collector can check with a supported reader."""
        return [
            record
            for record in self.catalog.search()
            if has_public_manifest(record)
            or self.field_tables.supports(record)
            or self.application.nitrc.supports_release(record)
        ]

    def _collect(self, record, *, signed_in, progress, cancelled):
        if has_public_manifest(record):
            repository = self.index.repository
            report = Discovery(self.catalog).check(
                repository.active,
                inventory=True,
                targets=[record["id"]],
                progress=progress,
                cancelled=cancelled,
            )
            repository.apply(report)
            if report.errors:
                raise ValueError(next(iter(report.errors.values())))
            return None
        if self.field_tables.supports(record):
            return self.field_tables.download(record["id"])
        return release_listing(self.application.nitrc, record, signed_in=signed_in)

    @contextmanager
    def _writer(self):
        """Prevent a second CLI or desktop update from overwriting source observations."""
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.root / "archive-write.sqlite3", timeout=0)) as lock:
            try:
                lock.execute("BEGIN IMMEDIATE")
            except sqlite3.OperationalError as exc:
                if getattr(exc, "sqlite_errorcode", None) != sqlite3.SQLITE_BUSY:
                    raise
                raise ValueError("An archive update is already running.") from exc
            yield

    def update(
        self, *, targets=(), refresh=False, signed_in=False, progress=None, cancelled=lambda: False
    ):
        """Check sources independently, retaining earlier evidence if a provider fails."""
        with self._writer():
            if self.needs_initialization():
                self._initialize(progress, cancelled)
            return self._update(targets, refresh, signed_in, progress, cancelled)

    def _update(self, targets, refresh, signed_in, progress, cancelled):
        cache = self._listings()
        repository = self.index.repository
        existing = {row["target"] for row in repository.observations()}
        available = {record["id"]: record for record in self.records()}
        errors_path = self.root / "scan-errors.json"
        errors = (
            json.loads(errors_path.read_text(encoding="utf-8")) if errors_path.is_file() else {}
        )
        # A broad bucket listing can take far longer than a release page or a
        # participant table. Finish those independent sources first.
        default = sorted(
            available, key=lambda rid: (available[rid]["route"] == "s3_prefix", rid == "raw_s3")
        )
        selected = tuple(dict.fromkeys(targets or default))
        unsupported = set(selected) - available.keys()
        if unsupported:
            raise ValueError(f"No archive reader for {', '.join(sorted(unsupported))}.")
        for rid in selected:
            if cancelled():
                raise InterruptedError("Archive update cancelled.")
            if not refresh and rid not in errors and (rid in cache or rid + ":files" in existing):
                record = available[rid]
                if not self.field_tables.supports(record) or self.field_tables.has_values(rid):
                    continue
            if progress:
                progress(available[rid]["name"])
            try:
                result = self._collect(
                    available[rid], signed_in=signed_in, progress=progress, cancelled=cancelled
                )
            except InterruptedError:
                raise
            except (OSError, ValueError, KeyError) as error:
                errors[rid] = str(error)
            else:
                errors.pop(rid, None)
                if result:
                    if result["version"] == cache.get(rid, {}).get("version"):
                        cache[rid]["checked_at"] = result["checked_at"]
                    else:
                        cache[rid] = result
                    atomic_json(self.sources_path, cache)
            atomic_json(errors_path, errors)
        return self._rebuild(progress, cancelled)

    def rebuild(self, *, progress=None, cancelled=lambda: False):
        """Rebuild the searchable archive from local evidence without accessing providers."""
        with self._writer():
            if self.needs_initialization():
                return self._initialize(progress, cancelled)
            return self._rebuild(progress, cancelled)

    def observe_public_tables(self, listings, *, progress=None, cancelled=lambda: False):
        """Publish membership from inspected public tables without keeping their raw files."""
        with self._writer():
            saved = self._listings()
            changed = False
            for listing in listings:
                rid = listing["record_id"]
                if saved.get(rid, {}).get("version") != listing["version"]:
                    saved[rid] = listing
                    changed = True
            if not changed:
                return
            atomic_json(self.sources_path, saved)
            if self.needs_initialization():
                self._initialize(progress, cancelled)
            else:
                self._rebuild(progress, cancelled)

    def _rebuild(self, progress, cancelled, *, snapshots=None):
        index = self.index
        current = index.snapshots(include_private=True)
        next_snapshots = dict(current if snapshots is None else snapshots)
        known = self._known_participants() | set(
            index.select(include_private=True, snapshots=current).participant_ids
        )
        supported = {record["id"] for record in self.records()}
        cache = {rid: listing for rid, listing in self._listings().items() if rid in supported}
        if any(row["target"].endswith(":files") for row in index.repository.observations()):
            next_snapshots["public_candidate"] = index.build(
                progress=progress, cancelled=cancelled, activate=False
            )
        elif self._state().get("catalog", self.catalog.fingerprint) != self.catalog.fingerprint:
            next_snapshots.pop("public_candidate", None)
        if cache:
            next_snapshots["private"] = index.index_local(
                (), listings=cache.values(), progress=progress, cancelled=cancelled, activate=False
            )
        if cancelled():
            raise InterruptedError("Archive preparation cancelled.")
        known.update(index.select(include_private=True, snapshots=next_snapshots).participant_ids)
        atomic_json(
            self.root / "active-archive.json",
            {
                "generation": release.generation(),
                "catalog": self.catalog.fingerprint,
                "snapshots": next_snapshots,
                "known_participants": sorted(known),
            },
        )
        return self.status()

    def _known_participants(self):
        if (participants := self._state().get("known_participants")) is not None:
            return set(participants)
        path = self.root / "known-participants.json"
        return set(json.loads(path.read_text(encoding="utf-8"))) if path.is_file() else set()

    def status(self):
        """Report observed coverage, missing readers and source failures."""
        reports = self.index.status(include_private=True)
        coverage = {}
        for report in sorted(reports, key=lambda report: report["scope"] != "bundled"):
            for row in report["coverage"]:
                if row["record_id"] not in coverage or row["status"] not in (
                    "not_indexed_by_manifest_builder",
                    "not_discovered",
                    "restricted",
                    "not_selected",
                ):
                    coverage[row["record_id"]] = row
        path = self.root / "scan-errors.json"
        errors = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        supported = {record["id"] for record in self.records()}
        for rid, row in coverage.items():
            if row["status"] in {"not_indexed_by_manifest_builder", "not_discovered", "restricted"}:
                row["status"] = "not_checked" if rid in supported else "no_reader"
        return {
            "directory": str(self.root),
            "participants": len(self._known_participants()),
            "knowledge_generation": self._state().get("generation"),
            "coverage": [
                {
                    "record_id": record["id"],
                    "status": "not_checked" if record["id"] in supported else "no_reader",
                    **coverage.get(record["id"], {}),
                    **({"last_error": errors[record["id"]]} if record["id"] in errors else {}),
                }
                for record in self.catalog.search()
                if record.get("data_type_ids") or record["id"] in supported
            ],
        }

    def observed_resources(self):
        """Return resource IDs with participant or file evidence in the installed archive."""
        return observed_resource_labels(self.initialize()["coverage"])

    def measurement_coverage(self):
        """Count participants with observed or reported evidence for each measurement."""
        self.initialize()
        snapshots = self.index.snapshots(include_private=True)
        coverage = {}
        for measurements in self.index.availability(snapshots=snapshots).values():
            for name, states in measurements.items():
                item = coverage.setdefault(name, {"observed": 0, "reported_only": 0})
                state = "observed" if set(states) - {"reported_available"} else "reported_only"
                item[state] += 1
        return coverage

    def select(self, *, participant=None, require=(), records=(), modalities=(), filters=(), age=None,
               check_listings=False, include_reported=True, progress=None):
        """Combine archive availability with conditions on approved workspace tables."""
        require, modalities = tuple(require), tuple(modalities)
        records = tuple(dict.fromkeys(records))
        types = {row["id"]: row["modality"] for row in self.catalog.section("data_types")}
        if unknown := set(require) - types.keys():
            raise ValueError(f"Unknown measurements: {', '.join(sorted(unknown))}.")
        if unknown := set(modalities) - set(types.values()):
            raise ValueError(f"Unknown modalities: {', '.join(sorted(unknown))}.")
        if self.needs_initialization():
            self.initialize()
        snapshots = self.index.snapshots(include_private=True)
        indexed, live = self._selection_sources(records, snapshots, check_listings)
        cohort = self.index.select(
            participant=participant,
            require=() if live else require,
            records=indexed,
            snapshots=snapshots,
            allow_reported=include_reported,
            age=age,
            age_source=PUBLIC_AGE_SOURCE if age is not None else None,
        )
        filters = tuple(filters)
        available = set(cohort.participant_ids)
        query = (participant or "").upper().removeprefix("SUB-")
        if not (require or indexed or modalities or filters or age is not None):
            available.update(pid for pid in self._known_participants() if query in pid)
        versions = {}
        live_measurements = {}
        for rid in live:
            record = self.catalog.get(rid)
            if progress:
                progress(f"Checking the public file list for {record['name']}…")
            version, _, rows = public_listing(self.catalog, record, progress=progress)
            observed = self._listing_members(rows, record, types, live_measurements, require or modalities)
            if not indexed and age is None and not versions:
                available.update(pid for pid in observed if query in pid)
            available.intersection_update(observed)
            versions[rid] = version
        if modalities or (live and require):
            availability = self.index.availability(available, snapshots=snapshots)
            for dtype, ids in live_measurements.items():
                for pid in ids & available:
                    availability.setdefault(pid, {}).setdefault(dtype, []).append("file_observed")
            for dtype in require if live else ():
                matches = {
                    pid for pid, row in availability.items()
                    if self._matches_evidence(row.get(dtype, ()), include_reported)
                }
                available.intersection_update(matches)
            for modality in modalities:
                matched = {
                    pid
                    for pid, row in availability.items()
                    if any(types.get(dtype) == modality and self._matches_evidence(states, include_reported)
                           for dtype, states in row.items())
                }
                # A published native archive establishes availability of the bundle.
                # A specific scan requirement still needs observed file evidence.
                matched.update(self.index.release_members(modality, cohort.snapshots))
                available.intersection_update(matched)
        sources = self._apply_field_conditions(
            available, filters, include_table_ids=not (require or records or modalities or age is not None),
            participant=participant,
        )
        return replace(
            cohort,
            participant_ids=tuple(sorted(available)),
            criteria={
                **cohort.criteria,
                "require": list(require),
                "records": list(records),
                "live_resource_versions": versions,
                "archive_selection": True,
                "age": list(age) if age is not None else None,
                "modalities": list(modalities),
                "table_filters": [asdict(rule) for rule in filters],
                "table_fingerprints": sources,
            },
        )

    def _listing_members(self, rows, record, types, measurements, classify_files):
        """Associate exact live paths with participants and supported measurements."""
        members = set()
        allowed = record_types(record) & types.keys()
        suffixes = self.catalog.primary_file_suffixes() if classify_files else {}
        for row in rows:
            path = row["relative_path"]
            if not (pid := path_identity(path)):
                continue
            members.add(pid)
            if classify_files and allowed:
                dtype, _ = classify(path, allowed, primary_suffixes=suffixes)
                if dtype:
                    measurements.setdefault(dtype, set()).add(pid)
        return members

    @staticmethod
    def _matches_evidence(states, include_reported):
        return bool(states) if include_reported else any(state != "reported_available" for state in states)

    def _selection_sources(self, records, snapshots, check_listings):
        """Use a live listing only for an explicitly selected resource with no manifest."""
        indexed, live = [], []
        for rid in records:
            record = self.catalog.get(rid)
            if check_listings and has_public_manifest(record) and not self.index.has_published_manifest(rid, snapshots):
                live.append(rid)
            else:
                indexed.append(rid)
        return indexed, live

    def _apply_field_conditions(self, available, filters, *, include_table_ids, participant):
        """Match conditions per source row and record the versions used for the search."""
        names = {rule.source for rule in filters}
        registered = {name for name in names if not name.startswith(PUBLIC_SOURCE_PREFIX)}
        tables = self.application.study.prepare(names=sorted(registered)).tables if registered else {}
        for source in names - registered:
            tables[source] = self.field_tables.read(source.removeprefix(PUBLIC_SOURCE_PREFIX))
        if include_table_ids:
            query = (participant or "").upper().removeprefix("SUB-")
            available.update(pid for table in tables.values() for pid in table.participants if query in pid)
        for source, rules in rules_by_table(tables, filters).items():
            available.intersection_update(
                row["participant_id"] for row in tables[source].rows
                if all(rule.matches(row) for rule in rules)
            )
        return {name: tables[name].provenance for name in sorted(names)}

    def for_local_selection(self, selection):
        """Use participants found in local files as a cohort for further downloads."""
        if self.needs_initialization():
            self.initialize()
        return Cohort(
            self.index,
            selection.participant_ids,
            self.index.snapshots(include_private=True),
            {**selection.criteria, "archive_selection": True},
        )

    def load_cohort(self, document):
        """Restore the selected IDs and their file evidence as saved at selection time."""
        if document.get("schema_version") != 1:
            raise ValueError("Unsupported cohort schema.")
        ids = tuple(document["participant_ids"])
        if ids != tuple(sorted(set(ids))) or any(normalize(pid) != pid for pid in ids):
            raise ValueError("The cohort has invalid or duplicate participant IDs.")
        for scope, snapshot in document["snapshots"].items():
            self.index.snapshot_path(scope, snapshot)
        return Cohort(self.index, ids, document["snapshots"], document["criteria"])

    def participant(self, participant_id, *, cohort=None):
        """Return one participant's observed files, measurements, and snapshot provenance."""
        self.initialize()
        snapshots = cohort.snapshots if cohort is not None else self.index.snapshots(include_private=True)
        return self.index.participant(participant_id, snapshots=snapshots)

    def export_participants(
        self, path, *, cohort=None, measurements=False, reported_measurements=False, resources=False, columns=None,
        zero_for_unknown=False, load_public=False, cancelled=lambda: False,
    ):
        """Write a CSV or TSV for the archive or for a selected cohort."""
        from .export import export_participants

        return export_participants(
            self, path, cohort=cohort, measurements=measurements, resources=resources,
            columns=columns, reported_measurements=reported_measurements,
            zero_for_unknown=zero_for_unknown, load_public=load_public,
            cancelled=cancelled,
        )

    def inspect_release(self, record_id, participant, *, max_bytes, authorized, progress=None):
        """Inspect one authorized archive within a byte limit and discard the transfer."""
        return self.inspect_releases(
            record_id, [participant], max_bytes=max_bytes, authorized=authorized, progress=progress
        )

    def inspect_releases(self, record_id, participants, *, max_bytes, authorized, progress=None,
                         cancelled=lambda: False):
        """Inspect chosen native archives one at a time under a cumulative transfer budget."""
        return self._inspect_native(record_id, participants, max_bytes, authorized, progress, cancelled)

    def inspect_pending(self, record_id, *, max_bytes, authorized, progress=None, cancelled=lambda: False):
        """Check the next uninspected archives in a release within a transfer budget."""
        return self._inspect_native(record_id, None, max_bytes, authorized, progress, cancelled)

    def _inspect_native(self, record_id, participants, max_bytes, authorized, progress, cancelled):
        if not authorized:
            raise ValueError("Confirm the source terms before inspecting an archive.")
        if max_bytes <= 0:
            raise ValueError("Set a positive archive inspection byte limit.")
        with self._writer():
            if self.needs_initialization():
                self._initialize(progress, cancelled)
            report = self._inspect_release(record_id, participants, max_bytes, progress, cancelled)
            status = self._rebuild(progress, cancelled)
            return {**status, "inspection": report}

    def _inspect_release(self, record_id, participants, max_bytes, progress, cancelled):
        record = self.catalog.get(record_id)
        if not self.application.nitrc.supports_release(record):
            raise ValueError("Choose a native NITRC release.")
        if participants is not None:
            participants = {normalize(participant) for participant in participants}
            if not participants or None in participants:
                raise ValueError("Choose valid HBN participant IDs.")
        plan = self.application.study.plan_download(
            record_id, participant_ids=participants, full_collection=participants is None,
        )
        listing = self._listings().get(record_id, {})
        inspected = {
            item["path"]
            for item in listing.get("entries", ())
            if listing.get("version") == plan.version and "members" in item.get("detail", {})
        }
        pending = [item for item in plan.files if item.locations[0].locator["key"] not in inspected]
        if participants is not None and sum(item.size or 0 for item in pending) > max_bytes:
            raise ValueError("The planned archives exceed the inspection byte limit.")
        transport = Downloader(byte_limit=max_bytes)
        finished = unknown_size = 0
        for item in pending:
            if cancelled():
                raise InterruptedError("Archive inspection cancelled.")
            if participants is None and item.size is None:
                unknown_size += 1
                continue
            if item.size is not None and item.size > max_bytes - transport.bytes_received:
                continue
            self._inspect_file(plan, item, transport, progress, cancelled)
            finished += 1
        return {
            "files_inspected": finished, "files_previously_inspected": len(plan.files) - len(pending),
            "files_pending": len(pending) - finished, "files_without_size": unknown_size,
            "transfer_bytes": transport.bytes_received,
        }

    def _inspect_file(self, plan, item, transport, progress, cancelled):
        participant = item.path.split("/", 1)[0]
        request = replace(plan, files=(item,), participants=(participant,), requested_participants=1)
        with TemporaryDirectory(prefix="inspection-", dir=self.root) as temporary:
            self.application.study.transfer(
                request, temporary, authorized=True, progress=progress, downloader=transport,
                cancelled=cancelled,
            )
            members = self._read_members(participant, request, Path(temporary))
            size = (Path(temporary) / item.path).stat().st_size
        self._save_members(plan.record_id, participant, request, members, size)

    def _read_members(self, participant, plan, directory):
        found = {}
        for item in plan.files:
            key = item.locations[0].locator["key"]
            paths = [
                name
                for name, _ in archive_members(directory / item.path)
                if path_identity(f"{participant}/{name}") == participant
            ]
            found[key] = sorted(set(paths))
        return found

    def _save_members(self, record_id, participant, plan, members, size):
        records = self._listings()
        listing = records.get(record_id)
        record = self.catalog.get(record_id)
        if not listing or listing["version"] != plan.version:
            listing = release_listing(self.application.nitrc, record, signed_in=True)
        if listing["version"] != plan.version:
            raise ValueError(
                "The release changed during inspection. Retry against the new listing."
            )
        for item in listing["entries"]:
            if item["participant"] != participant or item["path"] not in members:
                continue
            paths = members[item["path"]]
            allowed = record["data_type_ids"]
            types = {classify(name, allowed)[0] for name in paths} - {None}
            item.update(types=sorted(types), state="file_observed" if types else "membership_only")
            item["size"] = size
            item["detail"] = {"members": paths}
        records[record_id] = listing
        atomic_json(self.sources_path, records)
