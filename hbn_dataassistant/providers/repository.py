"""Observe public GitHub repository revisions without cloning data."""

import re
from urllib.parse import quote, urlsplit

from ..core.files import safe_relative
from .urls import GITHUB_HOST, GITHUB_REPOSITORIES_API


def discover(client, url, inventory=False):
    """Resolve the default branch to a commit and optionally list its Git tree."""
    parsed = urlsplit(url)
    path = parsed.path.removesuffix(".git").strip("/")
    if parsed.netloc != GITHUB_HOST or not re.fullmatch(r"[\w.-]+/[\w.-]+", path):
        raise ValueError("Unsupported repository URL")
    api = f"{GITHUB_REPOSITORIES_API}/{path}"
    repo = client.json(api)
    if repo.get("private") is not False:
        raise ValueError("Repository is not confirmed public")
    branch = repo["default_branch"]
    revision = client.json(api + "/commits/" + quote(branch, safe=""))["sha"]
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ValueError("Invalid Git commit SHA")
    files = []
    if inventory:
        # Git object sizes describe annex pointers, not the underlying recordings.
        tree = client.json(api + "/git/trees/" + revision + "?recursive=1")
        if tree.get("truncated") is not False or not isinstance(tree.get("tree"), list):
            raise ValueError("Repository tree is incomplete; use DataLad for this collection")
        submodules = []
        for entry in tree["tree"]:
            path = entry["path"]
            safe_relative(path)
            if entry["type"] == "commit":
                submodules.append({"path": path, "commit": entry["sha"]})
            elif entry["type"] == "blob":
                files.append(
                    {"relative_path": path, "locator": {"kind": "repository", "commit": revision}}
                )
        return {
            "repository": url,
            "branch": branch,
            "commit": revision,
            "inventory_scope": "git_tree_excluding_submodule_contents",
            "submodules": submodules,
        }, files
    return {"repository": url, "branch": branch, "commit": revision}, []
