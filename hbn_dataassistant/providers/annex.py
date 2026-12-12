"""Resolve the published FreeSurfer annex from an exact Git revision."""

from dataclasses import dataclass
import hashlib
from pathlib import PurePosixPath
import re
from .http import HTTPClient
from .urls import _provider_settings, datalad_repository, raw_github_file

KEY = re.compile(r"(MD5|SHA256)E-s([0-9]+)--([0-9a-f]{32,64})(?:\.[A-Za-z0-9_.-]+)?")


@dataclass(frozen=True)
class AnnexObject:
    """Content address and integrity fields recorded by the upstream annex."""

    locator: dict
    size: int
    algorithm: str
    checksum: str

    def verify(self, path):
        """Check retrieved bytes against the pointer pinned by the catalog."""
        with path.open("rb") as stream:
            checksum = hashlib.file_digest(
                stream, lambda: hashlib.new(self.algorithm, usedforsecurity=False)
            ).hexdigest()
        if checksum != self.checksum:
            raise ValueError("The file does not match the upstream annex checksum.")


def public_annex_object(repository, commit, relative, *, client=None):
    """Read only a small pinned Git pointer and locate its public S3 object."""
    owner, name = datalad_repository(repository)
    settings = _provider_settings()["datalad"]
    remote = settings["public_annex"].get(f"{owner}/{name}")
    if remote is None:
        return None
    raw = (client or HTTPClient(timeout=8, max_bytes=1024)).get(raw_github_file(repository, commit, relative))
    parsed = annex_pointer(raw)
    if parsed is None:
        return None
    name, size, algorithm, checksum = parsed
    locator = {"kind": "s3", "bucket": remote["bucket"], "key": remote["prefix"] + "/" + name}
    return AnnexObject(locator, size, algorithm, checksum)


def annex_pointer(raw):
    """Read the content length and checksum from a Git annex symlink."""
    try:
        pointer = PurePosixPath(raw.decode("ascii").strip())
    except UnicodeDecodeError:
        return None
    match = KEY.fullmatch(pointer.name)
    if not match or "objects" not in pointer.parts or pointer.parent.name != pointer.name:
        return None
    algorithm, size, checksum = match.groups()
    if len(checksum) != {"MD5": 32, "SHA256": 64}[algorithm]:
        raise ValueError("Invalid upstream annex checksum.")
    return pointer.name, int(size), algorithm.lower(), checksum
