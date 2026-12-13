"""Small, explicit table preparation operations for study plans."""

from collections.abc import Mapping
from dataclasses import replace
import math


def numeric_columns(data, name, columns, *, decimal=".", cancelled=lambda: False):
    """Convert specified measurements to numbers using the declared decimal mark."""
    if isinstance(columns, str):
        raise ValueError("Provide a list of measurement column names.")
    columns = tuple(columns)
    if not columns or any(not isinstance(field, str) for field in columns):
        raise ValueError("Choose at least one measurement column for numeric conversion.")
    if decimal not in (".", ","):
        raise ValueError("Choose a dot or comma as the decimal mark.")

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
                if (stored := row.get(column)) is not None:
                    try:
                        if decimal == "," and isinstance(stored, str):
                            if "." in stored:
                                raise ValueError
                            stored = stored.replace(",", ".")
                        value = float(stored)
                        if not math.isfinite(value):
                            raise ValueError
                    except (ValueError, TypeError, OverflowError) as exc:
                        raise ValueError(
                            f"{name}: expected a finite number in {column}, row {number}"
                        ) from exc
                    values[column] = value
            rows.append(values)
        return replace(table, rows=tuple(rows))

    parameters = {"columns": list(columns)}
    if decimal != ".":
        parameters["decimal"] = decimal
    return data.transform_table(name, convert, label="numeric_columns", parameters=parameters)


def recode_values(data, name, column, output, mapping, *, unmapped="error", cancelled=lambda: False):
    """Create a column from exact source codes while keeping the original column."""
    table = data.tables.get(name)
    if table is None or column not in table.columns or column == "participant_id":
        raise ValueError("Choose an existing measurement column to recode.")
    if not isinstance(output, str) or not output.strip() or output != output.strip() or output in table.columns:
        raise ValueError("Choose a new column name without surrounding spaces.")
    if unmapped not in {"error", "keep"}:
        raise ValueError("Choose whether to keep source values that have no recode rule.")
    if not isinstance(mapping, Mapping) or not mapping:
        raise ValueError("Provide at least one source code and replacement.")
    for code, replacement in mapping.items():
        if not isinstance(code, str) or not code.strip() or code != code.strip():
            raise ValueError("Recode rules use exact, non-empty source codes.")
        if replacement is not None and (
            type(replacement) not in (str, int, float)
            or isinstance(replacement, str) and not replacement.strip()
            or isinstance(replacement, float) and not math.isfinite(replacement)
        ):
            raise ValueError("Recode results must be text, finite numbers, or null for missing.")

    def convert(source):
        rows = []
        for number, row in enumerate(source.rows, 1):
            if cancelled():
                raise InterruptedError("Preprocessing cancelled")
            value = row.get(column)
            code = str(value)
            if value is not None and code not in mapping and unmapped == "error":
                raise ValueError(f"{name}.{column}: row {number} has a code without a recode rule.")
            rows.append({**row, output: None if value is None else mapping.get(code, value)})
        return replace(source, columns=(*source.columns, output), rows=tuple(rows))

    return data.transform_table(
        name, convert, label="recode_values",
        parameters={"column": column, "output": output, "mapping": dict(mapping), "unmapped": unmapped},
    )


PREPARATION_OPERATIONS = {"numeric_columns": numeric_columns, "recode_values": recode_values}


def preparation_steps(data):
    """Collect the steps needed to reproduce the prepared tables."""
    steps = []
    for name, table in data.tables.items():
        for step in table.provenance.get("preprocessing", ()):
            if step["name"] not in PREPARATION_OPERATIONS:
                raise ValueError(f"{name}: custom preprocessing must be saved as a new input table first.")
            steps.append({"operation": step["name"], "input": name, **step["parameters"]})
    return steps


def apply_preprocessing(data, steps, *, cancelled=lambda: False):
    """Apply ordered, replayable preparation from a study plan or a script."""
    if not isinstance(steps, (list, tuple)):
        raise ValueError("Preparation must be a list of steps.")
    for number, step in enumerate(steps, 1):
        if cancelled():
            raise InterruptedError("Preprocessing cancelled")
        if not isinstance(step, Mapping):
            raise ValueError(f"Preparation step {number} needs an operation and input.")
        parameters = dict(step)
        operation = parameters.pop("operation", None)
        name = parameters.pop("input", None)
        if not isinstance(operation, str) or operation not in PREPARATION_OPERATIONS:
            raise ValueError(f"Preparation step {number} has an unknown operation.")
        if not isinstance(name, str) or name not in data.tables:
            raise ValueError(f"Preparation step {number} needs a loaded table name.")
        try:
            data = PREPARATION_OPERATIONS[operation](data, name, **parameters, cancelled=cancelled)
        except TypeError as exc:
            raise ValueError(f"Preparation step {number} has invalid options for {operation}.") from exc
    return data
