"""Transfer selected files and maintain a receipt for interrupted downloads."""

from dataclasses import asdict, replace
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import Request

from ..core.files import atomic_json, safe_relative
from ..core.provenance import digest
from ..providers.http import PUBLIC_HEADERS, open_public_https, public_opener
from ..providers.repository import verify_blob
from ..providers.urls import public_locator_url
from .access import NITRC
from .bids import shared_metadata
from .storage import download_space, require_space
from .transfer_progress import TransferTracker
from .download_plan import (
    DownloadFile as DownloadFile,
    DownloadPlan as DownloadPlan,
    Location as Location,
    direct_file_plan as direct_file_plan,
    is_public_file as is_public_file,
    is_public_table as is_public_table,
    plan as plan,
    preferred_sources as preferred_sources,
    table_plan as table_plan,
)


class Downloader:
    """Execute a download plan and verify the bytes before saving each file."""

    def __init__(self, opener=None, timeout=60, repository_cache=None, *, byte_limit=None):
        """Configure transport and an optional cumulative limit for temporary inspections."""
        self.opener = opener or public_opener()
        self.timeout = timeout
        self.repository_cache = repository_cache
        self.byte_limit = byte_limit
        self.bytes_received = 0
        self.tracker = None

    def _blocks(self, response, length, cancelled):
        """Stop a bounded inspection when its transfer budget is exhausted."""
        limit = self.byte_limit
        if limit is not None and length is not None and length > limit - self.bytes_received:
            raise ValueError("File exceeds the remaining inspection byte budget")
        start = self.bytes_received
        read = getattr(response, "read1", response.read)
        while True:
            if cancelled():
                raise InterruptedError("Download cancelled")
            block_size = 1024**2
            if limit is not None:
                block_size = min(block_size, limit - self.bytes_received)
                if block_size == 0:
                    if length == self.bytes_received - start:
                        return
                    raise ValueError("Transfer stopped at the inspection byte limit")
            block = read(block_size)
            if not block:
                return
            self.bytes_received += len(block)
            yield block

    def _transfer(self, file, location, target, cancelled):
        """Dispatch to the adapter for this location and record the result."""
        if location.locator["kind"] == "repository":
            return self._repository_transfer(file, location, target, cancelled)
        headers = dict(PUBLIC_HEADERS)
        if location.etag and location.locator["kind"] == "s3":
            headers["If-Match"] = '"' + location.etag.strip('"') + '"'
        request = Request(public_locator_url(location.locator), headers=headers)
        checksum, size = hashlib.sha256(), 0
        response, _ = open_public_https(request, opener=self.opener, timeout=self.timeout)
        with response, target.open("wb") as stream:
            if urlsplit(response.geturl()).scheme != "https":
                raise ValueError("Non-HTTPS redirect refused")
            if response.headers.get("Content-Type", "").lower().startswith("text/html"):
                raise ValueError("Received an HTML page instead of data")
            if response.headers.get("Content-Encoding", "identity").lower() != "identity":
                raise ValueError("Unexpected HTTP content encoding")
            if response.headers.get("Content-Range"):
                raise ValueError("Received a partial response for a whole-file download")
            length = response.headers.get("Content-Length")
            if length is not None:
                length = int(length)
                if length < 0 or (file.size is not None and length != file.size):
                    raise ValueError("HTTP size differs from the planned file size")
                require_space(target.parent, length)
            if self.tracker:
                self.tracker.receiving(length if length is not None else file.size)
            for block in self._blocks(response, length, cancelled):
                if cancelled():
                    raise InterruptedError("Download cancelled")
                if size == 0 and location.access == NITRC and not block.startswith(b"\x1f\x8b"):
                    raise ValueError("NITRC archive is not gzip data")
                size += len(block)
                if file.size is not None and size > file.size:
                    raise ValueError("Downloaded data exceeds observed file size")
                if length is None and file.size is None:
                    require_space(target.parent, len(block))
                stream.write(block)
                checksum.update(block)
                if self.tracker:
                    self.tracker.advanced(size)
            if size == 0 and location.access == NITRC:
                raise ValueError("NITRC archive was empty")
            if length is not None and size != length:
                raise ValueError("Incomplete HTTP transfer")
            etag = response.headers.get("ETag")
        if blob := location.locator.get("git_blob"):
            verify_blob(target, size, blob)
        receipt = self._verified_receipt(file, location, checksum.hexdigest(), size)
        if etag and not etag.startswith("W/"):
            receipt["etag"] = etag
        return receipt

    def _repository_transfer(self, file, location, target, cancelled):
        """Copy the selected file from a pinned DataLad checkout and verify it."""
        from ..providers.datalad import DataLad
        from ..providers.annex import public_annex_object

        annex = public_annex_object(location.repository_url, location.locator["commit"], file.path)
        if annex is not None:
            if file.size is not None and file.size != annex.size:
                raise ValueError("The annex size differs from the planned file size.")
            require_space(target.parent, annex.size)
            receipt = self._transfer(
                replace(file, size=annex.size), replace(location, locator=annex.locator),
                target, cancelled,
            )
            annex.verify(target)
            receipt["repository_commit"] = location.locator["commit"]
            return receipt

        if self.byte_limit is not None:
            raise ValueError("No direct annex object for a size-limited inspection")
        if self.repository_cache is None:
            raise ValueError("Configure a DataLad cache directory")
        if self.tracker:
            self.tracker.phase("repository")
        source = DataLad(self.repository_cache).get(
            location.repository_url, location.locator["commit"], file.path, cancelled
        )
        return self._copy_repository(file, location, source, target, cancelled)

    def _copy_repository(self, file, location, source, target, cancelled):
        """Copy an acquired repository file with checksums and safe stop points."""
        expected = source.stat().st_size
        if file.size is not None and expected != file.size:
            raise ValueError("Repository file size differs from the planned size")
        require_space(target.parent, expected)
        if self.tracker:
            self.tracker.size(expected)
            self.tracker.phase("copying")
        checksum, size = hashlib.sha256(), 0
        with source.open("rb") as incoming, target.open("wb") as stream:
            for block in iter(lambda: incoming.read(1024**2), b""):
                if cancelled():
                    raise InterruptedError("Download cancelled")
                size += len(block)
                if size > expected:
                    raise ValueError("Repository file changed during copy")
                stream.write(block)
                checksum.update(block)
                if self.tracker:
                    self.tracker.advanced(size, copying=True)
        if size != expected:
            raise ValueError("Repository file changed during copy")
        return self._verified_receipt(file, location, checksum.hexdigest(), size)

    @staticmethod
    def _verified_receipt(file, location, checksum, size):
        """Check manifest integrity and record the bytes and location actually used."""
        if (file.checksum and checksum != file.checksum) or (
            file.size is not None and size != file.size
        ):
            raise ValueError("Downloaded file failed manifest integrity checks")
        return {"sha256": checksum, "size_bytes": size, "location": asdict(location)}

    def fetch(self, file, target, cancelled=lambda: False):
        """Try the primary and then only byte-verified alternatives."""
        if not file.locations or (len(file.locations) > 1 and not file.checksum):
            raise ValueError("Fallback requires an expected SHA-256")
        if file.checksum and not re.fullmatch(r"[a-fA-F0-9]{64}", file.checksum):
            raise ValueError("Invalid expected SHA-256")
        target = Path(target)
        require_space(target.parent, file.size)
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(prefix=".download-", dir=target.parent)
        os.close(fd)
        temporary = Path(name)
        failures = []
        try:
            for location in file.locations:
                if cancelled():
                    raise InterruptedError("Download cancelled")
                try:
                    if self.tracker:
                        self.tracker.attempt()
                    detail = self._transfer(file, location, temporary, cancelled)
                    if target.exists():
                        raise FileExistsError(target)
                    temporary.replace(target)
                    return detail
                except InterruptedError:
                    raise
                except (OSError, ValueError, URLError) as exc:
                    failures.append(f"{location.record_id}: {exc}")
            raise OSError("; ".join(failures))
        finally:
            temporary.unlink(missing_ok=True)

    def execute(self, plan, destination, *, progress=None, cancelled=lambda: False,
                transfer_progress=None, sized_plan=None):
        """Download a plan into a folder, skipping files verified by its receipt."""
        destination = Path(destination).resolve()
        destination.mkdir(parents=True, exist_ok=True)
        if self.repository_cache is None:
            self.repository_cache = destination.parent / ".datalad-cache"
        receipt = destination / ".hbn-download.json"
        state = self._read_receipt(receipt, plan)
        reusable = tuple(self._reusable(plan, destination, state))
        estimate = self._with_reused_sizes(sized_plan or plan, state, reusable)
        disk_files = tuple(
            sized if original.locations and original.locations[0].repository_url else original
            for original, sized in zip(plan.files, estimate.files, strict=True)
        )
        # A mutable URL can serve a different file from the last recorded size.
        # The response length is checked before its body is written.
        space = download_space(replace(plan, files=disk_files), destination, reusable=reusable)
        require_space(destination, space["known_download_bytes"])
        atomic_json(receipt, state)
        tracker = TransferTracker(estimate, destination, reusable, transfer_progress) if transfer_progress else None
        self.tracker = tracker
        try:
            if tracker:
                tracker.start()
            self._execute_files(plan, destination, receipt, state, progress, cancelled)
        finally:
            self.tracker = None
        return destination

    def _execute_files(self, plan, destination, receipt, state, progress, cancelled):
        reusable = self.tracker.reusable if self.tracker else ()
        for index, file in enumerate(plan.files):
            if cancelled():
                raise InterruptedError("Download cancelled")
            number = index + 1
            target = self._target(destination, receipt, file.path)
            old = state["files"].get(file.path)
            if self.tracker:
                self.tracker.select(index, verify=file.path in reusable)
            if (
                old
                and target.is_file()
                and not target.is_symlink()
                and (file.size is None or target.stat().st_size == file.size)
                and self._verify_existing(target, cancelled) == old["sha256"]
            ):
                if progress:
                    progress(f"Reused verified file {number} of {len(plan.files)} · {file.path}")
                if self.tracker:
                    self.tracker.finished(old["size_bytes"], reused=True)
                continue
            if target.exists():
                raise ValueError(f"Unverified existing file: {target}. Move it before retrying.")
            if progress:
                progress(f"Downloading file {number} of {len(plan.files)} · {file.path}")
            state["files"][file.path] = self.fetch(file, target, cancelled)
            atomic_json(receipt, state)
            if self.tracker:
                self.tracker.finished(state["files"][file.path]["size_bytes"])

    @staticmethod
    def _verify_existing(path, cancelled):
        """Check a reusable file without blocking cancellation for the entire checksum."""
        checksum = hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024**2), b""):
                if cancelled():
                    raise InterruptedError("Download cancelled")
                checksum.update(block)
        return checksum.hexdigest()

    def estimate(self, plan, destination, *, sized_plan=None):
        """Use receipts to estimate disk use separately from the original transfer plan."""
        destination = Path(destination).resolve()
        state = self._read_receipt(destination / ".hbn-download.json", plan)
        reusable = tuple(self._reusable(plan, destination, state))
        estimated = self._with_reused_sizes(sized_plan or plan, state, reusable)
        return download_space(estimated, destination, reusable=reusable)

    @staticmethod
    def _with_reused_sizes(plan, state, reusable):
        """Use the verified receipt's byte count for files already on disk."""
        if not reusable:
            return plan
        reusable = set(reusable)
        files = tuple(
            replace(item, size=state["files"][item.path]["size_bytes"]) if item.path in reusable else item
            for item in plan.files
        )
        return replace(plan, files=files)

    def _reusable(self, plan, destination, state):
        """Find receipt entries likely reusable, leaving checksum checks to execution."""
        for item in plan.files:
            old = state["files"].get(item.path)
            target = self._target(destination, destination / ".hbn-download.json", item.path)
            if old and target.is_file() and not target.is_symlink():
                if (
                    target.stat().st_size
                    == old["size_bytes"]
                    == (item.size if item.size is not None else old["size_bytes"])
                ):
                    yield item.path

    @staticmethod
    def _receipt_plan(plan):
        """Normalize transfer details that can be unavailable on retry."""
        review = asdict(plan)
        for file in review["files"]:
            if file["locations"] and all(loc["access"] == NITRC for loc in file["locations"]):
                # HEAD metadata may be unavailable on retry. It is still enforced on transfer.
                file["size"] = None
        return review

    @classmethod
    def _read_receipt(cls, receipt, plan):
        """Resume the same plan, including older BIDS plans without shared metadata."""
        review = cls._receipt_plan(plan)
        plan_id = digest(review)
        if receipt.exists():
            saved = json.loads(receipt.read_text(encoding="utf-8"))
            if saved["plan"] == plan_id:
                return saved
            if saved["plan"] != cls._legacy_bids_plan_id(review):
                raise ValueError("Destination contains a different download plan")
            return {**saved, "plan": plan_id}
        return {
            "plan": plan_id,
            "record_id": plan.record_id,
            "version": plan.version,
            "snapshots": plan.snapshots,
            "participants": list(plan.participants),
            "files": {},
        }

    @staticmethod
    def _legacy_bids_plan_id(review):
        """Compute the old identity with only recognized root BIDS companions omitted."""
        if not review["participants"] or not any(
            file["path"] == "dataset_description.json" for file in review["files"]
        ):
            return None
        recordings = tuple(file for file in review["files"] if not shared_metadata(file["path"]))
        return digest({**review, "files": recordings}) if recordings else None

    @staticmethod
    def _target(destination, receipt, path):
        """Resolve a file beneath its destination without colliding with the receipt."""
        safe_relative(path)
        target = destination / path
        if destination not in target.resolve().parents or target == receipt:
            raise ValueError("Unsafe download destination")
        return target
