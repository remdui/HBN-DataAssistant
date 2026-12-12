"""Explain gaps using catalog access rules and observed participant evidence."""

from ..core.source_policy import has_public_manifest
from ..core.catalog.assessments import assessment_unshared, instrument_keys

NITRC = "nitrc_account_and_project_registration"
LORIS = "dua_and_loris_account"


def registered_loris_inputs(application):
    """Return registered local LORIS tables that are present on disk."""
    from pathlib import Path

    clinical = {record["id"] for record in application.catalog.search(access=LORIS)}
    return [
        item
        for item in application.workspace.inputs()
        if item.kind == "table" and item.record_id in clinical and Path(item.path).is_file()
    ]


def access_gaps(
    application, *, participants=None, data_types=(), record_ids=(), cohort=None, prepared=None,
    download_plan=None,
):
    """Report gaps for the requested sources or measurements, or for the whole catalog."""
    ids = set(participants) if participants is not None else None
    catalog = application.catalog
    records = catalog.search()
    types = set(data_types)
    selected = {catalog.get(record_id)["id"] for record_id in record_ids}
    relevant = [
        row
        for row in records
        if (not types and not selected)
        or row["id"] in selected
        or types.intersection(row.get("data_type_ids", ()))
        or row["access"] == LORIS
        and "phenotype" in types
    ]
    releases = {row["release"]: row for row in catalog.section("releases")}
    session = application.nitrc
    indexed = {}
    if cohort is not None and download_plan is None:
        indexed = cohort.index.record_members(cohort.participant_ids, cohort.snapshots)
    registered = {item.record_id for item in registered_loris_inputs(application)}
    local = {}
    local_tables = {}
    if prepared is not None:
        membership = prepared.membership()
        for item in prepared.inputs:
            target = local_tables if item.kind == "table" else local
            target.setdefault(item.record_id, set()).update(membership.get(item.name, ()))

    gaps = []
    for record in relevant:
        rid = record["id"]
        reason = None
        reported = observed = None
        evidence = None
        if record["access"] == NITRC:
            loaded = local.get(rid)
            if loaded is not None and (ids is None or ids <= loaded):
                continue
            release = releases.get(record.get("release"), {})
            reported = release.get(f"native_{record.get('modality', '').lower()}_subjects")
            if rid in session.inventories:
                observed = {archive.participant for archive in session.inventories[rid]}
                evidence = "verified_nitrc_listing"
            elif rid in session.public_membership:
                observed = session.public_membership[rid]
                evidence = "public_nitrc_archive_listing"
            if session.status.browser_required:
                reason = "nitrc_browser_verification_required"
            elif not session.signed_in:
                reason = {
                    "signed_out": "nitrc_sign_in_required",
                    "credentials_rejected": "nitrc_sign_in_required",
                    "project_unconfirmed": "nitrc_project_access_unconfirmed",
                    "unavailable": "nitrc_provider_unavailable",
                }[session.status.state]
            elif not session.supports_release(record):
                reason = "use_nitrc_browser"
            elif observed is None:
                reason = "release_inventory_not_checked"
            elif ids is None or ids <= observed:
                continue
            else:
                reason = "cohort_members_not_listed"
        elif record["access"] == LORIS:
            if record["route"] == "manual_export" and prepared is None and rid in registered:
                reason = "local_csv_registered_check_instruments"
            elif (
                record["route"] == "manual_export" and prepared is not None and rid in local_tables
            ):
                reason = "local_csv_loaded_check_instruments"
                observed = local_tables[rid]
                evidence = "loaded_local_table"
            elif rid in local_tables:
                observed = local_tables[rid]
                evidence = "loaded_local_table"
                if ids is None or ids <= observed:
                    continue
                reason = "clinical_rows_missing_in_loaded_table"
            elif rid in registered and prepared is None:
                continue
            elif rid in registered:
                reason = "clinical_table_not_in_selected_inputs"
            elif assessment_unshared(record):
                reason = "clinical_measure_unshared"
            else:
                reason = "clinical_export_required"
        elif (
            cohort is not None and has_public_manifest(record) and (rid in selected or not selected)
        ):
            if download_plan and download_plan.record_id == rid:
                observed = set(download_plan.participants)
                evidence = "planned_files"
            else:
                observed = indexed.get(rid)
                evidence = "pinned_participant_index" if observed is not None else None
            if observed is None:
                reason = "no_indexed_files_for_scope"
            elif ids is not None and ids - observed:
                reason = (
                    "cohort_members_without_planned_files" if evidence == "planned_files"
                    else "cohort_members_without_indexed_files"
                )
        if reason is None:
            continue
        gaps.append(
            {
                "record_id": rid,
                "name": record["name"],
                "provider": record["provider"],
                "release": record.get("release"),
                "instrument": ", ".join(instrument_keys(record)),
                "reason": reason,
                "provider_reported_release_participants": reported,
                "cohort_participants": len(ids) if ids is not None else None,
                "observed_cohort_participants": (
                    len(ids & observed) if ids is not None and observed is not None else None
                ),
                "observed_listing_participants": len(observed) if observed is not None else None,
                "observed_count_source": evidence,
            }
        )
    return gaps
