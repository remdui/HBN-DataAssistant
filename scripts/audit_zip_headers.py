"""Audit delimited table headers in public ZIPs using bounded HTTP ranges."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from email import policy
from email.parser import BytesParser
from http.client import HTTPException
import io
from pathlib import Path
import struct
from urllib.request import Request
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile
import zlib

from hbn_dataassistant.api import Application
from hbn_dataassistant.core.provenance import now
from hbn_dataassistant.core.source_policy import PUBLIC_ACCESS
from hbn_dataassistant.participant_archive.audit.content import ArchiveContents, _format, is_appledouble
from hbn_dataassistant.participant_archive.audit.remote import RangeReader
from hbn_dataassistant.participant_archive.audit.store import file_key
from hbn_dataassistant.providers.http import open_public_https

MAX_MEMBER = 1024**2
MAX_RESPONSE = 4 * 1024**2
MAX_RANGES = 72
HEADER_SIGNATURE = b"PK\x03\x04"


def table_windows(archive):
    """Use ZIP offsets to request only local headers and compressed table bytes."""
    ordered = sorted(archive.infolist(), key=lambda info: info.header_offset)
    for index, info in enumerate(ordered):
        if info.is_dir() or info.external_attr >> 16 & 0o170000 == 0o120000 or is_appledouble(info.filename):
            continue
        if _format(info.filename).removesuffix(".gz") not in {".csv", ".tsv"}:
            continue
        end = ordered[index + 1].header_offset if index + 1 < len(ordered) else archive.start_dir
        start = info.header_offset
        if 30 <= end - start <= MAX_MEMBER:
            yield info, (start, end - 1)
        else:
            yield info, None


def batches(windows, budget):
    """Group disjoint windows under the byte, range-count, and total budgets."""
    group, size = [], 0
    for info, window in windows:
        if window is None:
            continue
        cost = window[1] - window[0] + 1 + 256
        if cost > budget:
            continue
        if len(group) == MAX_RANGES or size + cost > MAX_RESPONSE:
            yield group
            group, size = [], 0
        group.append((info, window))
        size += cost
        budget -= cost
    if group:
        yield group


def _merge(windows):
    """Combine neighboring ranges so a multipart response cannot omit a boundary."""
    merged = []
    for start, end in windows:
        if merged and merged[-1][1] + 1 == start:
            merged[-1] = merged[-1][0], end
        else:
            merged.append((start, end))
    return merged


def _parts(response, length, limit):
    """Read exactly one bounded multipart or single-range response."""
    headers = response.headers
    body = response.read(limit + 1 if length is None else length)
    if len(body) > limit or length is not None and len(body) != length:
        raise ValueError("Incomplete HTTP range response")
    if headers.get("Content-Range"):
        return {headers["Content-Range"]: body}
    content_type = headers.get("Content-Type", "")
    if not content_type.lower().startswith("multipart/byteranges"):
        raise ValueError("Expected multipart archive byte ranges")
    envelope = b"Content-Type: " + content_type.encode("ascii") + b"\r\n\r\n"
    message = BytesParser(policy=policy.default).parsebytes(envelope + body)
    if not message.is_multipart() or message.defects:
        raise ValueError("Malformed multipart archive response")
    return {part["Content-Range"]: part.get_payload(decode=True) for part in message.iter_parts()}


def fetch_group(reader, group):
    """Fetch and verify only the requested ranges at the directory's revision."""
    spans = _merge(window for _, window in group)
    windows = ",".join(f"{start}-{end}" for start, end in spans)
    request = Request(reader.url, headers=reader._headers(windows))
    response, _ = open_public_https(request, opener=reader.opener, timeout=16)
    with response:
        headers = response.headers
        if response.status != 206 or headers.get("Content-Encoding", "identity").lower() != "identity":
            raise ValueError("Provider did not return byte ranges")
        if ((reader.etag and headers.get("ETag") != reader.etag)
                or (reader.modified and headers.get("Last-Modified") != reader.modified)):
            raise ValueError("The ZIP changed during inspection")
        limit = sum(end - start + 257 for start, end in spans)
        declared = headers.get("Content-Length")
        length = int(declared) if declared is not None else None
        if length is not None and not 0 <= length <= limit:
            raise ValueError(f"Unexpected multipart response length ({length:,} bytes for a {limit:,}-byte limit)")
        parts = _parts(response, length, limit)
    payload = {}
    for start, end in spans:
        data = parts.get(f"bytes {start}-{end}/{reader.size}", b"")
        if len(data) != end - start + 1:
            raise ValueError("Missing or incomplete archive byte range")
        payload[start] = data
    for start, end in spans:
        for info, (left, right) in group:
            if start <= left and right <= end:
                yield info, payload[start][left - start:right - start + 1]


def unpack_member(info, raw):
    """Check the local header and receipt CRC before reading a member's fields."""
    if raw[:4] != HEADER_SIGNATURE or info.flag_bits & 1:
        raise ValueError("Unsupported ZIP member header")
    name_bytes, extra_bytes = struct.unpack_from("<HH", raw, 26)
    start = 30 + name_bytes + extra_bytes
    name = raw[30:30 + name_bytes].decode("utf-8" if info.flag_bits & 0x800 else "cp437")
    if name != info.orig_filename or info.file_size > MAX_MEMBER:
        raise ValueError("Unexpected ZIP member name or size")
    compressed = raw[start:start + info.compress_size]
    if len(compressed) != info.compress_size:
        raise ValueError("Truncated ZIP member")
    if info.compress_type == ZIP_STORED:
        data = compressed
    elif info.compress_type == ZIP_DEFLATED:
        inflator = zlib.decompressobj(-15)
        try:
            data = inflator.decompress(compressed, info.file_size + 1)
        except zlib.error as error:
            raise ValueError("Invalid compressed ZIP member") from error
        if not inflator.eof:
            raise ValueError("Incomplete compressed ZIP member")
    else:
        raise ValueError("Unsupported ZIP member compression")
    if len(data) != info.file_size or zlib.crc32(data) != info.CRC:
        raise ValueError("ZIP member failed the directory CRC check")
    return io.BytesIO(data)


def _read_group(reader, group):
    try:
        return list(fetch_group(reader, group)), ""
    except (OSError, HTTPException, ValueError) as error:
        return [], str(error)


def audit_zip(app, record, budget, workers):
    """Update a public ZIP's verified headers without saving its recordings."""
    observation = app.file_audit.direct_observation(record)
    file, = app.study.plan_download(record["id"]).files
    reader = RangeReader(file.locations[0], observation["size_bytes"], budget, lambda: False)
    members = []
    report = ArchiveContents(
        record.get("data_type_ids", ()), reader.cancelled, member_entries=members, full_contents=True,
    )
    with ZipFile(reader) as archive:
        report.read_zip(archive, read_headers=False)
        windows = list(table_windows(archive))
    groups = list(batches(windows, budget - reader.bytes_received))
    reserved = reader.bytes_received + sum(
        end - start + 257 for group in groups for _, (start, end) in group
    )
    seen = 0
    errors = set()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for result, error in pool.map(lambda group: _read_group(reader, group), groups):
            if error:
                errors.add(error)
            for info, raw in result:
                report.read_header(info.filename, _format(info.filename), lambda: unpack_member(info, raw))
                seen += 1
    report.header_skips = len(windows) - seen
    observed = report.report()
    if seen:
        same_revision = bool(reader.etag and observation.get("etag") == reader.etag)
        if same_revision and (report.header_skips or report.header_failures):
            fields = {name: dict.fromkeys(columns) for name, columns in observation.get("fields", {}).items()}
            for name, columns in observed["fields"].items():
                fields.setdefault(name, {}).update(dict.fromkeys(columns))
            observed["fields"] = {name: list(columns) for name, columns in fields.items()}
        current = {
            **observation, **observed, "checked_at": now(),
            "evidence": "http_archive_directory", "etag": reader.etag, "last_modified": reader.modified,
        }
        if not same_revision:
            current.pop("sha256", None)
        app.file_audit.store.save(record["id"], file_key(file), current, members=members)
    return observed, reserved, errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("resources", nargs="*", help="Public ZIP catalog IDs. Defaults to unchecked EEG releases.")
    parser.add_argument("--data-dir", type=Path)
    parser.add_argument("--max-mib", type=int, default=512)
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--authorized", action="store_true", required=True)
    args = parser.parse_args()
    app = Application(data_dir=args.data_dir)
    if not 1 <= args.workers <= 12 or args.max_mib <= 0:
        parser.error("Choose 1–12 workers and a positive transfer budget")
    limit = args.max_mib * 1024**2
    resources = args.resources or [r["id"] for r in app.catalog.search() if r["id"].startswith("eeg_bdf_r")]
    for rid in resources:
        record = app.catalog.get(rid)
        if record["access"] not in PUBLIC_ACCESS or not record["url"].lower().endswith(".zip"):
            parser.error(f"{rid} is not a public direct ZIP")
        previous = app.file_audit.direct_observation(record) or {}
        if not (previous.get("headers_skipped") or previous.get("header_failures")):
            continue
        try:
            stats, reserved, errors = audit_zip(app, record, min(limit, 96 * 1024**2), args.workers)
        except (BadZipFile, OSError, ValueError) as error:
            print(f"{rid}: {error}", flush=True)
            continue
        limit -= reserved
        print(f"{rid}: {stats['headers_read']:,} read, {stats['headers_skipped']:,} unchecked, "
              f"{stats['header_failures']:,} unreadable, {reserved:,} bytes reserved", flush=True)
        for error in sorted(errors):
            print(error, flush=True)
        if limit <= 0:
            break


if __name__ == "__main__":
    main()
