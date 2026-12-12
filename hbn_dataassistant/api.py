"""Public Python interface for catalog, cohort, and dataset operations."""

from .core.application import Application
from .core.catalog import Catalog, CatalogError, CatalogSummary
from .core.discovery import Discovery
from .core.observations import CheckResult
from .core.repository import CatalogRepository, SnapshotConflict
from .core.settings import Settings, SettingsError, SettingsStore
from .controllers.study import StudyController, StudySelection
from .controllers.study_config import StudyPlan
from .controllers.fields import ParticipantFields
from .controllers.maintenance import Maintenance
from .participant_archive import ParticipantArchive
from .participants import Cohort, ParticipantIndex
from .providers.nitrc import SessionStatus
from .research import Filter, Input, Workspace, export
from .research.download_plan import DownloadPlan
from .research.field_values import FieldValues
from .research.local_datasets import LocalDatasets
from .research.preprocessing import apply_preprocessing, numeric_columns, recode_values
from .research.tables import Table
from .research.transfer_progress import TransferProgress
from .research.workspace import ResearchData

__all__ = [
    "Application",
    "Catalog",
    "CatalogError",
    "CatalogRepository",
    "CatalogSummary",
    "CheckResult",
    "Cohort",
    "Discovery",
    "DownloadPlan",
    "Filter",
    "FieldValues",
    "Input",
    "LocalDatasets",
    "Maintenance",
    "ParticipantArchive",
    "ParticipantFields",
    "ParticipantIndex",
    "ResearchData",
    "Settings",
    "SettingsError",
    "SettingsStore",
    "SessionStatus",
    "SnapshotConflict",
    "StudyController",
    "StudyPlan",
    "StudySelection",
    "Table",
    "TransferProgress",
    "Workspace",
    "export",
    "apply_preprocessing",
    "numeric_columns",
    "recode_values",
]
