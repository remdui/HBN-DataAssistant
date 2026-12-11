"""Verify NEMAR README and CHANGES links against their exact published manifests."""

from concurrent.futures import ThreadPoolExecutor
from functools import partial

from hbn_dataassistant.api import Application
from hbn_dataassistant.core.catalog.load import BUNDLED_CATALOG
from hbn_dataassistant.core.files import atomic_json
from hbn_dataassistant.core.provenance import now
from hbn_dataassistant.providers.http import HTTPClient


def check(catalog, group):
    parent, records = group
    dataset = catalog.get(parent)
    manifest_url = catalog.get(dataset["manifest_record_id"])["url"]
    manifest = HTTPClient(timeout=12, max_bytes=16 * 1024**2).json(manifest_url)
    if not isinstance(manifest, list) or not manifest:
        raise ValueError(f"{parent} did not return a file manifest")
    names = {entry["path"] for entry in manifest}
    checked_at = now()
    result = {}
    for record in records:
        candidate = record["relative_path"]
        path = next((name for name in (candidate, candidate + ".md") if name in names), None)
        result[record["url"]] = {"path": path, "manifest": manifest_url, "checked_at": checked_at}
    return result


def main():
    catalog = Application().catalog
    groups = {}
    for record in catalog.search(provider="nemar"):
        if record.get("route") == "manifest_member" and record.get("relative_path") in {"README", "CHANGES"}:
            groups.setdefault(record["parent_id"], []).append(record)
    checked = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        for result in pool.map(partial(check, catalog), groups.items()):
            checked.update(result)
    atomic_json(BUNDLED_CATALOG / "nemar_published_members.json", dict(sorted(checked.items())))
    print(f"Checked {len(checked)} documentation links against NEMAR manifests.")


if __name__ == "__main__":
    main()
