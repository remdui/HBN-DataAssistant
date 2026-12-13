"""Check that offline knowledge is shipped intact, without downloading or rebuilding it."""

import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import subprocess
import tarfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
PREFIXES = ("hbn_dataassistant/resources/", "hbn_dataassistant/schemas/")
RESOURCE = PREFIXES[0]
ARCHIVE = RESOURCE + "participant_archive/"
INDEX = ARCHIVE + "hbn-participant-index.sqlite3.gz"
MANIFEST = ARCHIVE + "hbn-participant-index.manifest.json"
INVENTORIES = {
    RESOURCE + f"repository_sizes/{name}.sizes.gz"
    for name in (
        "pod2_repo_afq", "pod2_repo_all", "pod2_repo_qsiprep", "rbc_bids",
        "rbc_cpac", "rbc_fmriprep_anat", "rbc_fmriprep_func", "rbc_freesurfer",
        "rbc_freesurfer_post", "rbc_xcp_d",
    )
}
REQUIRED = INVENTORIES | {
    INDEX, MANIFEST, INDEX + ".sha256", ARCHIVE + "NOTICES.md",
    RESOURCE + "repository_sizes/NOTICES.md", RESOURCE + "archive_release.json",
    RESOURCE + "catalog.json", RESOURCE + "catalog_fields.json",
    RESOURCE + "public_file_evidence.json",
}
LARGE_ALLOWED = INVENTORIES | {INDEX}
MIB = 1024**2


def digest(stream):
    """Return byte count and SHA-256 without loading large files into memory."""
    total = 0
    sha = hashlib.sha256()
    while chunk := stream.read(MIB):
        total += len(chunk)
        sha.update(chunk)
    return total, sha.hexdigest()


def tracked_paths(root):
    raw = subprocess.check_output(["git", "ls-files", "-z"], cwd=root)
    return [path.decode("utf-8") for path in raw.split(b"\0") if path]


def source_inventory(root, paths):
    """Reject unexpected large files and fingerprint the reviewed package data."""
    paths = set(paths)
    missing = REQUIRED - paths
    if missing:
        raise ValueError(f"Required bundled files are not tracked: {sorted(missing)}")
    expected = {}
    total = 0
    for name in sorted(paths):
        path = root / name
        if path.is_symlink():
            if name.startswith(PREFIXES):
                raise ValueError(f"Bundled resource must not be a symlink: {name}")
            continue
        size = path.stat().st_size
        total += size
        if size > 100 * MIB:
            raise ValueError(f"File exceeds GitHub's regular Git limit: {name}")
        if size > 10 * MIB and name not in LARGE_ALLOWED:
            raise ValueError(f"Unexpected large tracked file; review before adding: {name}")
        if name.startswith(PREFIXES):
            with path.open("rb") as stream:
                expected[name] = digest(stream)
    manifest = json.loads((root / MANIFEST).read_text(encoding="utf-8"))
    if expected[INDEX] != (manifest["archive_bytes"], manifest["archive_sha256"]):
        raise ValueError("Bundled participant archive disagrees with its reviewed manifest")
    checksum = (root / (INDEX + ".sha256")).read_text(encoding="utf-8").split()
    if checksum != [manifest["archive_sha256"], Path(INDEX).name]:
        raise ValueError("Bundled participant checksum file disagrees with its manifest")
    print(f"Tracked tree: {total / MIB:.2f} MiB; bundled resources: "
          f"{sum(size for size, _ in expected.values()) / MIB:.2f} MiB")
    return expected


def verify_members(members, open_member, expected, *, strip_root=False):
    """Verify package data directly in an archive, without extracting anything."""
    seen = set()
    for member in members:
        name = member if isinstance(member, str) else member.name
        if strip_root:
            parts = PurePosixPath(name).parts
            name = "/".join(parts[1:])
        if not name.startswith(PREFIXES):
            continue
        if name not in expected:
            raise ValueError(f"Unexpected packaged resource: {name}")
        if name in seen:
            raise ValueError(f"Duplicate packaged resource: {name}")
        with open_member(member) as stream:
            if digest(stream) != expected[name]:
                raise ValueError(f"Packaged resource differs from checkout: {name}")
        seen.add(name)
    if missing := expected.keys() - seen:
        raise ValueError(f"Missing packaged resources: {sorted(missing)}")


def verify_distribution(path, expected):
    if path.name.endswith(".whl"):
        with zipfile.ZipFile(path) as archive:
            verify_members([name for name in archive.namelist() if not name.endswith("/")],
                           archive.open, expected)
    elif path.name.endswith(".tar.gz"):
        with tarfile.open(path, "r:gz") as archive:
            verify_members((m for m in archive if m.isfile()), archive.extractfile,
                           expected, strip_root=True)
    else:
        raise ValueError(f"Unsupported distribution: {path}")
    print(f"Verified {path.name} ({path.stat().st_size / MIB:.2f} MiB)")
    if path.stat().st_size > 100 * MIB:
        print("  Note: exceeds PyPI's default upload limit; GitHub release is unaffected.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-only", action="store_true", help="Skip built distributions")
    parser.add_argument("--dist", type=Path, default=ROOT / "dist")
    args = parser.parse_args(argv)
    try:
        expected = source_inventory(ROOT, tracked_paths(ROOT))
        if not args.source_only:
            wheels = sorted(args.dist.glob("*.whl"))
            sdists = sorted(args.dist.glob("*.tar.gz"))
            if len(wheels) != 1 or len(sdists) != 1:
                raise ValueError("Expected one wheel and one source distribution; clean dist/ first")
            for path in wheels + sdists:
                verify_distribution(path, expected)
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError,
            zipfile.BadZipFile, tarfile.TarError) as error:
        parser.exit(1, f"Distribution check failed: {error}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
