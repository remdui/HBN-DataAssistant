"""Write study tables as data frames that base R can open with readRDS."""

def _check_cancelled(cancelled):
    if cancelled():
        raise InterruptedError("Export cancelled")


def _r_dtype(values):
    """Choose an R vector type without guessing the meaning of recorded text."""
    types = {type(value) for value in values if value is not None}
    if types == {bool}:
        return "boolean"
    if types and types <= {int, float}:
        integers = [value for value in values if type(value) is int]
        if types == {int} and all(-(2**31) < value < 2**31 for value in integers):
            return "Int32"
        if all(abs(value) <= 2**53 for value in integers):
            return "Float64"
    return "string"


def write_rds(path, columns, rows, *, cancelled):
    """Preserve column names, source codes, and missing values in a compressed RDS."""
    import pandas as pd
    import rdata

    data = {}
    for field in columns:
        values = []
        for index, row in enumerate(rows):
            if index % 4096 == 0:
                _check_cancelled(cancelled)
            values.append(row.get(field))
        dtype = _r_dtype(values)
        if dtype == "string":
            values = [None if value is None else str(value) for value in values]
            if any(value is not None and "\0" in value for value in values):
                raise ValueError(f"{field}: R text cannot contain a NUL character.")
            dtype = pd.StringDtype(storage="python")
        data[field] = pd.array(values, dtype=dtype)

    # A one-based range lets rdata encode ordinary R row names compactly.
    index = pd.RangeIndex(1, len(rows) + 1) if rows else pd.RangeIndex(0)
    _check_cancelled(cancelled)
    rdata.write_rds(path, pd.DataFrame(data, index=index))
    _check_cancelled(cancelled)
