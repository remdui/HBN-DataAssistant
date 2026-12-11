"""Read file sizes from provider headers and pinned annex pointers."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import re
from urllib.request import Request

from ..providers.http import PUBLIC_HEADERS, open_public_https, public_opener
from ..providers.urls import public_locator_url


def _http_size(location, headers, method):
    """Read the whole-file length from HEAD or an initial one-byte range."""
    request = Request(public_locator_url(location.locator), headers=headers, method=method)
    try:
        response, _ = open_public_https(request, opener=public_opener(), timeout=6)
        with response:
            if (
                response.headers.get("Content-Type", "").lower().startswith("text/html")
                or response.headers.get("Content-Encoding", "identity").lower() != "identity"
            ):
                return None
            if response.status == 206:
                match = re.fullmatch(r"bytes 0-0/([1-9][0-9]*)", response.headers.get("Content-Range", ""))
                return int(match[1]) if match else None
            if response.status == 200:
                length = int(response.headers.get("Content-Length", "-1"))
                return length if length >= 0 else None
    except (OSError, ValueError):
        return None
    return None


def _probe_size(candidate):
    """Find a published size without transferring the research file."""
    path, location = candidate
    if location.locator["kind"] == "repository":
        from ..providers.annex import public_annex_object

        try:
            annex = public_annex_object(location.repository_url, location.locator["commit"], path)
            return annex.size if annex else None
        except (OSError, ValueError):
            return None
    headers = dict(PUBLIC_HEADERS)
    if location.locator["kind"] == "s3" and location.etag:
        headers["If-Match"] = '"' + location.etag.strip('"') + '"'
    size = _http_size(location, headers, "HEAD")
    if size is not None:
        return size
    return _http_size(location, {**headers, "Range": "bytes=0-0"}, "GET")


def fill_sizes(plan, *, max_requests=24):
    """Check a bounded number of files, leaving unreported sizes unknown."""
    candidates = [
        (offset, (item.path, item.locations[0]))
        for offset, item in enumerate(plan.files)
        if item.size is None
        and item.locations
        and item.locations[0].locator["kind"] in {"http", "s3", "repository"}
    ][:max_requests]
    if not candidates:
        return plan
    files = list(plan.files)
    with ThreadPoolExecutor(max_workers=4) as pool:
        for (offset, _), size in zip(
            candidates, pool.map(_probe_size, (loc for _, loc in candidates))
        ):
            if size is not None:
                files[offset] = replace(files[offset], size=size)
    return replace(plan, files=tuple(files))
