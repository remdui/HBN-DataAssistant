"""Save the DOI and bibliographic metadata for the catalog's pinned NEMAR versions."""

from concurrent.futures import ThreadPoolExecutor

from hbn_dataassistant.api import Catalog
from hbn_dataassistant.core.catalog.load import BUNDLED_CATALOG
from hbn_dataassistant.core.files import atomic_json
from hbn_dataassistant.providers.http import HTTPClient
from hbn_dataassistant.providers.urls import nemar_dataset_api


def published_citation(record):
    """Match the provider's DOI to the exact version already curated in the catalog."""
    key = record["dataset_id"]
    response = HTTPClient(timeout=10, max_bytes=4 * 1024**2).json(nemar_dataset_api(key))
    data = response.get("dataset", response)
    version = record["version"]
    if data["dataset_id"] != key or data["latest_version"] != version:
        raise ValueError(f"{key} now advertises a different version. Review the catalog before updating citations.")
    doi = data["latest_version_doi"]
    if not doi.startswith("10.") or not doi.endswith("." + version):
        raise ValueError(f"{key} has no verified version DOI.")
    return key, {
        "title": data["name"],
        "authors": data["authors"],
        "year": int(data["publish_date"][:4]),
        "published": data["latest_version_at"][:10],
        "version": version,
        "doi": doi,
    }


def main():
    records = [
        record for record in Catalog().search(provider="nemar")
        if record["route"] == "nemar_manifest" and record.get("dataset_id")
    ]
    with ThreadPoolExecutor(max_workers=4) as pool:
        citations = dict(pool.map(published_citation, records))
    atomic_json(BUNDLED_CATALOG / "guide" / "nemar_citations.json", citations)
    print(f"Recorded {len(citations)} version DOIs from NEMAR.")


if __name__ == "__main__":
    main()
