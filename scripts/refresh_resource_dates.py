"""Record Last-Modified headers for direct public files without downloading them."""

from concurrent.futures import ThreadPoolExecutor
from email.utils import parsedate_to_datetime
from urllib.request import Request

from hbn_dataassistant.api import Catalog
from hbn_dataassistant.core.catalog.load import BUNDLED_CATALOG, read_json
from hbn_dataassistant.core.files import atomic_json
from hbn_dataassistant.providers.http import PUBLIC_HEADERS, open_public_https, public_opener
from hbn_dataassistant.providers.urls import public_locator_url
from hbn_dataassistant.research.download_plan import direct_file_plan, is_public_file


def file_date(catalog, record):
    """Report a date only when the file endpoint supplies a usable header."""
    plan = direct_file_plan(catalog, record["id"])
    url = public_locator_url(plan.files[0].locations[0].locator)
    request = Request(url, method="HEAD", headers=PUBLIC_HEADERS)
    try:
        response, _ = open_public_https(request, opener=public_opener(), timeout=6)
        with response:
            if response.status != 200 or response.headers.get("Content-Type", "").lower().startswith("text/html"):
                return None
            value = response.headers.get("Last-Modified")
            if value:
                return {
                    "date": parsedate_to_datetime(value).date().isoformat(),
                    "url": url, "catalog_url": record["url"], "version": plan.version,
                }
    except (OSError, ValueError):
        return None


def main():
    catalog = Catalog()
    path = BUNDLED_CATALOG / "guide" / "file_dates.json"
    known = read_json(path) if path.exists() else {}
    records = [row for row in catalog.search() if is_public_file(row)]
    kept = {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        for record, fact in zip(records, pool.map(lambda row: file_date(catalog, row), records)):
            key = record["id"]
            if fact:
                kept[key] = fact
            elif known.get(key, {}).get("catalog_url") == record["url"]:
                kept[key] = known[key]
    atomic_json(path, dict(sorted(kept.items())))
    print(f"Recorded provider file modification dates for {len(kept)} of {len(records)} direct public files.")


if __name__ == "__main__":
    main()
