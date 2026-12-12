"""Observe public GitHub repository revisions without cloning data."""

import os
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import quote, urlsplit

from ..core.files import safe_relative
from .urls import GITHUB_HOST, GITHUB_REPOSITORIES_API, datalad_repository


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
    env = {
        **os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
    }

    def git(*args):
        try:
            return subprocess.run(
                ["git", "-c", "protocol.version=2", *map(str, args)],
                check=True, capture_output=True, timeout=90, env=env,
            ).stdout
        except FileNotFoundError as exc:
            raise ValueError("Install Git to list this repository when the provider API is unavailable.") from exc
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            raise ValueError("Cannot read the repository file listing from the provider. Retry later.") from exc

    with TemporaryDirectory(prefix="hbn-git-tree-", dir=scratch) as temporary:
        checkout = Path(temporary) / "tree"
        git("clone", "--filter=blob:none", "--no-checkout", "--no-tags", "--depth=1", "--",
            url, checkout)
        branch = git("-C", checkout, "symbolic-ref", "--short", "HEAD").decode().strip()
        revision = git("-C", checkout, "rev-parse", "HEAD").decode().strip()
        tree = git("-C", checkout, "ls-tree", "-r", "-z", "--full-tree", "HEAD").split(b"\x00")
    return _inventory(url, branch, revision, (_tree_entry(entry) for entry in tree if entry))


def _tree_entry(entry):
    header, path = entry.split(b"\t", 1)
    _, kind, sha = header.decode("ascii").split()
    return {"type": kind, "sha": sha, "path": path.decode("utf-8")}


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
