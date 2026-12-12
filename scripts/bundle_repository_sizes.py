"""Package exact content sizes from a pinned public repository."""

import argparse
import gzip
from io import BytesIO
import json
from pathlib import Path
import posixpath
from tempfile import NamedTemporaryFile, TemporaryDirectory

from hbn_dataassistant.api import Application
from hbn_dataassistant.core.provenance import now
from hbn_dataassistant.participant_archive.audit.repository_sizes import DIRECTORY, path_key
from hbn_dataassistant.providers.annex import annex_pointer
from hbn_dataassistant.providers.http import HTTPClient
from hbn_dataassistant.providers.repository import _git, _tree_entry
from hbn_dataassistant.providers.urls import GITHUB_REPOSITORIES_API, datalad_repository


def _blobs(checkout, objects):
    """Read the selected small Git blobs in one call."""
    if not objects:
        return
    request = ("\n".join(objects) + "\n").encode("ascii")
    response = BytesIO(_git("-C", checkout, "cat-file", "--batch", input=request))
    for object_id in objects:
        header = response.readline().split()
        if header[:2] != [object_id.encode("ascii"), b"blob"] or len(header) != 3:
            raise ValueError("Git did not return the exact annex pointer blob")
        raw = response.read(int(header[2]))
        if response.read(1) != b"\n":
            raise ValueError("Git returned an incomplete annex pointer")
        yield object_id, raw


def _regular_sizes(checkout, objects):
    """Count ordinary Git blobs, distinguishing small annex and Git LFS pointers."""
    if not objects:
        return {}
    request = ("\n".join(objects) + "\n").encode("ascii")
    response = _git("-C", checkout, "cat-file", "--batch-check", input=request)
    sizes = {}
    for line in response.decode("ascii").splitlines():
        sha, kind, size = line.split()
        if kind != "blob" or sha not in objects:
            raise ValueError("Git returned a different object from the reviewed tree")
        sizes[sha] = int(size)
    if sizes.keys() != objects.keys():
        raise ValueError("Git did not report all regular blob sizes")
    candidates = [sha for sha, size in sizes.items() if size <= 4096]
    for sha, body in _blobs(checkout, candidates):
        if body.startswith(b"version https://git-lfs.github.com/spec/"):
            del sizes[sha]
        elif body.startswith(b"/annex/objects/"):
            key = body.strip().rsplit(b"/", 1)[-1]
            if pointer := annex_pointer(body.strip() + b"/" + key):
                sizes[sha] = pointer[1]
            else:
                del sizes[sha]
    return sizes


def _relative_sizes(links, relative, pointers, ordinary, blobs):
    """Resolve links to files in the same pinned tree without checking them out."""
    aliases = {}
    for entry in links:
        body = relative.get(entry["sha"])
        if body is None:
            continue
        path = entry["path"]
        target = posixpath.normpath(posixpath.join(posixpath.dirname(path), body))
        if not posixpath.isabs(target) and not target.startswith("../"):
            aliases[path] = target
    needed = set(aliases.values())
    known = {entry["path"]: pointers[entry["sha"]] for entry in links
             if entry["path"] in needed and entry["sha"] in pointers}
    known.update((entry["path"], blobs[entry["sha"]]) for entry in ordinary
                 if entry["path"] in needed and entry["sha"] in blobs)
    resolved = {}
    for path in aliases:
        target = path
        visited = set()
        while target in aliases and target not in known and target not in visited:
            visited.add(target)
            target = aliases[target]
        if target in known:
            size = known[target]
            resolved.update((match, size) for match in visited)
            known.update((match, size) for match in visited)
    return resolved


def inventory(record, scratch, max_git_mib, *, include_git_blobs=False, filtered=False):
    """Read a shallow Git pack without checking out or fetching research data."""
    repository = record["url"]
    owner, name = datalad_repository(repository)
    metadata = HTTPClient().json(f"{GITHUB_REPOSITORIES_API}/{owner}/{name}")
    if metadata.get("private") is not False:
        raise ValueError("The provider has not confirmed that this repository is public")
    if metadata["size"] > max_git_mib * 1024:
        raise ValueError(f"Git repository exceeds the {max_git_mib} MiB metadata budget")

    with TemporaryDirectory(prefix="hbn-annex-metadata-", dir=scratch) as temporary:
        checkout = Path(temporary) / "tree"
        filters = ("--filter=blob:limit=4096",) if filtered or not include_git_blobs else ()
        _git("clone", "--no-checkout", "--no-tags", "--depth=1", "--single-branch",
             *filters, "--", repository, checkout)
        revision = _git("-C", checkout, "rev-parse", "HEAD").decode("ascii").strip()
        tree = _git("-C", checkout, "ls-tree", "-r", "-z", "--full-tree", "HEAD")
        entries = [_tree_entry(line) for line in tree.split(b"\0") if line]
        links = [entry for entry in entries if entry["mode"] == "120000"]
        sizes, relative = {}, {}
        for sha, raw in _blobs(checkout, dict.fromkeys(entry["sha"] for entry in links)):
            if pointer := annex_pointer(raw):
                sizes[sha] = pointer[1]
            elif include_git_blobs:
                try:
                    relative[sha] = raw.decode("utf-8")
                except UnicodeDecodeError:
                    continue
        ordinary = [entry for entry in entries if entry["mode"] in {"100644", "100755"}] if include_git_blobs else []
        blobs = _regular_sizes(checkout, dict.fromkeys(entry["sha"] for entry in ordinary))
    files = [(path_key(entry["path"]), sizes[entry["sha"]]) for entry in links if entry["sha"] in sizes]
    files.extend((path_key(entry["path"]), blobs[entry["sha"]]) for entry in ordinary if entry["sha"] in blobs)
    aliases = _relative_sizes(links, relative, sizes, ordinary, blobs) if relative else {}
    files.extend((path_key(path), size) for path, size in aliases.items())
    if len(dict(files)) != len(files):
        raise ValueError("A path key collision prevents publication of this inventory")
    return {
        "repository": repository, "commit": revision, "checked_at": now(),
        "git_files": sum(entry["type"] == "blob" for entry in entries),
        "submodules": sum(entry["type"] == "commit" for entry in entries),
        "regular_sizes": sum(entry["sha"] in blobs for entry in ordinary),
        "relative_sizes": len(aliases),
        "known_files": len(files), "size_bytes": sum(size for _, size in files),
    }, files


def write_manifest(path, metadata, entries):
    """Replace the compressed manifest only after a complete inventory."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
    try:
        header = json.dumps(metadata, sort_keys=True).encode("utf-8") + b"\n"
        with temporary.open("wb") as stream, gzip.GzipFile(
            filename="", fileobj=stream, mode="wb", mtime=0, compresslevel=6,
        ) as compressed:
            compressed.write(header)
            block = bytearray()
            for key, size in sorted(entries):
                block.extend(key + size.to_bytes(8, "big"))
                if len(block) >= 1024**2:
                    compressed.write(block)
                    block.clear()
            compressed.write(block)
        temporary.chmod(0o644)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("resources", nargs="+", help="Catalog IDs for public DataLad collections")
    parser.add_argument("--scratch", type=Path, help="Local volume for temporary Git metadata")
    parser.add_argument("--output", type=Path, default=DIRECTORY)
    parser.add_argument("--max-git-mib", type=int, default=128)
    parser.add_argument("--include-git-blobs", action="store_true", help="Check ordinary Git file sizes too")
    parser.add_argument("--filtered", action="store_true", help="Fetch larger ordinary Git objects on demand")
    args = parser.parse_args()
    app = Application()
    errors = 0
    for record_id in args.resources:
        record = app.catalog.get(record_id)
        try:
            if record["route"] != "datalad_tree":
                raise ValueError("Choose a public DataLad collection")
            metadata, files = inventory(
                record, args.scratch, args.max_git_mib,
                include_git_blobs=args.include_git_blobs, filtered=args.filtered,
            )
            if not files:
                raise ValueError("No annex sizes were recovered")
            write_manifest(args.output / f"{record_id}.sizes.gz", metadata, files)
            print(f"{record_id}: {len(files):,} of {metadata['git_files']:,} files at {metadata['commit']}", flush=True)
        except (OSError, ValueError) as error:
            print(f"{record_id}: {error}", flush=True)
            errors += 1
    return bool(errors)


if __name__ == "__main__":
    raise SystemExit(main())
