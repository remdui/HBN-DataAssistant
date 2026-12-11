"""Read provider size headers without downloading data."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from urllib.request import Request

from ..providers.http import PUBLIC_HEADERS, open_public_https, public_opener
from ..providers.urls import public_locator_url


def _head_size(location):
    """Read the exact HTTP or S3 object's identity-encoded size when available."""
    headers = dict(PUBLIC_HEADERS)
    if location.locator["kind"] == "s3" and location.etag:
        headers["If-Match"] = '"' + location.etag.strip('"') + '"'
    request = Request(public_locator_url(location.locator), headers=headers, method="HEAD")
    try:
        response, _ = open_public_https(request, opener=public_opener(), timeout=6)
        with response:
            if (
                response.headers.get("Content-Type", "").lower().startswith("text/html")
                or response.headers.get("Content-Encoding", "identity").lower() != "identity"
            ):
                return None
            value = int(response.headers.get("Content-Length", "-1"))
            return value if value >= 0 else None
    except (OSError, ValueError):
        return None


def fill_sizes(plan, *, max_requests=24):
    """Probe a bounded number of unsized HTTP/S3 files, leaving other sizes unknown."""
    candidates = [
        (offset, item.locations[0])
        for offset, item in enumerate(plan.files)
        if item.size is None
        and item.locations
        and item.locations[0].locator["kind"] in {"http", "s3"}
    ][:max_requests]
    if not candidates:
        return plan
    files = list(plan.files)
    with ThreadPoolExecutor(max_workers=4) as pool:
        for (offset, _), size in zip(
            candidates, pool.map(_head_size, (loc for _, loc in candidates))
        ):
            if size is not None:
                files[offset] = replace(files[offset], size=size)
    return replace(plan, files=tuple(files))
