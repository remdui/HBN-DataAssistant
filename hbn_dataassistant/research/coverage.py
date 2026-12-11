"""Count records and people separately in a loaded study or finished export."""

from collections import Counter

COVERAGE_COLUMNS = (
    "input", "resource", "version", "kind", "selected_participants",
    "participants_with_data", "participants_without_data", "records",
    "participants_with_repeated_rows",
)


def input_coverage(data, ids, *, tables=None):
    """Report each input against the same cohort, optionally using the exported rows."""
    ids = set(ids)
    rows = []
    for item in data.inputs:
        if item.name in data.tables:
            records = data.tables[item.name].rows if tables is None else tables[item.name][1]
            counts = Counter(row["participant_id"] for row in records if row["participant_id"] in ids)
            kind = "table"
            repeated = sum(count > 1 for count in counts.values())
        else:
            counts = Counter(pid for pid, _, _ in data.files[item.name] if pid in ids)
            kind = "files"
            repeated = None
        rows.append({
            "input": item.name,
            "resource": item.record_id,
            "version": item.version,
            "kind": kind,
            "selected_participants": len(ids),
            "participants_with_data": len(counts),
            "participants_without_data": len(ids) - len(counts),
            "records": sum(counts.values()),
            "participants_with_repeated_rows": repeated,
        })
    return rows
