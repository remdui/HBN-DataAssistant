"""A participant's measurements, local artifacts, and published evidence."""

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from ..tables import Table

if TYPE_CHECKING:
    from ...participants import Cohort


class ParticipantCaseNotFound(ValueError):
    """The ID could not be tied to the archive or local data."""


@dataclass(frozen=True)
class CaseTable:
    """Rows for this participant from one identified source."""

    name: str
    record_id: str
    version: str
    origin: str
    table: Table
    path: Path | None = None


@dataclass(frozen=True)
class CaseFile:
    """A local path with participant-level evidence and optional session labels."""

    path: Path
    record_id: str
    version: str
    evidence: str
    relative_path: str
    member: str = ""


@dataclass(frozen=True)
class CasePackage:
    """A managed download or export that includes the participant."""

    name: str
    kind: str
    path: Path
    evidence: str
    record_id: str = ""


@dataclass
class LocalCaseData:
    """Items inspected from registered inputs and verified local receipts."""

    tables: list[CaseTable] = field(default_factory=list)
    files: dict[Path, CaseFile] = field(default_factory=dict)
    packages: list[CasePackage] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class ParticipantCase:
    """The displayed case and the exact single-participant download scope."""

    cohort: "Cohort"
    archive: dict
    sources: tuple[dict, ...]
    tables: tuple[CaseTable, ...]
    files: tuple[CaseFile, ...]
    packages: tuple[CasePackage, ...]
    issues: tuple[str, ...]

    @property
    def participant_id(self) -> str:
        """Return the sole participant represented by the case."""
        return self.cohort.participant_ids[0]

    def summary(self) -> dict:
        """Describe the case without serializing any measured values."""
        return {
            "participant_id": self.participant_id,
            "sources": len(self.sources),
            "tables": len(self.tables),
            "files": len(self.files),
            "packages": len(self.packages),
            "issues": self.issues,
        }
