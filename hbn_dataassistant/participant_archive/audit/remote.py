"""Read bounded archive directories and table headers from public HTTP ranges."""

import io
from pathlib import PurePosixPath
from urllib.request import Request
from zipfile import ZipFile

from ...providers.http import PUBLIC_HEADERS, open_public_https, public_opener
from ...providers.urls import public_locator_url
from .content import ArchiveContents, HEADER_LIMIT, _table_fields


class RangeReader:
    """Present one pinned HTTP object to Python's ZIP reader as a seekable file."""

    def __init__(self, location, size, limit, cancelled):
        self.url = public_locator_url(location.locator)
        self.size = size
        self.limit = limit
        self.cancelled = cancelled
        self.opener = public_opener()
        self.offset = 0
        self.bytes_received = 0
        self.etag = location.etag
        self.modified = None

    def seek(self, offset, whence=io.SEEK_SET):
        if whence == io.SEEK_CUR:
            offset += self.offset
        elif whence == io.SEEK_END:
            offset += self.size
        if offset < 0:
            raise OSError("Seek starts before the HTTP file")
        self.offset = offset
        return offset

    def tell(self):
        return self.offset

    def seekable(self):
        return True

    def read(self, count=-1):
        if self.cancelled():
            raise InterruptedError("Inspection cancelled")
        remaining = max(0, self.size - self.offset)
        count = remaining if count < 0 else min(remaining, count)
        if not count:
            return b""
        if count > self.limit - self.bytes_received:
            raise ValueError("The archive directory exceeds the inspection byte budget")
        window = f"{self.offset}-{self.offset + count - 1}"
        response, _ = open_public_https(
            Request(self.url, headers=self._headers(window)), opener=self.opener, timeout=12,
        )
        with response:
            self._verify(response, window)
            data = response.read(count)
            self.bytes_received += len(data)
            if len(data) != count:
                raise ValueError("The provider returned an incomplete byte range")
        self.offset += count
        return data

    def _headers(self, window):
        headers = {**PUBLIC_HEADERS, "Range": f"bytes={window}"}
        if self.etag and not self.etag.startswith("W/"):
            headers["If-Match"] = '"' + self.etag.strip('"') + '"'
        if self.modified:
            headers["If-Unmodified-Since"] = self.modified
        return headers

    def _verify(self, response, window):
        headers = response.headers
        if (response.status != 206
                or headers.get("Content-Range") != f"bytes {window}/{self.size}"
                or headers.get("Content-Encoding", "identity").lower() != "identity"):
            raise ValueError("The provider did not return the requested byte range")
        etag, modified = headers.get("ETag"), headers.get("Last-Modified")
        if (self.etag and (not etag or self.etag.strip('"') != etag.strip('"'))
                or (self.modified and self.modified != modified)):
            raise ValueError("The source changed while its archive directory was being read")
        if not (etag or modified):
            raise ValueError("The provider did not identify this revision of the file")
        self.etag, self.modified = etag, modified


def inspect_remote(reader, path, types, *, member_entries):
    """Read directory metadata or a table header without reading the data payload."""
    kind = PurePosixPath(path).suffix.lower()
    if kind == ".zip":
        report = ArchiveContents(types, reader.cancelled, member_entries=member_entries, sample_headers=True)
        with ZipFile(reader) as archive:
            report.read_zip(archive)
        return {"format": kind, "evidence": "http_archive_directory", **report.report()}
    if kind in {".csv", ".tsv"}:
        payload = reader.read(min(HEADER_LIMIT + 1, reader.limit))
        if b"\n" not in payload and reader.offset < reader.size:
            raise ValueError("The table header exceeds the inspection byte budget")
        fields = _table_fields(io.BytesIO(payload), kind)
        return {
            "format": kind, "evidence": "http_table_header",
            "fields": {"Participant or measurement table": fields},
        }
    return {}
