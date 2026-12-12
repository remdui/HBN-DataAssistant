"""Inspect catalog files one at a time and retain only their evidence."""

import csv
from dataclasses import replace
import json
from pathlib import Path
import tarfile
from tempfile import TemporaryDirectory
import zipfile

from ...core.provenance import now
from ...core.source_policy import PUBLIC_ACCESS
from ...research.download_plan import direct_file_plan, is_public_file, is_public_table
from ...research.downloads import Downloader
from ...research.sizes import fill_sizes
from ..listings import supports_table, table_listing
from .content import inspect_contents
from .remote import RangeReader, inspect_remote
from .repository_sizes import size_metadata
from .store import AuditStore, file_key


class FileAudit:
    """Inspect known resources using the same access checks as regular downloads."""

    def __init__(self, application):
        self.application = application
        self.store = AuditStore(application.settings.data_dir)

    def run(
        self, record_ids, *, max_bytes, per_file_bytes, authorized, refresh=False,
        cohort=None, public_tables=False, public_files=False, full_collection=False,
        full_contents=False, progress=None, cancelled=lambda: False,
    ):
        """Walk direct files or a pinned cohort within a cumulative transfer budget."""
        if authorized is not True:
            raise ValueError("Confirm the source terms before inspecting files")
        if min(max_bytes, per_file_bytes) <= 0:
            raise ValueError("Inspection byte limits must be positive")
        if cohort is not None and full_collection:
            raise ValueError("Choose a cohort or a full collection")
        catalog = self.application.catalog
        record_ids = list(record_ids)
        if public_files or public_tables:
            eligible = is_public_file if public_files else is_public_table
            record_ids.extend(row["id"] for row in catalog.search() if eligible(row))
        if not record_ids:
            raise ValueError("Choose catalog resources, --public-tables, or --public-files")
        results, listings, used = [], [], 0
        for rid in dict.fromkeys(record_ids):
            record = catalog.get(rid)
            try:
                plan = self.application.study.plan_download(rid, cohort=cohort, full_collection=full_collection)
            except InterruptedError:
                raise
            except (OSError, ValueError) as error:
                results.append({"record_id": rid, "status": "unavailable", "reason": str(error)})
                continue
            known = self.store.records(rid)
            for file in plan.files:
                if cancelled():
                    raise InterruptedError("Inspection cancelled")
                max_file = min(max_bytes - used, per_file_bytes)
                result, consumed = self._inspect(
                    record, plan, file, known, max_file, refresh, progress, cancelled, listings, full_contents,
                )
                results.append(result)
                used += consumed
        if listings:
            self.application.archive.observe_public_tables(listings, progress=progress, cancelled=cancelled)
        return {
            "downloaded_bytes": used, "limit_bytes": max_bytes,
            "participant_tables": len(listings), "results": results,
        }

    def _inspect(self, record, plan, file, known, limit, refresh, progress, cancelled, listings, full_contents):
        key = file_key(file)
        result = {"record_id": record["id"], "file": file.path, "key": key}
        previous = known.get(key, {})
        complete = (previous.get("sha256") and previous.get("member_scan_complete", True)
                    and not previous.get("headers_skipped"))
        if not refresh and previous.get("format") and (not full_contents or complete):
            return {**result, "status": "already_inspected", "observation": known[key]}, 0
        if limit <= 0:
            return {**result, "status": "over_budget", "size_bytes": file.size}, 0
        request = replace(plan, files=(file,))
        expected = fill_sizes(request).files[0].size
        if expected is not None and expected > limit:
            return self._metadata_only(record, request, result, expected, limit, previous, progress, cancelled)
        transport = Downloader(byte_limit=limit)
        if progress:
            progress(f"Inspecting {record['name']} · {file.path}")
        try:
            observation, listing, members = self._temporary_download(
                request, record, transport, cancelled, full_contents=full_contents,
            )
        except InterruptedError:
            raise
        except (OSError, ValueError, csv.Error, tarfile.TarError, zipfile.BadZipFile) as error:
            return {**result, "status": "failed", "reason": str(error)}, transport.bytes_received
        self.store.save(record["id"], key, observation, members=members)
        if listing:
            listings.append(listing)
        return {**result, "status": "inspected", "observation": observation}, transport.bytes_received

    def _metadata_only(self, record, request, result, size, limit, previous, progress, cancelled):
        """Read metadata for a large public file within the same transfer budget."""
        file, = request.files
        location = file.locations[0]
        observation = {
            "checked_at": now(), "version": request.version,
            "size_bytes": size, "evidence": "provider_reported",
        }
        details, members, bytes_read, reason = {}, [], 0, ""
        if (location.access in PUBLIC_ACCESS and location.locator["kind"] in {"http", "s3"}
                and file.path.lower().endswith((".zip", ".csv", ".tsv"))):
            if progress:
                progress(f"Checking directory or header · {record['name']}")
            reader = RangeReader(location, size, limit, cancelled)
            try:
                details = inspect_remote(reader, file.path, record.get("data_type_ids", ()), member_entries=members)
            except InterruptedError:
                raise
            except (OSError, ValueError, csv.Error, zipfile.BadZipFile) as error:
                reason = str(error)
            bytes_read = reader.bytes_received
            observation.update(details, etag=reader.etag, last_modified=reader.modified)
        if details or not previous.get("format"):
            self.store.save(
                record["id"], result["key"], observation,
                members=members if details.get("member_scan_complete") else None,
            )
        return {
            **result, "status": "metadata_inspected" if details else "over_budget",
            "size_bytes": size, "observation": observation, **({"reason": reason} if reason else {}),
        }, bytes_read

    def _temporary_download(self, request, record, transport, cancelled, *, full_contents):
        """Use a private on-volume directory that is removed on success or error."""
        self.store.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        file, = request.files
        with TemporaryDirectory(prefix="file-inspection-", dir=self.store.path.parent) as scratch:
            destination = Path(scratch) / "transfer"
            self.application.study.transfer(
                request, destination, authorized=True, downloader=transport, cancelled=cancelled,
            )
            path = destination / file.path
            members = []
            details = inspect_contents(
                path, record.get("data_type_ids", ()), cancelled,
                member_entries=members, full_contents=full_contents,
            )
            listing = None
            headerless = bool(details.get("participant_list_rows"))
            participant_table = details.get("hbn_participant_rows") and (
                supports_table(record) or details.get("malformed_rows") == 0
            )
            if is_public_table(record) and (headerless or participant_table):
                listing = table_listing(record, raw=path.read_bytes(), headerless_ids=headerless)
            observation = {
                "checked_at": now(), "version": request.version,
                "size_bytes": path.stat().st_size, "sha256": _received_checksum(destination, file.path),
                "evidence": "measured_download",
                **details,
            }
            return observation, listing, members if details.get("member_scan_complete") else None

    def direct_observation(self, record):
        """Return the matching direct-file observation after checking the current locator."""
        if not is_public_file(record):
            return None
        file, = direct_file_plan(self.application.catalog, record["id"]).files
        return self.store.records(record["id"]).get(file_key(file))

    def catalog_observation(self, record):
        """Return either a direct-file check or the packaged collection size coverage."""
        if is_public_file(record):
            return self.direct_observation(record)
        if record["route"] == "datalad_tree" and (evidence := size_metadata(record["id"])):
            if evidence["repository"] == record["url"]:
                return {**evidence, "evidence": "git_annex"}
        return None


def _received_checksum(destination, name):
    """Reuse the checksum computed while streaming the file to disk."""
    receipt = json.loads((destination / ".hbn-download.json").read_text(encoding="utf-8"))
    return receipt["files"][name]["sha256"]
