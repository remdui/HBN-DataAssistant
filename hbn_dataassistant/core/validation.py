"""Offline HBN catalog and optional inventory validation. Requires jsonschema>=4.18."""

from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path
from urllib.parse import urlsplit

from jsonschema import Draft202012Validator, FormatChecker, ValidationError

from ..providers.urls import NITRC_RELEASE_HOST
from .catalog.load import BUNDLED_CATALOG, load_catalog, read_json
from .files import safe_relative as safe_relative

ROOT = Path(__file__).resolve().parents[1] / "schemas"
BUNDLED = BUNDLED_CATALOG
SCHEMA_NAMES = {
    "file_inventory": "file_manifest",
    "variable_registry": "data_dictionary",
    "participant_crosswalk": "participant_mapping",
}


def require(condition, message):
    """Raise a validation error with a message describing the invalid value."""
    if not condition:
        raise ValueError(message)


def validator(name, root=ROOT):
    """Use the packaged schema even when the catalog comes from another directory."""
    schema = read_json(ROOT / f"{SCHEMA_NAMES.get(name, name)}.schema.json")
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema, format_checker=FormatChecker())


def indexed(rows, key):
    """Index records by a field that must be unique."""
    result = {}
    for row in rows:
        identifier = row[key]
        require(identifier not in result, f"Duplicate {key}: {identifier}")
        result[identifier] = row
    return result


def check_catalog(catalog, root=ROOT):
    """Validate the catalog schema, cross-references, and access constraints."""
    validator("catalog", root).validate(catalog)
    records = indexed(catalog["records"], "id")
    types = indexed(catalog["data_types"], "id")
    warnings = indexed(catalog["source_conflicts"], "id")
    sources = catalog["sources"]
    indexed(catalog["releases"], "release")
    instruments, locators = set(), set()
    inventory_rows = set()
    for rid, row in records.items():
        route = row["route"]
        require(route in catalog["routes"], f"{rid}: unknown route")
        require(row["access"] in catalog["access_profiles"], f"{rid}: unknown access profile")
        require(row["source"] in sources, f"{rid}: unknown source")
        if "instrument_name_source" in row:
            require(row["instrument_name_source"] in sources, f"{rid}: unknown instrument source")
        if protocol := row.get("assessment_protocol"):
            number = protocol["inventory_row"]
            require(row["kind"] == "assessment", f"{rid}: assessment protocol needs an assessment record")
            require(number not in inventory_rows, f"{rid}: assessment inventory row mapped twice")
            inventory_rows.add(number)
        refs = row.get("related_record_ids", []) + [
            row[k] for k in ("parent_id", "manifest_record_id") if k in row
        ]
        require(
            all(ref in records and ref != rid for ref in refs), f"{rid}: invalid record reference"
        )
        require(set(row.get("data_type_ids", [])) <= types.keys(), f"{rid}: invalid data type")
        require(set(row.get("warning_ids", [])) <= warnings.keys(), f"{rid}: invalid warning")
        contract = row.get("data_contract", {})
        if "commercial_use_column" in contract:
            require(
                contract.get("grain") == "participant_availability"
                and contract["commercial_use_column"] in contract.get("documented_columns", ()),
                f"{rid}: commercial_use_column must also appear in documented_columns for participant availability",
            )
        if "relative_path" in row:
            # Component directory prefixes may have a trailing slash.
            safe_relative(
                row["relative_path"].rstrip("/")
                if row["kind"] == "dataset_component"
                else row["relative_path"]
            )
        if "parent_id" in row:
            parent = records[row["parent_id"]]
            # Detect cycles and prevent an explicitly restricted parent's access being silently weakened.
            seen = {rid}
            cursor = row
            while "parent_id" in cursor:
                pid = cursor["parent_id"]
                require(pid not in seen, f"{rid}: parent cycle")
                seen.add(pid)
                cursor = records[pid]
            pa = catalog["access_profiles"][parent["access"]]
            ca = catalog["access_profiles"][row["access"]]
            require(not pa["dua_required"] or ca["dua_required"], f"{rid}: DUA restriction lost")
            require(
                pa.get("commercial_use") != "prohibited"
                or ca.get("commercial_use") == "prohibited"
                or row.get("commercial_use") == "prohibited",
                f"{rid}: commercial restriction lost",
            )
        if route == "instrument":
            name = row["loris_instrument"]
            require(name not in instruments, f"Duplicate LORIS export name: {name}")
            instruments.add(name)
            require(row["parent_id"] == "loris", f"{rid}: wrong instrument parent")
        if route == "nemar_manifest":
            m = records[row["manifest_record_id"]]
            require(
                m.get("parent_id") == rid
                and m.get("relative_path") == "manifest.json"
                and m["route"] == "http_file",
                f"{rid}: invalid manifest linkage",
            )
            require(
                f"/{row['dataset_id']}/{row['version']}/" in m["url"],
                f"{rid}: manifest version mismatch",
            )
        if route == "manifest_member":
            parent = records[row["parent_id"]]
            require(parent["route"] == "nemar_manifest", f"{rid}: wrong manifest parent")
            require(
                f"/{parent['dataset_id']}/{parent['version']}/" in row["url"],
                f"{rid}: member locator version mismatch",
            )
        if route == "repository_member":
            require(
                records[row["parent_id"]]["route"] == "datalad_tree",
                f"{rid}: invalid repository parent",
            )
        if route in ("s3_prefix", "s3_object"):
            url = urlsplit(row["url"])
            require(
                url.scheme == "s3" and bool(url.netloc) and len(url.path) > 1,
                f"{rid}: invalid S3 locator",
            )
            require(
                (route == "s3_prefix") == url.path.endswith("/"), f"{rid}: object/prefix mismatch"
            )
        if route == "nitrc_release":
            require(
                urlsplit(row["url"]).netloc == NITRC_RELEASE_HOST
                and row["target_url"].startswith("https://"),
                f"{rid}: invalid NITRC URL",
            )
        if row["kind"] in ("file", "s3_object", "repository_file"):
            locator = (
                (row.get("parent_id"), row["relative_path"])
                if route == "repository_member"
                else row["url"]
            )
            require(locator not in locators, f"Duplicate exact file locator: {locator}")
            locators.add(locator)
    for row in catalog["releases"]:
        require(row["notes_source"] in sources, f"Unknown release source: {row['release']}")
        refs = (
            row.get("record_ids", [])
            + row.get("quality_file_ids", [])
            + ([row["notes_record_id"]] if "notes_record_id" in row else [])
        )
        require(set(refs) <= records.keys(), f"Invalid release reference: {row['release']}")
    for warning in warnings.values():
        require(
            set(warning["sources"]) <= sources.keys(), f"Unknown warning source: {warning['id']}"
        )
    for key in ("study_metadata", "tasks", "identity_and_merge"):
        require(set(catalog[key].get("sources", [])) <= sources.keys(), f"{key}: unknown source")
    require(
        catalog["phenotype_instrument_reconciliation"]["source"] in sources,
        "Unknown instrument reconciliation source",
    )
    require(
        catalog["study_metadata"]["eeg_acquisition"]["sampling_rate_exceptions_record_id"]
        in records,
        "Missing sampling exception list",
    )
    require(set(catalog["smoke_test_record_ids"]) <= records.keys(), "Unknown smoke test record")
    return records, types, locators, instruments


def read_jsonl(path, schema_name, root=ROOT):
    """Read and validate records with errors that identify the file and line."""
    v = validator(schema_name, root)
    rows = []
    with path.open(encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
                v.validate(row)
                rows.append(row)
            except Exception as exc:
                raise ValueError(f"{path}:{n}: {exc}") from exc
    return rows


def check_inventories(
    catalog, records, types, files_path=None, variables_path=None, crosswalk_path=None, root=ROOT
):
    """Validate optional file, variable, and participant mapping inventories together."""
    files = None
    if files_path:
        files = indexed(read_jsonl(files_path, "file_inventory", root), "file_id")
        identities = set()
        for fid, row in files.items():
            require(row["record_id"] in records, f"{fid}: unknown record")
            source = records[row["record_id"]]
            access = catalog["access_profiles"][source["access"]]
            require(
                not access["dua_required"] or row.get("dua_required", True),
                f"{fid}: DUA restriction lost",
            )
            require(
                (
                    source.get("commercial_use") != "prohibited"
                    and access.get("commercial_use") != "prohibited"
                )
                or row.get("commercial_use") != "allowed",
                f"{fid}: invalid commercial permission",
            )
            key = (row["record_id"], row["version_or_snapshot"], row["relative_path"])
            require(key not in identities, f"{fid}: duplicate file identity")
            identities.add(key)
            for k in ("relative_path", "local_path"):
                if k in row:
                    safe_relative(row[k])
            if row["locator"]["kind"] == "archive_member":
                safe_relative(row["locator"]["member_path"])
                require(
                    row["locator"]["parent_file_id"] in files
                    and row["locator"]["parent_file_id"] != fid,
                    f"{fid}: missing or self-referencing archive",
                )
            require(
                set(row.get("companion_file_ids", [])) <= files.keys(), f"{fid}: missing companion"
            )
            require(
                fid not in row.get("companion_file_ids", []), f"{fid}: self-referencing companion"
            )
            if "data_type_id" in row:
                require(row["data_type_id"] in types, f"{fid}: unknown data type")
        print(f"File inventory: {len(files)} rows valid")
    if variables_path:
        rows = read_jsonl(variables_path, "variable_registry", root)
        keys = set()
        for row in rows:
            require(row["record_id"] in records, "Unknown variable record")
            if files is not None:
                require(row["dictionary_file_id"] in files, "Unknown dictionary file")
            key = (
                row["record_id"],
                row["source_version"],
                row.get("instrument_id"),
                row["field_name"],
            )
            require(key not in keys, f"Duplicate variable: {key}")
            keys.add(key)
            if "age_range_years" in row:
                require(
                    row["age_range_years"][0] <= row["age_range_years"][1],
                    f"Reversed age range: {key}",
                )
        print(f"Variable registry: {len(rows)} rows valid")
    if crosswalk_path:
        rows = read_jsonl(crosswalk_path, "participant_crosswalk", root)
        keys = set()
        for row in rows:
            require(row["record_id"] in records, "Unknown crosswalk record")
            key = (row["record_id"], row["version_or_snapshot"], row["source_subject_id"])
            require(key not in keys, f"Duplicate participant mapping: {key}")
            keys.add(key)
            if files is not None:
                require(
                    set(row.get("evidence_file_ids", [])) <= files.keys(),
                    "Unknown crosswalk evidence file",
                )
        print(f"Participant crosswalk: {len(rows)} rows valid")


def self_test(catalog, root=ROOT):
    # Synthetic test rows are never written to the catalog or inventories.
    """Verify that representative broken documents are rejected offline."""
    tests = 0

    def reject(v, row):
        nonlocal tests
        require(not v.is_valid(row), f"Negative test unexpectedly passed: {row}")
        tests += 1

    f = validator("file_inventory", root)
    sample = {
        "file_id": "example",
        "record_id": "metadata_r11_1",
        "version_or_snapshot": "synthetic-test",
        "relative_path": "example.csv",
        "locator": {"kind": "http", "url": "https://example.org/example.csv"},
        "discovered_at": "2026-12-09T12:00:00Z",
        "status": "discovered",
    }
    f.validate(sample)
    reject(f, dict(sample, relative_path="../bad"))
    reject(f, dict(sample, status="verified"))
    reject(f, dict(sample, locator={"kind": "s3", "bucket": "bucket"}))
    reject(f, dict(sample, hbn_subject_id="synthetic"))
    reject(f, dict(sample, sha256="invalid"))
    c = validator("participant_crosswalk", root)
    reject(
        c,
        {
            "record_id": "metadata_r11_1",
            "version_or_snapshot": "test",
            "source_subject_id": "test",
            "status": "verified",
        },
    )
    c.validate(
        {
            "record_id": "metadata_r11_1",
            "version_or_snapshot": "test",
            "source_subject_id": "test",
            "status": "unresolved",
        }
    )
    v = validator("variable_registry", root)
    v.validate(
        {
            "record_id": "loris",
            "source_version": "test",
            "field_name": "test",
            "dictionary_file_id": "test",
        }
    )
    reject(v, {"record_id": "loris", "source_version": "test", "field_name": "test"})
    for mutate in ("duplicate", "unknown_type", "parent_cycle"):
        altered = copy.deepcopy(catalog)
        if mutate == "duplicate":
            altered["records"].append(copy.deepcopy(altered["records"][0]))
        elif mutate == "unknown_type":
            altered["records"][0]["data_type_ids"] = ["nonexistent"]
        else:
            row = next(r for r in altered["records"] if r["kind"] == "assessment")
            row["parent_id"] = row["id"]
        try:
            check_catalog(altered, root)
        except (ValueError, ValidationError):  # schema or reference failure is expected
            tests += 1
        else:
            raise ValueError(f"Negative semantic test unexpectedly passed: {mutate}")
    return tests


def main():
    """Validate a catalog and any separately supplied inventories."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path, default=BUNDLED / "catalog.json")
    parser.add_argument("--files", type=Path)
    parser.add_argument("--variables", type=Path)
    parser.add_argument("--crosswalk", type=Path)
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    catalog = load_catalog(args.catalog)
    root = args.catalog.resolve().parent
    for name in ("catalog", "file_inventory", "variable_registry", "participant_crosswalk"):
        validator(name, root)
    records, types, locators, instruments = check_catalog(catalog, root)
    print(
        f"Catalog {catalog['schema_version']}: {len(records)} unique records; {len(types)} types; {len(locators)} unique named file locators; {len(instruments)} distinct documented LORIS names"
    )
    print(
        "All four schemas, record references, routing, parent links, and exact file locator uniqueness: PASS"
    )
    check_inventories(catalog, records, types, args.files, args.variables, args.crosswalk, root)
    if args.self_test:
        print(f"Negative tests passed: {self_test(catalog, root)}")
    print("Offline validation only: no external URLs, permissions, or data content tested.")


if __name__ == "__main__":
    main()
