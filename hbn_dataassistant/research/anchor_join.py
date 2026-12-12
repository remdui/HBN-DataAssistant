"""Attach data to a primary table without multiplying its observations."""

from collections.abc import Mapping


JOIN_COVERAGE_COLUMNS = (
    "input", "matched_rows", "unmatched_rows", "primary_rows_without_key",
    "source_rows_without_key",
)


def validate_anchor_join(headers, spec, *, merge=False, join_keys=None):
    """Check that the primary table and all named matching fields are available."""
    if merge or join_keys is not None:
        raise ValueError("Choose either a primary table or an all-table merge.")
    if not isinstance(spec, Mapping) or set(spec) != {"anchor", "keys"}:
        raise ValueError("A primary table join needs an anchor name and a keys mapping.")
    anchor, sources = spec["anchor"], spec["keys"]
    if not isinstance(anchor, str) or anchor not in headers:
        raise ValueError("Choose a loaded table as the primary table.")
    if not isinstance(sources, Mapping) or not sources:
        raise ValueError("Choose at least one table to attach to the primary table.")
    for name, keys in sources.items():
        if name == anchor or name not in headers:
            raise ValueError(f"{name}: choose another loaded table to attach.")
        if not isinstance(keys, Mapping):
            raise ValueError(f"{name}: provide matching field pairs or an empty mapping for participant ID only.")
        if any(not isinstance(field, str) for field in keys.values()):
            raise ValueError(f"{name}: matching fields must be column names.")
        if "participant_id" in keys or "participant_id" in keys.values():
            raise ValueError(f"{name}: participant ID is already matched automatically.")
        if len(set(keys.values())) != len(keys):
            raise ValueError(f"{name}: choose distinct matching fields in the attached table.")
        if set(keys) - set(headers[anchor]) or set(keys.values()) - set(headers[name]):
            raise ValueError(f"{name}: one of the selected matching fields no longer exists.")


def _key(row, fields):
    values = tuple(row.get(field) for field in fields)
    if any(value is None or not str(value).strip() for value in values):
        return None
    return (row["participant_id"], *(str(value) for value in values))


def _lookup(name, rows, fields, wanted, cancelled):
    """Index the keys that can attach to the selected primary rows."""
    found = {}
    incomplete = 0
    for row in rows:
        if cancelled():
            raise InterruptedError("Table join cancelled")
        key = _key(row, fields)
        if key is None:
            incomplete += 1
        elif key in wanted:
            if key in found:
                details = " + ".join(("participant ID", *fields))
                raise ValueError(
                    f"{name} has multiple matching rows for {details}. "
                    "Add a matching field, filter the source rows, or export separate tables."
                )
            found[key] = row
    return found, incomplete


def join_to_anchor(tables, ids, spec, *, cancelled):
    """Keep the original order and row count of the primary table."""
    anchor = spec["anchor"]
    sources = spec["keys"]
    primary = tables[anchor][1]
    fields = {
        name: {field: f"{name}.{field}" for field in tables[name][0] if field != "participant_id"}
        for name in (anchor, *(name for name in tables if name in sources))
    }
    columns = ("participant_id", *(output for mapping in fields.values() for output in mapping.values()))
    rows = []
    for row in primary:
        if cancelled():
            raise InterruptedError("Table join cancelled")
        rows.append({"participant_id": row["participant_id"],
                     **{output: row.get(field) for field, output in fields[anchor].items()}})
    coverage = []
    for name, pairs in sources.items():
        keys = [_key(row, pairs) for row in primary]
        wanted = {key for key in keys if key is not None}
        found, incomplete = _lookup(name, tables[name][1], tuple(pairs.values()), wanted, cancelled)
        matched = 0
        for row, key in zip(rows, keys):
            if cancelled():
                raise InterruptedError("Table join cancelled")
            source = found.get(key)
            if source is not None:
                matched += 1
                row.update({output: source.get(field) for field, output in fields[name].items()})
        coverage.append({
            "input": name, "matched_rows": matched, "unmatched_rows": len(primary) - matched,
            "primary_rows_without_key": keys.count(None), "source_rows_without_key": incomplete,
        })
    return (columns, rows), {
        "primary_table": anchor, "primary_rows": len(primary),
        "participants_with_primary_rows": len({row["participant_id"] for row in primary}),
        "selected_participants": len(ids), "attachments": coverage,
    }
