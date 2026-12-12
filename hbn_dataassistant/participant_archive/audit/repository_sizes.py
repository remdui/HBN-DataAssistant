"""Use packaged annex sizes only for the matching public repository revision."""

from bisect import bisect_left
from dataclasses import dataclass, replace
from functools import lru_cache
import gzip
from hashlib import sha256
import json
import re

from ...core.catalog.load import BUNDLED_CATALOG

DIRECTORY = BUNDLED_CATALOG / "repository_sizes"
KEY_BYTES = 12
ENTRY_BYTES = KEY_BYTES + 8


def path_key(path):
    """Keep bundled size records free of participant paths."""
    return sha256(path.encode("utf-8")).digest()[:KEY_BYTES]


@dataclass(frozen=True)
class RepositorySizes:
    """Keep the sorted size table compact enough to load on ordinary laptops."""

    metadata: dict
    entries: bytes

    def key_at(self, index):
        offset = index * ENTRY_BYTES
        return self.entries[offset:offset + KEY_BYTES]

    def size(self, path):
        key = path_key(path)
        count = self.metadata["known_files"]
        offset = bisect_left(range(count), key, key=self.key_at)
        if offset == count or self.key_at(offset) != key:
            return None
        start = offset * ENTRY_BYTES + KEY_BYTES
        return int.from_bytes(self.entries[start:start + 8], "big")


def _manifest_path(record_id):
    if not re.fullmatch(r"[a-z0-9_][a-z0-9_.-]*", record_id):
        return None
    path = DIRECTORY / f"{record_id}.sizes.gz"
    return path if path.is_file() else None


@lru_cache(maxsize=32)
def size_metadata(record_id):
    """Read the coverage and date without loading the complete inventory."""
    if path := _manifest_path(record_id):
        with gzip.open(path, "rb") as stream:
            return json.loads(stream.readline())
    return None


@lru_cache(maxsize=1)
def published_sizes(record_id):
    """Load one shipped lookup table for a download selection."""
    if path := _manifest_path(record_id):
        with gzip.open(path, "rb") as stream:
            metadata = json.loads(stream.readline())
            entries = stream.read()
        if len(entries) != metadata["known_files"] * ENTRY_BYTES:
            raise ValueError(f"Invalid bundled size inventory for {record_id}")
        return RepositorySizes(metadata, entries)
    return None


def apply_sizes(plan):
    """Fill missing sizes from the exact annex pointers used by the download plan."""
    if not any(item.size is None and item.locations and item.locations[0].repository_url
               for item in plan.files):
        return plan
    metadata = size_metadata(plan.record_id)
    if metadata is None or metadata["commit"] != plan.version:
        return plan
    evidence = published_sizes(plan.record_id)
    files = []
    for item in plan.files:
        if item.size is None and item.locations:
            location = item.locations[0]
            if (location.repository_url == metadata["repository"]
                    and location.locator.get("commit") == metadata["commit"]):
                size = evidence.size(item.path)
                if size is not None:
                    item = replace(item, size=size)
        files.append(item)
    return replace(plan, files=tuple(files))
