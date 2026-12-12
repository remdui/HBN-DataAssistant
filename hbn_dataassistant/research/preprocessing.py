"""Small, explicit table preparation operations for study plans."""

from dataclasses import replace
import math


def numeric_columns(data, name, columns, *, cancelled=lambda: False):
    """Convert specified measurements to numbers, preserving missing values."""
    columns = tuple(columns)
    if not columns:
        raise ValueError("Choose at least one measurement column for numeric conversion.")

    def convert(table):
        unknown = set(columns) - set(table.columns)
        if unknown or "participant_id" in columns:
            raise ValueError(f"{name}: choose measurement columns for numeric conversion")
        rows = []
        for number, row in enumerate(table.rows, 1):
            if cancelled():
                raise InterruptedError("Preprocessing cancelled")
            values = dict(row)
            for column in columns:
                if row[column] is not None:
                    try:
                        value = float(row[column])
                        if not math.isfinite(value):
                            raise ValueError
                    except (ValueError, TypeError, OverflowError) as exc:
                        raise ValueError(
                            f"{name}: expected a finite number in {column}, row {number}"
                        ) from exc
                    values[column] = value
            rows.append(values)
        return replace(table, rows=tuple(rows))

    return data.transform_table(
        name, convert, label="numeric_columns", parameters={"columns": list(columns)}
    )
