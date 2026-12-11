"""Labels and browsing groups for the catalog and participant views."""

from ...core.source_policy import PUBLIC_ACCESS, has_public_manifest
from ...research.download_plan import is_public_file

GROUPS = ("All data", "MRI", "EEG", "Clinical", "Other data", "Reference")
REFERENCE = {"documentation", "release_notes", "software"}
CLINICAL = {"phenotype", "phenotype_instrument", "phenotype_domain"}
CATEGORY_NAMES = {
    "raw_imaging": "Original recordings",
    "eeg_bids": "BIDS EEG",
    "eeg_downsampled": "Downsampled EEG",
    "mri_bids": "BIDS MRI",
    "mri_derivatives": "MRI derivatives",
    "diffusion_derivatives": "Diffusion derivatives",
    "phenotype_instrument": "Clinical assessment",
    "phenotype_domain": "Assessment group",
    "phenotype": "Clinical data",
    "quality_control": "Quality control",
    "biological": "Biospecimens",
    "competition": "Challenge dataset",
}
TYPE_NAMES = {
    "t1w": "T1-weighted MRI",
    "t2w": "T2-weighted MRI",
    "bold": "Functional MRI (BOLD)",
    "dwi": "Diffusion MRI",
    "fmap": "MRI field maps",
    "native_eeg": "Original EEG",
    "bids_eeg": "BIDS EEG recordings",
    "eeg_downsampled": "Downsampled EEG",
    "eeg_events": "EEG events",
    "eeg_zarr": "EEG in Zarr format",
    "freesurfer_stats": "FreeSurfer measurements",
    "freesurfer_surfaces": "FreeSurfer surfaces",
    "phenotype": "Clinical assessments",
    "diagnoses": "Diagnoses",
}
ACCESS_NAMES = {
    "public": "Public",
    "public_anonymous_s3": "Public",
    "public_subject_license": "Public · participant terms",
    "public_noncommercial": "Public · noncommercial",
    "dua_and_loris_account": "LORIS access required",
    "dua_and_coins_account": "COINS access required",
    "nitrc_account_and_project_registration": "NITRC project access",
    "application": "Application required",
    "repository_approval": "Repository approval",
    "provider_terms": "Provider terms",
    "unavailable": "Unavailable",
    "not_available": "Unavailable",
}
PROVIDERS = {"aws_s3": "AWS S3", "openneuro": "OpenNeuro", "rbc": "Reproducible Brain Charts"}


def human_label(value: str) -> str:
    """Make a catalog key readable while retaining it in technical details."""
    return value.replace("_", " ").capitalize()


def type_label(value: str) -> str:
    """Use familiar measurement names in pickers and tables."""
    return TYPE_NAMES.get(value, human_label(value))


def access_label(value: str) -> str:
    """Explain how access differs between catalog resources."""
    return ACCESS_NAMES.get(value, human_label(value))


def resource_groups(record, types):
    """Place files by modality and keep reference material in its own group."""
    category = record["category"]
    if category in REFERENCE:
        return {"Reference"}
    if category in CLINICAL:
        return {"Clinical"}
    groups = {types.get(key, {}).get("modality") for key in record.get("data_type_ids", ())}
    groups.update(record.get("modalities", ()))
    if category.startswith("eeg_"):
        groups.add("EEG")
    if category.startswith(("mri_", "diffusion_")):
        groups.add("MRI")
    return groups.intersection({"MRI", "EEG"}) or {"Other data"}


def catalog_row(record, types):
    """Build the readable row while keeping the resource ID for selection."""
    groups = resource_groups(record, types)
    category = record["category"]
    data_type = CATEGORY_NAMES.get(category, human_label(category))
    if category == "raw_imaging" and len(groups) == 1 and groups <= {"EEG", "MRI"}:
        data_type = f"Original {next(iter(groups))}"
    return {
        **record,
        "type_label": data_type,
        "access_label": access_label(record["access"]),
        "provider_label": PROVIDERS.get(record["provider"], record["provider"].upper()),
    }


def resource_action(record):
    """Choose the next action supported by this catalog resource."""
    if is_public_file(record) or has_public_manifest(record):
        return "Set up download…"
    if record["access"] == "dua_and_loris_account":
        return "Add local table…"
    if record["access"] == "nitrc_account_and_project_registration":
        return "Use NITRC resource…"
    return ""


def matches_access(record, choice):
    """Group access options for browsing without flattening the detail label."""
    if choice == "public":
        return record["access"] in PUBLIC_ACCESS
    if choice == "restricted":
        return record["access"] not in PUBLIC_ACCESS | {"unavailable", "not_available"}
    return True
