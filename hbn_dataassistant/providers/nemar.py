"""NEMAR public data plane. Archive tags are not HBN release numbers."""

from functools import cache
from importlib.resources import files
import json
import re
from urllib.parse import quote, urlsplit

from ..core.files import safe_relative

from .urls import NEMAR_DATA, is_public_https, nemar_dataset_api

TAG = re.compile(r"v\d+\.\d+\.\d+(?:[-+][\w.-]+)?\Z")


@cache
def _published_members():
    path = files("hbn_dataassistant").joinpath("resources", "nemar_published_members.json")
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def published_member(record):
    """Return inspected manifest entries for catalog links that need resolving."""
    if record.get("provider") == "nemar" and record.get("route") == "manifest_member":
        return _published_members().get(record["url"])
    return None


def published_member_url(record, member):
    """Keep the original dataset version when a manifest supplies a different name."""
    path = member["path"]
    safe_relative(path)
    return record["url"].rsplit("/", 1)[0] + "/" + quote(path, safe="/")


def version_tag(value):
    """Normalize a NEMAR version label for use in a pinned manifest URL."""
    if isinstance(value, dict):
        value = value.get("tag") or value.get("version") or value.get("name")
    if not isinstance(value, str):
        raise ValueError("NEMAR did not advertise a version tag")
    if not value.startswith("v"):
        value = "v" + value
    if not TAG.fullmatch(value):
        raise ValueError("Unrecognized NEMAR version tag")
    return value


def _archive_root(dataset_id: str, manifest_url: str | None) -> str:
    """Derive the collection URL from the catalog's pinned manifest."""
    if manifest_url is None:
        return f"{NEMAR_DATA}/{dataset_id}"
    if not is_public_https(manifest_url):
        raise ValueError("NEMAR manifest must have a public HTTPS URL")
    root, version, name = manifest_url.rsplit("/", 2)
    if name != "manifest.json" or urlsplit(root).path.rsplit("/", 1)[-1] != dataset_id:
        raise ValueError("NEMAR manifest URL must end in dataset ID, version, and manifest.json")
    version_tag(version)
    return root


def discover(client, dataset_id, inventory=False, *, manifest_url=None):
    """Read the advertised version from the archive documented in the catalog."""
    if not re.fullmatch(r"(?:on|nm)\d{6}", dataset_id):
        raise ValueError("Invalid NEMAR dataset ID")
    root = _archive_root(dataset_id, manifest_url)
    # The public dataset detail endpoint documents the latest version DOI.
    api = nemar_dataset_api(dataset_id)
    payload = client.json(api)
    index = payload.get("dataset", payload) if isinstance(payload, dict) else None
    if not isinstance(index, dict):
        raise ValueError("Unexpected NEMAR dataset response")
    if index.get("dataset_id", dataset_id) != dataset_id:
        raise ValueError("NEMAR dataset identifier mismatch")
    latest = index.get("latest_version") or index.get("latestVersion") or index.get("latest")
    doi = index.get("latest_version_doi")
    if isinstance(doi, str):
        match = re.search(r"\.(v\d+\.\d+\.\d+(?:[-+][\w.-]+)?)$", doi)
        if match:
            tag = version_tag(match.group(1))
        else:
            tag = version_tag(latest)
    else:
        tag = version_tag(latest)
    metadata = {
        "dataset_id": dataset_id,
        "version": tag,
        "api_url": api,
        "manifest_url": f"{root}/{tag}/manifest.json",
    }
    if isinstance(doi, str):
        metadata["version_doi"] = doi
    for field in ("license", "doi", "title", "name"):
        if isinstance(index.get(field), str):
            metadata[field] = index[field]
    files = []
    if inventory:
        manifest = client.json(metadata["manifest_url"])
        if isinstance(manifest, dict):
            manifest = manifest.get("files")
        if not isinstance(manifest, list) or not manifest:
            raise ValueError("Unexpected or empty NEMAR manifest")
        for row in manifest:
            path = row["path"]
            safe_relative(path)
            file = {
                "relative_path": path,
                "locator": {"kind": "http", "url": f'{root}/{tag}/{quote(path, safe="/")}'},
            }
            size = row.get("size_bytes", row.get("size"))
            if size is not None:
                file["size_bytes"] = size
            checksum = row.get("sha256")
            if checksum is not None:
                file["sha256"] = checksum.lower()
            files.append(file)
    return metadata, files
