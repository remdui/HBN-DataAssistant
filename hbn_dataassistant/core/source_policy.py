"""Catalog access and route definitions shared by indexing and acquisition."""

from ..providers.inventories import INVENTORY_ADAPTERS

PUBLIC_ACCESS = frozenset(
    {"public", "public_anonymous_s3", "public_subject_license", "public_noncommercial"}
)
MANIFEST_ROUTES = INVENTORY_ADAPTERS.keys()
PARTICIPANT_AVAILABILITY_TABLE = "metadata_r11_1"
PARTICIPANT_AVAILABILITY_ID_COLUMN = "Identifier"
# These published tables include HBN labels that cannot be linked to a GUID.
PUBLIC_TABLE_ID_COLUMNS = {
    PARTICIPANT_AVAILABILITY_TABLE: PARTICIPANT_AVAILABILITY_ID_COLUMN,
    "pod2_qc_table": "subject_id",
    "rbc_participants": "participant_id",
}


def has_public_manifest(record: dict) -> bool:
    """Determine whether a catalog record supports anonymous manifest discovery."""
    return record["route"] in MANIFEST_ROUTES and record["access"] in PUBLIC_ACCESS


def public_manifest_records(catalog):
    """List catalog resources whose manifests can be indexed anonymously."""
    return [record for record in catalog.search() if has_public_manifest(record)]
