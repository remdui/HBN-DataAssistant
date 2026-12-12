"""Select the same rows and columns for in-memory analysis and dataset exports."""

from .anchor_join import join_to_anchor, validate_anchor_join
from .filters import Filter, rules_by_table
from .table_join import merge_tables, validate_join
from .tables import Table


def _table_rows(table, ids, columns, rules, cancelled):
    """Keep the original fields available for matching even when left out of the result."""
    unknown = set(columns) - set(table.columns)
    if unknown:
        raise ValueError(f"Unknown export columns: {sorted(unknown)}")
    if len(set(columns)) != len(columns):
        raise ValueError("Duplicate export columns")
    if "participant_id" not in columns:
        columns = ("participant_id", *columns)
    rows = []
    for row in table.rows:
        if cancelled():
            raise InterruptedError("Table selection cancelled")
        if row["participant_id"] in ids and all(rule.matches(row) for rule in rules):
            rows.append(row)
    return columns, rows


def selected_tables(data, ids, columns, criteria, matching_rows, cancelled, *, names=None):
    """Apply assessment filters before projecting the fields to include."""
    columns = columns or {}
    if set(columns) - set(data.tables):
        raise ValueError("Unknown table in column selection")
    rules = rules_by_table(
        data.tables, (Filter(**rule) for rule in (criteria or {}).get("filters", ()))
    ) if matching_rows else {}
    return {
        name: _table_rows(table, ids, tuple(columns.get(name, table.columns)), rules.get(name, ()), cancelled)
        for name, table in data.tables.items() if names is None or name in names
    }


def joined_table(data, tables, ids, *, merge, join_keys, anchor_join, cancelled):
    """Apply the requested join and return coverage for primary table attachments."""
    headers = {name: table.columns for name, table in data.tables.items()}
    if anchor_join is not None:
        validate_anchor_join(headers, anchor_join, merge=merge, join_keys=join_keys)
        return join_to_anchor(tables, ids, anchor_join, cancelled=cancelled)
    if join_keys is not None and not merge:
        raise ValueError("Enable merged output to use observation keys.")
    if not merge or not tables:
        return None, None
    width = validate_join(headers, join_keys)
    return merge_tables(tables, ids, join_keys, width), None


def analysis_table(
    selection, *, name=None, columns=None, matching_rows=False, merge=False,
    join_keys=None, anchor_join=None, limit=None, cancelled=lambda: False,
):
    """Return one selected table with the same layout as the corresponding export."""
    if limit is not None and (type(limit) is not int or limit < 1):
        raise ValueError("The row limit must be a positive whole number.")
    data = selection.data
    ids = set(selection.participant_ids)
    joining = merge or join_keys is not None or anchor_join is not None
    if name is not None and joining:
        raise ValueError("Choose a single input table or a joined table.")
    if not joining:
        if name is None and len(data.tables) == 1:
            name, = data.tables
        if name not in data.tables:
            available = ", ".join(data.tables) or "none"
            raise ValueError(f"Choose a loaded input table or configure a join. Available tables: {available}.")
    names = {name} if name is not None else None
    tables = selected_tables(data, ids, columns, selection.criteria, matching_rows, cancelled, names=names)
    provenance = {
        "criteria": selection.criteria, "matching_rows": matching_rows,
        "sources": {key: data.tables[key].provenance for key in tables},
    }
    if joining:
        layout, coverage = joined_table(
            data, tables, ids, merge=merge, join_keys=join_keys, anchor_join=anchor_join, cancelled=cancelled,
        )
        if layout is None:
            raise ValueError("Load a table before joining.")
        if coverage is not None:
            provenance.update(anchor_join=anchor_join, join_coverage=coverage)
        else:
            provenance.update(merge=True, observation_keys=join_keys)
    else:
        layout = tables[name]
    fields, rows = layout
    provenance["row_count"] = len(rows)
    preview = rows if limit is None else rows[:limit]
    return Table(tuple(fields), tuple({field: row.get(field) for field in fields} for row in preview), provenance)
