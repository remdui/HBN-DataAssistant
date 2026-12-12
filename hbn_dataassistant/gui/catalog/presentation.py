"""Labels and browsing groups for the catalog and participant views."""

from ...core.catalog.assessments import assessment_unshared
from ...core.source_policy import PUBLIC_ACCESS, has_public_manifest
from ...research.access import LORIS, NITRC
from ...research.download_plan import is_public_file
from .taxonomy import resource_topics

CATEGORY_NAMES = {
    "raw_imaging": "Original recordings",
    "eeg_bids": "BIDS EEG",
    "eeg_downsampled": "Downsampled EEG",
    "mri_bids": "BIDS MRI",
    "mri_derivatives": "MRI derivatives",
    "diffusion_derivatives": "Diffusion derivatives",
    "phenotype_instrument": "Assessment",
    "phenotype_domain": "Assessment group",
    "phenotype": "Phenotypic data",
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
    "eeg_qc_factors": "EEG quality and derived scores",
    "eeg_legacy_processed": "Legacy preprocessed EEG",
    "native_eye": "Eye tracking",
    "freesurfer_stats": "FreeSurfer measurements",
    "freesurfer_surfaces": "FreeSurfer surfaces",
    "func_connectivity": "Functional connectivity",
    "func_timeseries": "Functional MRI time series",
    "func_maps": "Functional MRI maps",
    "confounds": "Confound time series",
    "mri_transforms_masks": "MRI transforms and masks",
    "dwi_preproc": "Preprocessed diffusion MRI",
    "tract_profiles": "Diffusion tract profiles",
    "mri_qc": "MRI quality control",
    "phenotype": "Clinical assessments",
    "diagnoses": "Diagnoses",
    "participant_metadata": "Participant metadata",
    "actigraphy": "Actigraphy",
    "voice_video": "Audio and video",
    "biospecimens": "Biological samples",
    "competition": "Research challenge data",
    "mti": "Magnetization transfer MRI",
    "dki": "Diffusion kurtosis imaging",
}
ACCESS_NAMES = {
    "public": "Public",
    "public_anonymous_s3": "Public",
    "public_subject_license": "Public · participant terms",
    "public_noncommercial": "Public · noncommercial",
    "dua_and_loris_account": "LORIS approval",
    "dua_and_coins_account": "COINS approval",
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


def catalog_row(record, types):
    """Build the readable row while keeping the resource ID for selection."""
    families = {family for family, _ in resource_topics(record, types)}
    category = record["category"]
    data_type = CATEGORY_NAMES.get(category, human_label(category))
    if category == "raw_imaging" and len(families) == 1:
        data_type = resource_topics(record, types)[0][1]
    return {
        **record,
        "type_label": data_type,
        "access_label": resource_access_label(record),
        "provider_label": PROVIDERS.get(record["provider"], record["provider"].upper()),
    }


def resource_action(record):
    """Choose the next action supported by this catalog resource."""
    if is_public_file(record) or has_public_manifest(record):
        return "Set up download…"
    if record["access"] == LORIS:
        if assessment_unshared(record):
            return ""
        return "View access and import…"
    if record["access"] == NITRC:
        return "Set up download…"
    return ""


def resource_access_label(record):
    """Show when HBN documents a measure but did not share its Release 11 rows."""
    if assessment_unshared(record):
        return "Not shared in R11"
    return access_label(record["access"])


def matches_access(record, choice):
    """Group access options for browsing without flattening the detail label."""
    if choice == "public":
        return record["access"] in PUBLIC_ACCESS
    if choice == "restricted":
        return (
            record["access"] not in PUBLIC_ACCESS | {"unavailable", "not_available"}
            and not assessment_unshared(record)
        )
    return True


def matches_release(record, release):
    """Include assessments that the publisher marks as shared in Release 11."""
    if release is None or str(record.get("release")) == release:
        return True
    return release in {"11", "11.0"} and record.get("assessment_protocol", {}).get("shared_release_11") is True
