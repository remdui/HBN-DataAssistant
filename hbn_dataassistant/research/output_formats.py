"""Write research tables using a shared format selection and loss-aware conversion."""

from importlib.util import find_spec
import math
from pathlib import Path
import re
import tempfile

from .tables import write_table
from .parquet_tables import write_parquet
from .rds_tables import write_rds


FORMATS = {
    "csv": ("CSV · comma-separated", ()),
    "tsv": ("TSV · tab-separated", ()),
    "xlsx": ("Excel workbook (.xlsx)", ("xlsxwriter",)),
    "sav": ("SPSS data file (.sav)", ("pandas", "pyreadstat")),
    "rds": ("R data frame (.rds)", ("pandas", "rdata")),
    "parquet": ("Parquet table (.parquet)", ("pyarrow",)),
}
NUMBER = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?\Z")
SPSS_RESERVED = {"all", "and", "by", "eq", "ge", "gt", "le", "lt", "ne", "not", "or", "to", "with"}
EXCEL_COLUMNS = 16_384
EXCEL_DATA_ROWS = 1_048_575


def available(format_id):
    """Check optional writers without importing them during GUI startup."""
    return all(find_spec(module) is not None for module in FORMATS[format_id][1])


def validate_format(format_id):
    """Report unknown choices or how to install the selected writer."""
    if format_id not in FORMATS:
        raise ValueError(f"Unknown table format: {format_id}")
    if not available(format_id):
        extra = format_id if format_id in {"parquet", "rds"} else "formats"
        raise ValueError(f"Install hbn-dataassistant[{extra}] to export {format_id.upper()} files.")


def spss_names(columns):
    """Make unique SPSS variable names and retain the original headers in the export."""
    names = {}
    used = set(SPSS_RESERVED)
    for column in columns:
        base = re.sub(r"[^A-Za-z0-9_]", "_", column)
        if not base or not base[0].isalpha():
            base = "v_" + base
        name = base[:64]
        number = 2
        while name.casefold() in used:
            suffix = f"_{number}"
            name = base[:64 - len(suffix)] + suffix
            number += 1
        used.add(name.casefold())
        names[column] = name
    return names


def _numeric(values):
    """Keep parsed measurements numeric and convert only unambiguous text values."""
    present = [value for value in values if value is not None]
    return bool(present) and all(_numeric_cell(value) for value in present)


def _numeric_cell(value):
    """Recognize finite parsed values and plain numbers within Excel's precision."""
    if isinstance(value, float):
        return math.isfinite(value)
    text = str(value)
    return bool(NUMBER.fullmatch(text)) and len(text.lstrip("-").replace(".", "")) <= 15


def _numbers(columns, rows):
    return {field for field in columns if _numeric(row.get(field) for row in rows)}


def _excel_sheets(columns, rows):
    """Split large tables into sheets that share stable observation keys."""
    if len(columns) <= EXCEL_COLUMNS and len(rows) <= EXCEL_DATA_ROWS:
        yield "Data", columns, rows, 0, None
        return

    row_key = "export_row"
    names = {field.casefold() for field in columns}
    while row_key in names:
        row_key = "_" + row_key
    identity = ("participant_id", row_key) if "participant_id" in columns else (row_key,)
    fields = tuple(field for field in columns if field != "participant_id")
    width = EXCEL_COLUMNS - len(identity)
    sheet_number = 1
    for offset in range(0, max(1, len(rows)), EXCEL_DATA_ROWS):
        batch = rows[offset:offset + EXCEL_DATA_ROWS]
        for start in range(0, max(1, len(fields)), width):
            selection = (*identity, *fields[start:start + width])
            yield f"Data {sheet_number}", selection, batch, offset, row_key
            sheet_number += 1


def _write_excel_sheet(sheet, columns, rows, numeric, offset, row_key, cancelled):
    """Write one worksheet of literal text, numbers, and optional row keys."""
    frozen = columns.index(row_key) + 1 if row_key else 1
    sheet.freeze_panes(1, frozen)
    sheet.autofilter(0, 0, len(rows), len(columns) - 1)
    for column, field in enumerate(columns):
        _excel_text(sheet, 0, column, field)
    for index, row in enumerate(rows, 1):
        if cancelled():
            raise InterruptedError("Export cancelled")
        for column, field in enumerate(columns):
            if field == row_key:
                sheet.write_number(index, column, offset + index)
                continue
            value = row.get(field)
            if value is None:
                continue
            if field in numeric:
                sheet.write_number(index, column, float(value))
            else:
                _excel_text(sheet, index, column, str(value))


def _excel(path, columns, rows, cancelled):
    from xlsxwriter import Workbook

    numeric = _numbers(columns, rows)
    with Workbook(path, {"constant_memory": True, "tmpdir": str(path.parent)}) as book:
        for name, fields, batch, offset, row_key in _excel_sheets(columns, rows):
            sheet = book.add_worksheet(name)
            _write_excel_sheet(sheet, fields, batch, numeric, offset, row_key, cancelled)


def _excel_text(sheet, row, column, value):
    if sheet.write_string(row, column, value) == -2:
        raise ValueError("A value exceeds Excel's cell length limit. Choose CSV or TSV.")


def _spss(path, columns, rows, cancelled):
    import pandas as pd
    import pyreadstat

    names = spss_names(columns)
    numeric = _numbers(columns, rows)
    data = {}
    for field in columns:
        if cancelled():
            raise InterruptedError("Export cancelled")
        values = [row.get(field) for row in rows]
        if field in numeric:
            data[names[field]] = pd.Series(values, dtype="float64")
        else:
            strings = [str(value) if value is not None else "" for value in values]
            if any(len(value.encode("utf-8")) > 32_767 or "\0" in value for value in strings):
                raise ValueError("A value cannot be stored as SPSS text. Choose CSV or TSV.")
            data[names[field]] = pd.Series(strings, dtype="object")
    labels = [field.encode("utf-8")[:255].decode("utf-8", errors="ignore") for field in columns]
    pyreadstat.write_sav(pd.DataFrame(data), str(path), column_labels=labels)


def write_output_table(path, columns, rows, *, cancelled=lambda: False):
    """Write from ordered source headers and preserve text codes as literal values."""
    format_id = path.suffix[1:]
    if format_id in {"csv", "tsv"}:
        write_table(path, columns, rows, cancelled=cancelled)
    elif format_id == "xlsx":
        _excel(path, columns, rows, cancelled)
    elif format_id == "sav":
        _spss(path, columns, rows, cancelled)
    elif format_id == "rds":
        write_rds(path, columns, rows, cancelled=cancelled)
    elif format_id == "parquet":
        write_parquet(path, columns, rows, cancelled=cancelled)
    else:
        raise ValueError(f"Unknown table format: {format_id}")


def native_table_size(name, columns, rows, *, near, cancelled):
    """Measure a native table on the same volume as the planned export."""
    with tempfile.TemporaryDirectory(prefix=".hbn-table-", dir=near) as directory:
        path = Path(directory) / name
        write_output_table(path, columns, rows, cancelled=cancelled)
        return path.stat().st_size
