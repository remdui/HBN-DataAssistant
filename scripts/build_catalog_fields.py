"""Refresh the bundled field-name inventory from public HBN documentation."""

import argparse
import csv
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import re
from urllib.request import Request
from zipfile import ZipFile

from hbn_dataassistant.api import Application
from hbn_dataassistant.core.catalog.fields import FIELD_MANIFEST
from hbn_dataassistant.core.catalog.load import read_json
from hbn_dataassistant.core.files import atomic_json
from hbn_dataassistant.core.identity import TOKEN
from hbn_dataassistant.providers.http import HTTPClient, PUBLIC_HEADERS, open_public_https, public_opener
from hbn_dataassistant.providers.urls import public_locator_url
from hbn_dataassistant.research.download_plan import direct_file_plan, is_public_table

HEADER_LIMIT = 128 * 1024
DICTIONARY = "pheno_dictionary_r11"
FREESURFER = "rbc_freesurfer"


def published_header(catalog, record):
    """Read only the first line of a public delimited table."""
    request = direct_file_plan(catalog, record["id"])
    url = public_locator_url(request.files[0].locations[0].locator)
    response, _ = open_public_https(Request(url, headers=PUBLIC_HEADERS), opener=public_opener(), timeout=12)
    with response:
        if response.headers.get("Content-Type", "").lower().startswith("text/html"):
            raise ValueError("The provider returned an HTML page.")
        raw = response.readline(HEADER_LIMIT + 1)
    if not raw or len(raw) > HEADER_LIMIT:
        raise ValueError("The header is missing or exceeds the header budget.")
    delimiter = "\t" if Path(url.split("?", 1)[0]).suffix.lower() == ".tsv" else ","
    fields = next(csv.reader([raw.decode("utf-8-sig")], delimiter=delimiter, strict=True))
    if not any(fields):
        raise ValueError("No field names were present in the header.")
    if any(TOKEN.search(field.upper()) for field in fields):
        raise ValueError("The first row contains participant IDs and has no verified header.")
    fields = [name or f"(unnamed column {index})" for index, name in enumerate(fields, 1)]
    return {
        "title": "Public table",
        "version": "Header " + sha256(raw).hexdigest()[:12],
        "evidence": "Verified public header",
        "source": record["url"],
        "columns": fields,
    }


def workbook_fields(workbook):
    """Find the variable headings and keep field identifiers and declared types."""
    found = {}
    for sheet in workbook:
        name_column = type_column = None
        for row in sheet.values:
            values = [str(value).strip().casefold() if value is not None else "" for value in row]
            header = next((name for name in ("variable name", "variable") if name in values), None)
            if header:
                name_column = values.index(header)
                type_column = values.index("variable type") if "variable type" in values else None
                continue
            if name_column is None or name_column >= len(row) or not row[name_column]:
                continue
            name = str(row[name_column]).strip()
            declared = row[type_column] if type_column is not None else None
            if name:
                found[name] = str(declared).strip() if declared else ""
    return found


def public_dictionaries(catalog, local_archive):
    """Read the public workbook archive without retaining questions or participant values."""
    from openpyxl import load_workbook

    record = catalog.get(DICTIONARY)
    raw = local_archive.read_bytes() if local_archive else HTTPClient(timeout=20, max_bytes=16 * 1024**2).get(record["url"])
    dictionaries, skipped = {}, []
    version = sha256(raw).hexdigest()
    with ZipFile(BytesIO(raw)) as archive:
        for member in archive.infolist():
            name = Path(member.filename)
            if name.suffix.lower() != ".xlsx":
                continue
            if member.file_size > 2 * 1024**2:
                skipped.append(name.stem)
                continue
            book = load_workbook(BytesIO(archive.read(member)), read_only=True, data_only=True)
            try:
                fields = workbook_fields(book)
            finally:
                book.close()
            if not fields:
                skipped.append(name.stem)
                continue
            dictionaries[name.stem.casefold()] = {
                "title": name.stem,
                "version": "Release 11 · " + version[:12],
                "evidence": "HBN public data dictionary",
                "source": record["url"],
                "columns": list(fields),
                "types": {key: value for key, value in fields.items() if value},
            }
    return dictionaries, skipped


def freesurfer_reference(catalog, observations):
    """Keep the original and derived field names from a pinned public sample."""
    record = catalog.get(FREESURFER)
    evidence = {
        "Observed download headers": "Header observed in a public reference download",
        "Fields in prepared local inputs": "Study fields from a public reference download",
    }
    return [
        {
            "title": item["title"],
            "version": item["version"],
            "columns": item["columns"],
            "evidence": evidence[item["evidence"]],
            "source": record["url"],
        }
        for item in read_json(observations)
        if item["evidence"] in evidence and re.fullmatch(r"[a-f0-9]{40}", item["version"])
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dictionary-zip", type=Path, help="Local copy of the official Release 11 archive")
    parser.add_argument("--output", type=Path, default=FIELD_MANIFEST)
    parser.add_argument("--freesurfer-observations", type=Path, help="Local field inventory for a public reference download")
    args = parser.parse_args()
    catalog = Application().catalog
    manifest = read_json(args.output) if args.output.is_file() else {}
    tables = manifest.setdefault("tables", {})
    problems = {}

    def fetch(record):
        try:
            return record["id"], published_header(catalog, record), None
        except (OSError, ValueError, csv.Error) as exc:
            return record["id"], None, str(exc)

    with ThreadPoolExecutor(max_workers=5) as pool:
        for rid, header, error in pool.map(fetch, (row for row in catalog.search() if is_public_table(row))):
            if header:
                tables[rid] = [header]
            else:
                problems[rid] = error
    instruments, skipped = public_dictionaries(catalog, args.dictionary_zip)
    manifest["instruments"] = instruments
    if args.freesurfer_observations:
        reference = freesurfer_reference(catalog, args.freesurfer_observations)
        if not reference:
            parser.error("The FreeSurfer reference requires observations from a pinned public download.")
        tables[FREESURFER] = reference
    atomic_json(args.output, manifest)
    matched = sum(row.get("loris_instrument", "").casefold() in instruments for row in catalog.search())
    headers = sum(group["evidence"] == "Verified public header" for groups in tables.values() for group in groups)
    print(f"{headers} public table headers, {len(instruments)} instrument dictionaries, {matched} catalog instrument matches")
    if skipped:
        print("Spreadsheets without a recognized variable header:", ", ".join(skipped))
    for rid, error in problems.items():
        print(f"{rid}: {error}")


if __name__ == "__main__":
    main()
