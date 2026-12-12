"""Write typed preparation results to a columnar table for R and Python."""


def _column_type(arrow, rows, field, cancelled):
    """Keep recorded text as text and retain numeric types from explicit preparation."""
    integer = floating_point = wide_integer = oversized_integer = False
    for row in rows:
        if cancelled():
            raise InterruptedError("Export cancelled")
        value = row.get(field)
        if value is None:
            continue
        if type(value) is int:
            integer = True
            wide_integer = wide_integer or abs(value) > 2**53
            oversized_integer = oversized_integer or not -(2**63) <= value < 2**63
        elif type(value) is float:
            floating_point = True
        else:
            return arrow.string()
    if oversized_integer or (floating_point and wide_integer):
        return arrow.string()
    if floating_point:
        return arrow.float64()
    if integer:
        return arrow.int64()
    return arrow.null()


def write_parquet(path, columns, rows, *, cancelled):
    """Use bounded row groups so a wide table does not need a second in-memory copy."""
    import pyarrow as arrow
    from pyarrow.parquet import ParquetWriter

    schema = arrow.schema([(field, _column_type(arrow, rows, field, cancelled)) for field in columns])
    batch_size = max(1, min(4096, 262_144 // max(1, len(columns))))
    with ParquetWriter(path, schema, compression="zstd") as writer:
        for start in range(0, len(rows), batch_size):
            batch = rows[start:start + batch_size]
            arrays = []
            for field in schema:
                if cancelled():
                    raise InterruptedError("Export cancelled")
                values = [row.get(field.name) for row in batch]
                if arrow.types.is_string(field.type):
                    values = [str(value) if value is not None else None for value in values]
                arrays.append(arrow.array(values, type=field.type))
            writer.write_batch(arrow.record_batch(arrays, schema=schema))
