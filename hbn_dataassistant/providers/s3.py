"""Anonymous ListObjectsV2. ETags are opaque, not SHA-256 checksums."""

from urllib.parse import urlencode, urlsplit, unquote
from xml.etree import ElementTree as ET

from ..core.files import safe_relative

from .urls import S3_XML_NAMESPACE, s3_endpoint

NS = {"s": S3_XML_NAMESPACE}


def discover(client, url, inventory=False, max_pages=10000, cancelled=lambda: False, progress=None):
    """Read an anonymous S3 prefix, following pagination until the listing is complete."""
    parsed = urlsplit(url)
    bucket, prefix = parsed.netloc, parsed.path.lstrip("/")
    if parsed.scheme != "s3" or parsed.query or parsed.fragment or not prefix.endswith("/"):
        raise ValueError("Unrecognized HBN S3 prefix")
    endpoint = s3_endpoint(bucket)
    params = {"list-type": 2, "prefix": prefix, "encoding-type": "url"}
    if not inventory:
        params["delimiter"] = "/"
    files, prefixes, tokens = [], [], set()
    count = 0
    for page in range(1, max_pages + 1):
        if cancelled():
            raise InterruptedError("S3 discovery cancelled")
        root = ET.fromstring(client.get(endpoint + "?" + urlencode(params)))
        if root.tag != "{" + NS["s"] + "}ListBucketResult":
            raise ValueError("Not an S3 listing response")
        for item in root.findall("s:CommonPrefixes/s:Prefix", NS):
            prefixes.append(unquote(item.text))
        for item in root.findall("s:Contents", NS):
            key = unquote(item.findtext("s:Key", namespaces=NS))
            if not key.startswith(prefix):
                raise ValueError("S3 object outside requested prefix")
            if key.endswith("/"):
                continue
            count += 1
            if inventory:
                path = key[len(prefix) :]
                safe_relative(path)
                files.append(
                    {
                        "relative_path": path,
                        "locator": {"kind": "s3", "bucket": bucket, "key": key},
                        "size_bytes": int(item.findtext("s:Size", namespaces=NS)),
                        "etag": item.findtext("s:ETag", namespaces=NS).strip('"'),
                        "last_modified": item.findtext("s:LastModified", namespaces=NS),
                    }
                )
        if progress:
            progress(page, count)
        truncated = root.findtext("s:IsTruncated", namespaces=NS)
        if truncated == "false":
            return {
                "prefix": url,
                "listing": "recursive" if inventory else "shallow",
                "object_count": count,
                "child_prefixes": sorted(prefixes),
            }, files
        token = root.findtext("s:NextContinuationToken", namespaces=NS)
        if truncated != "true" or not token or token in tokens:
            raise ValueError("Invalid S3 pagination")
        tokens.add(token)
        params["continuation-token"] = token
    raise ValueError("S3 page limit reached; no partial inventory will be committed")
