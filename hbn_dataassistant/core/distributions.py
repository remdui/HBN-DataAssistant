"""Preferred distributions and candidate mirrors; equality is checked per file."""

import json
from pathlib import Path


PREFERENCES = Path(__file__).resolve().parents[1] / "resources" / "source_preferences.json"


def preferred_sources(catalog, record_id):
    """List known distributions in preference order for a catalog resource."""
    catalog.get(record_id)
    groups = json.loads(PREFERENCES.read_text(encoding="utf-8"))
    for group in groups:
        ordered = [group["primary"], *group["alternatives"]]
        if record_id in ordered:
            known = []
            for rid in ordered:
                try:
                    catalog.get(rid)
                except KeyError:
                    continue
                known.append(rid)
            return tuple(known)
    return (record_id,)
