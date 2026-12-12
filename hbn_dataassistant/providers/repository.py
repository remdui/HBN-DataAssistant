"""Observe public GitHub repository revisions without cloning data."""

import hashlib
import os
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import quote, urlsplit

from ..core.files import safe_relative
from .urls import GITHUB_HOST, GITHUB_REPOSITORIES_API, datalad_repository, raw_github_file


def discover(client, url, inventory=False, *, scratch=None):
    """Resolve the default branch to a commit and optionally list its Git tree."""
    parsed = urlsplit(url)
    path = parsed.path.removesuffix(".git").strip("/")
    if parsed.netloc != GITHUB_HOST or not re.fullmatch(r"[\w.-]+/[\w.-]+", path):
        raise ValueError("Unsupported repository URL")
    api = f"{GITHUB_REPOSITORIES_API}/{path}"
    try:
        return _api_tree(client, url, api, inventory)
    except (OSError, IncompleteTree):
        if not inventory:
            raise
        return _git_tree(url, scratch)


def published_file(client, url, relative):
    """Resolve a regular Git file without reading its contents during download review."""
    owner, name = datalad_repository(url)
    safe_relative(relative)
    metadata, _ = discover(client, url)
    commit = metadata["commit"]
    api = f"{GITHUB_REPOSITORIES_API}/{owner}/{name}/git/trees/"
    tree = commit
    *folders, filename = relative.split("/")
    for folder in folders:
        tree = _find_entry(client, api + tree, folder, "tree")["sha"]
    entry = _find_entry(client, api + tree, filename, "blob")
    if entry.get("mode") not in {"100644", "100755"}:
        raise ValueError("This repository table is not stored as a regular Git file.")
    if not isinstance(entry.get("size"), int) or entry["size"] < 0:
        raise ValueError("GitHub did not provide a valid size for this repository file.")
    return commit, entry["size"], {
        "kind": "http", "url": raw_github_file(url, commit, relative), "git_blob": entry["sha"],
    }


def _find_entry(client, url, name, kind):
    """Find one exact tree or blob and validate the provider's object identifier."""
    document = client.json(url)
    if document.get("truncated") is not False or not isinstance(document.get("tree"), list):
        raise ValueError("The provider did not return a complete repository directory.")
    for entry in document["tree"]:
        if entry["path"] == name and entry["type"] == kind:
            if re.fullmatch(r"[0-9a-f]{40}", entry.get("sha", "")):
                return entry
            raise ValueError("Invalid Git object identifier")
    raise ValueError(f"{name} is absent from the current public repository revision.")


def verify_blob(path, size, expected):
    """Verify raw file bytes against the Git tree entry at the pinned revision."""
    checksum = hashlib.sha1(f"blob {size}\0".encode("ascii"), usedforsecurity=False)
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024**2), b""):
            checksum.update(block)
    if checksum.hexdigest() != expected:
        raise ValueError("Downloaded bytes differ from the pinned Git object.")


class IncompleteTree(ValueError):
    """GitHub could not return a complete recursive listing."""


def _api_tree(client, url, api, inventory):
    repo = client.json(api)
    if repo.get("private") is not False:
        raise ValueError("Repository is not confirmed public")
    branch = repo["default_branch"]
    revision = client.json(api + "/commits/" + quote(branch, safe=""))["sha"]
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ValueError("Invalid Git commit SHA")
    if inventory:
        # Git object sizes describe annex pointers, not the underlying recordings.
        tree = client.json(api + "/git/trees/" + revision + "?recursive=1")
        if tree.get("truncated") is not False or not isinstance(tree.get("tree"), list):
            raise IncompleteTree("The GitHub API did not return a complete repository tree")
        return _inventory(url, branch, revision, tree["tree"])
    return {"repository": url, "branch": branch, "commit": revision}, []


def _git_tree(url, scratch):
    """Read Git tree objects without checking out files or fetching annex content."""
    datalad_repository(url)
    with TemporaryDirectory(prefix="hbn-git-tree-", dir=scratch) as temporary:
        checkout = Path(temporary) / "tree"
        _git("clone", "--filter=blob:none", "--no-checkout", "--no-tags", "--depth=1", "--",
             url, checkout)
        branch = _git("-C", checkout, "symbolic-ref", "--short", "HEAD").decode().strip()
        revision = _git("-C", checkout, "rev-parse", "HEAD").decode().strip()
        tree = _git("-C", checkout, "ls-tree", "-r", "-z", "--full-tree", "HEAD").split(b"\x00")
    return _inventory(url, branch, revision, (_tree_entry(entry) for entry in tree if entry))


def _git(*args, input=None):
    """Read a public Git repository without applying local configuration or hooks."""
    env = {
        **os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
    }
    try:
        return subprocess.run(
            ["git", "-c", "protocol.version=2", *map(str, args)],
            input=input, check=True, capture_output=True, timeout=90, env=env,
        ).stdout
    except FileNotFoundError as exc:
        raise ValueError("Install Git to read this public repository.") from exc
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        raise ValueError("Cannot read the repository file listing from the provider. Retry later.") from exc


def _tree_entry(entry):
    header, path = entry.split(b"\t", 1)
    mode, kind, sha = header.decode("ascii").split()
    return {"mode": mode, "type": kind, "sha": sha, "path": path.decode("utf-8")}


def _inventory(url, branch, revision, entries):
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ValueError("Invalid Git commit SHA")
    files, submodules = [], []
    for entry in entries:
        path = entry["path"]
        safe_relative(path)
        if entry["type"] == "commit":
            submodules.append({"path": path, "commit": entry["sha"]})
        elif entry["type"] == "blob":
            files.append({"relative_path": path, "locator": {"kind": "repository", "commit": revision}})
    return {
        "repository": url,
        "branch": branch,
        "commit": revision,
        "inventory_scope": "git_tree_excluding_submodule_contents",
        "submodules": submodules,
    }, files
