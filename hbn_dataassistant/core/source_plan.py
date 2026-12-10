"""Avoid re-enumerating S3 prefixes that are contained in a broader listing."""

from collections import defaultdict
from urllib.parse import urlsplit

from .observations import Observation


def s3_groups(records):
    """Group catalog records by their broadest registered S3 prefix."""
    sources = [record for record in records if record["route"] == "s3_prefix"]
    groups = defaultdict(list)
    for record in sources:
        url = record["url"]
        parents = [candidate for candidate in sources if url.startswith(candidate["url"])]
        root = min(parents, key=lambda candidate: len(candidate["url"]))
        groups[root["id"]].append(record)
    return {
        rid: tuple(sorted(group, key=lambda record: (-len(record["url"]), record["id"])))
        for rid, group in groups.items()
    }


def partition_listing(observation, group):
    """Assign each exact object to the most specific known collection.

    This is a storage partition, not evidence that separate representations of
    an acquisition are identical. Derived observations retain their root URL.
    Only a successful recursive listing is suitable for this operation.
    """
    if observation.metadata.get("listing") != "recursive" or observation.provider != "s3":
        raise ValueError("A complete recursive S3 observation is required")
    root = observation.source
    if observation.metadata.get("object_count") != len(observation.files):
        raise ValueError("S3 listing count is inconsistent")
    if not any(record["url"] == root for record in group):
        raise ValueError("Missing root collection")
    prefixes = [
        (record, urlsplit(record["url"]))
        for record in sorted(group, key=lambda record: -len(record["url"]))
    ]
    buckets = {record["id"]: [] for record, _ in prefixes}
    seen = set()
    for file in observation.files:
        locator = file["locator"]
        key = locator["key"]
        if locator["kind"] != "s3" or (locator["bucket"], key) in seen:
            raise ValueError("Duplicate or invalid S3 object in root listing")
        seen.add((locator["bucket"], key))
        for record, prefix in prefixes:
            base = prefix.path.lstrip("/")
            if locator["bucket"] == prefix.netloc and key.startswith(base):
                buckets[record["id"]].append({**file, "relative_path": key[len(base) :]})
                break
        else:
            raise ValueError("S3 object does not belong to this discovery group")
    output = []
    for record, _ in prefixes:
        rid, url = record["id"], record["url"]
        files = sorted(buckets[rid], key=lambda row: row["relative_path"])
        excluded = sorted(
            other["url"]
            for other, _ in prefixes
            if other["url"] != url and other["url"].startswith(url)
        )
        metadata = {
            "prefix": url,
            "listing": "partitioned_recursive",
            "enumerated_prefix": root,
            "object_count": len(files),
            "root_object_count": len(observation.files),
            "excluded_subcollections": excluded,
        }
        output.append(Observation(rid + ":files", "s3", rid, url, metadata, files))
    return output
