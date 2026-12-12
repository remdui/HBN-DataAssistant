"""Provider network addresses and conversion of stored download locators.

Dataset-specific URLs belong in resources/catalog.json. These addresses
describe provider APIs and the anonymous routes the adapters support.
"""

from functools import cache
from importlib.resources import files
import json
import re
from urllib.parse import quote, urlencode, urlsplit

from ..core.files import safe_relative

NEMAR_DATA = "https://data.nemar.org"
GITHUB_HOST = "github.com"
GITHUB_REPOSITORIES_API = "https://api.github.com/repos"
S3_XML_NAMESPACE = "http://s3.amazonaws.com/doc/2006-03-01/"
NITRC_RELEASE_HOST = "www.nitrc.org"
NITRC_HOST = "fcon_1000.projects.nitrc.org"
NITRC_WILDCARD = "*.projects.nitrc.org"


@cache
def _provider_settings() -> dict:
    """Load the addresses and allowlists reviewed with the installed package."""
    path = files("hbn_dataassistant").joinpath("resources", "provider_settings.json")
    return json.loads(path.read_text(encoding="utf-8"))


def is_public_https(url: str) -> bool:
    """Recognize HTTPS locators without credentials, queries, or fragments."""
    parts = urlsplit(url)
    return (
        parts.scheme == "https"
        and bool(parts.hostname)
        and not (parts.username or parts.password or parts.query or parts.fragment)
    )


def nemar_dataset_api(dataset_id: str) -> str:
    """Return the metadata API URL for a NEMAR dataset."""
    base = _provider_settings()["nemar"]["datasets_api"]
    if not is_public_https(base):
        raise ValueError("The configured NEMAR API must be a public HTTPS URL")
    return base.rstrip("/") + "/" + dataset_id


def is_public_s3_bucket(bucket: str) -> bool:
    """Check that the bucket is approved and fits the AWS HTTPS hostname."""
    return (
        re.fullmatch(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]", bucket) is not None
        and bucket in _provider_settings()["s3"]["public_buckets"]
    )


def s3_endpoint(bucket: str) -> str:
    """Return the anonymous HTTPS endpoint for an approved HBN bucket."""
    if not is_public_s3_bucket(bucket):
        raise ValueError("Unrecognized HBN S3 bucket")
    region = _provider_settings()["s3"]["public_buckets"][bucket]
    if region is None:
        return f"https://{bucket}.s3.amazonaws.com/"
    if not isinstance(region, str) or re.fullmatch(r"[a-z]{2}(?:-[a-z]+)+-[0-9]+", region) is None:
        raise ValueError(f"Invalid AWS region configured for {bucket}")
    return f"https://{bucket}.s3.{region}.amazonaws.com/"


def datalad_repository(url: str) -> tuple[str, str]:
    """Check a public checkout URL and return its GitHub owner and repository."""
    parsed = urlsplit(url)
    if not is_public_https(url) or parsed.netloc != GITHUB_HOST:
        raise ValueError("DataLad requires a public GitHub repository URL")
    match = re.fullmatch(r"/([A-Za-z0-9-]+)/([A-Za-z0-9_.-]+)\.git", parsed.path)
    if match is None:
        raise ValueError("DataLad repository URLs must end with owner/repository.git")
    owner, repository = match.groups()
    if repository in (".", "..") or owner not in _provider_settings()["datalad"]["github_owners"]:
        raise ValueError("DataLad repository is outside the configured GitHub owners")
    return owner, repository


def raw_github_file(repository, commit, relative):
    """Make a public file URL that identifies an exact Git revision."""
    owner, name = datalad_repository(repository)
    if not re.fullmatch(r"[a-f0-9]{40}", commit):
        raise ValueError("A published Git file requires an exact commit.")
    safe_relative(relative)
    base = _provider_settings()["datalad"]["raw_github"]
    return base + quote(f"{owner}/{name}/{commit}/{relative}")


def public_locator_url(locator: dict) -> str:
    """Convert a stored HTTP or S3 object locator into an anonymous request URL."""
    if locator["kind"] == "s3":
        key = locator["key"]
        safe_relative(key)
        url = s3_endpoint(locator["bucket"]) + quote(key, safe="/")
        if version := locator.get("version_id"):
            return url + "?" + urlencode({"versionId": version})
        return url
    if locator["kind"] == "http" and is_public_https(locator["url"]):
        return locator["url"]
    raise ValueError("This location requires an unsupported download adapter")
