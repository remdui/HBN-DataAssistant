"""Inspect catalog files one at a time and retain only their evidence."""

import csv
from dataclasses import replace
import json
from pathlib import Path
import tarfile
from tempfile import TemporaryDirectory
import zipfile

from ...core.provenance import now
from ...research.download_plan import direct_file_plan, is_public_file, is_public_table
from ...research.downloads import Downloader
from ...research.sizes import fill_sizes
from ..listings import supports_table, table_listing
from .content import inspect_contents
from .store import AuditStore, file_key


class FileAudit:
    """Inspect known resources using the same access checks as regular downloads."""

    def __init__(self, application):
        self.application = application
        self.store = AuditStore(application.settings.data_dir)

    def run(
        self, record_ids, *, max_bytes, per_file_bytes, authorized, refresh=False,
        cohort=None, public_tables=False, public_files=False, progress=None, cancelled=lambda: False,
    ):
        """Walk direct files or a pinned cohort within a cumulative transfer budget."""
        if authorized is not True:
            raise ValueError("Confirm the source terms before inspecting files")
        if min(max_bytes, per_file_bytes) <= 0:
            raise ValueError("Inspection byte limits must be positive")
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
                plan = self.application.study.plan_download(rid, cohort=cohort)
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
                    record, plan, file, known, max_file, refresh, progress, cancelled, listings,
                )
                results.append(result)
                used += consumed
        if listings:
            self.application.archive.observe_public_tables(listings, progress=progress, cancelled=cancelled)
        return {
            "downloaded_bytes": used, "limit_bytes": max_bytes,
            "participant_tables": len(listings), "results": results,
        }

    def _inspect(self, record, plan, file, known, limit, refresh, progress, cancelled, listings):
        key = file_key(file)
        result = {"record_id": record["id"], "file": file.path, "key": key}
        if not refresh and known.get(key, {}).get("sha256"):
            return {**result, "status": "already_inspected", "observation": known[key]}, 0
        if limit <= 0 or (file.size is not None and file.size > limit):
            return {**result, "status": "over_budget", "size_bytes": file.size}, 0
        request = replace(plan, files=(file,))
        expected = fill_sizes(request).files[0].size
        if expected is not None and expected > limit:
            if not known.get(key, {}).get("sha256"):
                self.store.save(record["id"], key, {
                    "checked_at": now(), "version": request.version,
                    "size_bytes": expected, "evidence": "provider_reported",
                })
            return {**result, "status": "over_budget", "size_bytes": expected}, 0
        transport = Downloader(byte_limit=limit)
        if progress:
            progress(f"Inspecting {record['name']} · {file.path}")
        try:
            observation, listing = self._temporary_download(request, record, transport, cancelled)
        except InterruptedError:
            raise
        except (OSError, ValueError, csv.Error, tarfile.TarError, zipfile.BadZipFile) as error:
            return {**result, "status": "failed", "reason": str(error)}, transport.bytes_received
        self.store.save(record["id"], key, observation)
        if listing:
            listings.append(listing)
        return {**result, "status": "inspected", "observation": observation}, transport.bytes_received

    def _temporary_download(self, request, record, transport, cancelled):
        """Use a private on-volume directory that is removed on success or error."""
        self.store.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        file, = request.files
        with TemporaryDirectory(prefix="file-inspection-", dir=self.store.path.parent) as scratch:
            destination = Path(scratch) / "transfer"
            self.application.study.transfer(
                request, destination, authorized=True, downloader=transport, cancelled=cancelled,
            )
            path = destination / file.path
            details = inspect_contents(path, record.get("data_type_ids", ()), cancelled)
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
            return observation, listing

    def direct_observation(self, record):
        """Return the matching direct-file observation after checking the current locator."""
        if not is_public_file(record):
            return None
        file, = direct_file_plan(self.application.catalog, record["id"]).files
        return self.store.records(record["id"]).get(file_key(file))


def _received_checksum(destination, name):
    """Reuse the checksum computed while streaming the file to disk."""
    receipt = json.loads((destination / ".hbn-download.json").read_text(encoding="utf-8"))
    return receipt["files"][name]["sha256"]
