"""Describe the file choices the download form can pass to the shared planner."""

from dataclasses import dataclass, replace

from ...research.bids_events import offers_event_tables
from ...research.rbc import DOWNLOAD_SUFFIXES, offers_precomputed_tables


@dataclass(frozen=True)
class FileChoice:
    """A researcher-facing file group and its corresponding planning options."""

    label: str
    description: str
    kind: str = "files"
    suffixes: tuple[str, ...] = ()
    folder_suffix: str = ""
    repository_only: bool = False


TABLES = FileChoice(
    "Measurement tables",
    "Regional thickness, area and volume, plus whole-brain measures. Ready to use as study tables.",
    "rbc",
)
NATIVE = FileChoice(
    "FreeSurfer subject folders",
    "Packaged FreeSurfer outputs in each participant’s own anatomy, including surfaces and segmentations.",
    suffixes=("_freesurfer.tar.xz",),
    folder_suffix="_subject_folders",
)
FSAVERAGE = FileChoice(
    "Surfaces in fsaverage space",
    "Surface files aligned to FreeSurfer’s fsaverage template.",
    suffixes=("_fsaverage.tar.xz",),
    folder_suffix="_fsaverage",
)
FSLR = FileChoice(
    "Surfaces in fsLR space",
    "Surface files aligned to the fsLR template at 164k density.",
    suffixes=("_fsLR_den-164k.tar.xz",),
    folder_suffix="_fslr",
)
FREESURFER_ALL = FileChoice(
    "All participant outputs",
    "Includes the measurement tables, FreeSurfer subject folders and both template surface packages. "
    "Raw MRI is available separately in the Catalog.",
    suffixes=(*DOWNLOAD_SUFFIXES, *NATIVE.suffixes, *FSAVERAGE.suffixes, *FSLR.suffixes),
    folder_suffix="_participant_outputs",
)
EVENTS = FileChoice(
    "Task events and definitions",
    "Event timing, codes and their definitions. Useful for behavioural analyses.",
    "bids_events",
    folder_suffix="_events",
)
REPOSITORY = FileChoice(
    "Files listed in this repository",
    "Includes the files this repository lists directly. Linked datasets have separate downloads. "
    "Some files may require DataLad.",
    repository_only=True,
)
COLLECTION = FileChoice("All available files", "Includes every listed file for the selected participants.")


def file_choices(record):
    """Give each resource the file choices supported by its published layout."""
    if record["id"] == "rbc_freesurfer":
        repository = replace(REPOSITORY, folder_suffix="_repository")
        return TABLES, NATIVE, FSAVERAGE, FSLR, FREESURFER_ALL, repository
    complete = REPOSITORY if record["route"] == "datalad_tree" else COLLECTION
    if offers_precomputed_tables(record):
        return TABLES, replace(complete, folder_suffix="_all_files")
    if offers_event_tables(record):
        return complete, EVENTS
    return (complete,)
