"""Read catalog files and assemble a single document for validation and storage."""

import json
from pathlib import Path

from ..files import safe_relative

BUNDLED_CATALOG = Path(__file__).resolve().parents[2] / "resources"


def read_json(path: Path):
    """Read UTF-8 JSON, reporting the file name if parsing fails."""

    def unique_fields(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"{path}: duplicate JSON key {key!r}")
            result[key] = value
        return result

    try:
        return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_fields)
    except json.JSONDecodeError as exc:
        raise ValueError(f"{path}:{exc.lineno}:{exc.colno}: {exc.msg}") from exc


def load_catalog(path: Path) -> dict:
    """Load an inline catalog or assemble its record files in the listed order.

    Both layouts produce the same document. The catalog fingerprint depends on
    that document, so moving existing records into files preserves its identity.
    """
    document = read_json(path)
    if not isinstance(document, dict):
        raise ValueError(f"{path}: expected a catalog JSON object")
    if "record_files" not in document:
        return document
    if "records" in document:
        raise ValueError(f"{path}: choose either records or record_files")

    entries = document.pop("record_files")
    if (
        not isinstance(entries, list)
        or not entries
        or not all(isinstance(name, str) for name in entries)
    ):
        raise ValueError(f"{path}: record_files must be a nonempty list of JSON file paths")
    if len(set(entries)) != len(entries):
        raise ValueError(f"{path}: record_files contains a duplicate path")

    root = path.parent.resolve()
    records = []
    for name in entries:
        safe_relative(name)
        file = (root / name).resolve()
        if root not in file.parents or file.suffix != ".json":
            raise ValueError(
                f"{path}: record file must be a JSON file inside the catalog directory: {name}"
            )
        rows = read_json(file)
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise ValueError(f"{file}: expected a list of catalog records")
        records.extend(rows)
    document["records"] = records
    return document
