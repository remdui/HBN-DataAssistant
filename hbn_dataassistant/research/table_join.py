"""Merge research tables using explicitly documented observation keys."""

from itertools import groupby


def validate_join(headers, mapping):
    """Validate a key layout without inspecting the participant data."""
    if mapping is None:
        return 0
    if set(headers) != set(mapping):
        raise ValueError("Choose observation keys or participant-level data for every table.")
    lengths = {len(fields) for fields in mapping.values() if fields}
    if len(lengths) != 1:
        raise ValueError("Observation tables need the same number of matching fields.")
    for name, keys in mapping.items():
        if len(set(keys)) != len(keys) or "participant_id" in keys:
            raise ValueError(f"{name}: choose distinct observation fields beyond the participant ID.")
        if set(keys) - set(headers[name]):
            raise ValueError(f"{name}: a selected observation field no longer exists.")
    return lengths.pop()


def merge_tables(tables, participants, mapping, width):
    """Join the union of observed keys and repeat participant-level context as needed."""
    observations = {}
    context = {}
    key_names = [f"observation_key_{number}" for number in range(1, width + 1)]
    columns = ["participant_id", *key_names]
    for name, (fields, rows) in tables.items():
        keys = mapping.get(name, ()) if mapping else ()
        target = observations if keys else context
        columns.extend(f"{name}.{field}" for field in fields if field != "participant_id")
        for key, values in _keyed_table(name, fields, rows, keys).items():
            target.setdefault(key, {}).update(values)
    by_person = {
        pid: list(rows) for pid, rows in groupby(sorted(observations), key=lambda key: key[0])
    }
    return columns, [
        {
            "participant_id": pid,
            **dict(zip(key_names, key[1:])),
            **context.get((pid,), {}),
            **observations.get(key, {}),
        }
        for pid in sorted(participants)
        for key in by_person.get(pid, [(pid,)])
    ]


def _keyed_table(name, fields, rows, keys):
    """Reject ambiguous rows before writing an export."""
    result = {}
    for row in rows:
        parts = tuple(row.get(field) for field in keys)
        if any(value is None or not str(value).strip() for value in parts):
            raise ValueError(f"{name} has a missing observation key. Check the rows and fields used to match.")
        key = (row["participant_id"], *(str(value) for value in parts))
        if key in result:
            grain = "observation key" if keys else "selected participant"
            raise ValueError(
                f"{name} has repeated rows for a {grain}. Refine the keys or export separate tables."
            )
        result[key] = {f"{name}.{field}": row.get(field) for field in fields if field != "participant_id"}
    return result
