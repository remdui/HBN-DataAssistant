"""Conservative identity and file classification for HBN distributions.

A valid-looking GUID is not evidence that an arbitrary external dataset is HBN.
Call these functions only for a known HBN resource. Never infer a crosswalk
from a competition ID, demographics, or row ordering.
"""

import re
from pathlib import PurePosixPath

# Examples in the official HBN releases use two letters, three digits and
# three alphanumeric characters. Keep exceptions unresolved, not guessed.
GUID = re.compile(r"NDAR[A-Z]{2}[0-9]{3}[A-Z0-9]{3}\Z")
ENTITY = re.compile(r"(?:^|_)([a-zA-Z]+)-([a-zA-Z0-9]+)(?=_|$)")
TOKEN = re.compile(r"(?<![A-Za-z0-9])(?:sub-)?(NDAR[A-Z]{2}[0-9]{3}[A-Z0-9]{3})(?![A-Za-z0-9])")


def normalize(value):
    """Normalize an HBN GUID and return None for an unrecognized identifier."""
    value = str(value).strip().removeprefix("sub-").upper()
    return value if GUID.fullmatch(value) else None


def path_identity(path):
    """Return a GUID only when all tokens in a relative path agree."""
    matches = set(TOKEN.findall(path))
    return next(iter(matches)) if len(matches) == 1 else None


def entities(path):
    """Read BIDS acquisition entities, leaving conflicting session labels unresolved."""
    p = PurePosixPath(path)
    name = p.name.split(".", 1)[0]
    result = dict(ENTITY.findall(name))
    for component in p.parts[:-1]:
        if component.lower().startswith("ses-"):
            value = component[4:]
            if "ses" in result and result["ses"] != value:
                return {}
            result["ses"] = value
    return {key: value for key, value in result.items() if key != "sub"}


def classify(path, allowed, *, primary_suffixes=None):
    """Return (data type, role). Only primary data establish type availability.

    Sidecars, subject directories and archive names are evidence of membership,
    not evidence of a particular measurement or a complete recording.
    """
    p = PurePosixPath(path)
    name = p.name.lower()
    parts = [part.lower() for part in p.parts]
    candidates = []
    image = name.endswith((".nii", ".nii.gz"))
    derivative = "derivatives" in parts or any(x.startswith("desc-") for x in name.split("_"))
    if image and not derivative:
        for suffix, dtype in (
            ("t1w", "t1w"),
            ("t2w", "t2w"),
            ("bold", "bold"),
            ("dwi", "dwi"),
            ("epi", "fmap"),
            ("phasediff", "fmap"),
            ("magnitude1", "fmap"),
        ):
            if re.search(r"(?:^|_)" + suffix + r"\.nii(?:\.gz)?$", name):
                candidates.append(dtype)
        # Legacy native HBN scan folder names, not arbitrary anat/func folders.
        for segment in parts[:-1]:
            if re.fullmatch(r"anat[_-]t1w(?:[_-]\d+)?", segment):
                candidates.append("t1w")
            if re.fullmatch(r"anat[_-]t2w(?:[_-]\d+)?", segment):
                candidates.append("t2w")
            if re.fullmatch(r"func[_-]rest(?:[_-]\d+)?", segment):
                candidates.append("bold")
            if re.fullmatch(r"dwi(?:[_-]\d+)?", segment):
                candidates.append("dwi")
    if not derivative and name.endswith(
        ("_eeg.set", "_eeg.edf", "_eeg.bdf", "_eeg.vhdr", "_eeg.fif")
    ):
        candidates.append("bids_eeg")
    if "eeg" in parts and name.endswith((".mat", ".mff", ".raw")) and not derivative:
        candidates.append("native_eeg")
    if "eeg" in parts and name.endswith("_events.tsv"):
        candidates.append("eeg_events")
    if (name.endswith(".stats") and "stats" in parts) or name.endswith(
        ("_brainmeasures.tsv", "_regionsurfacestats.tsv")
    ):
        candidates.append("freesurfer_stats")
    if name.endswith(
        (".white", ".pial", ".inflated", ".sphere", ".thickness", ".area", ".surf.gii")
    ):
        candidates.append("freesurfer_surfaces")
    if image and ("desc-preproc" in name or "qsiprep" in parts) and "_dwi." in name:
        candidates.append("dwi_preproc")
    if name.endswith((".trk", ".tck", ".trk.gz", ".tck.gz")):
        candidates.append("tractography")
    if "tract_profiles" in name and name.endswith((".csv", ".tsv", ".parquet")):
        candidates.append("tract_profiles")
    if "connectivity" in name or "connectome" in name or "conmat" in name:
        if name.endswith((".csv", ".tsv", ".npy", ".mat", ".txt", ".nii", ".nii.gz")):
            candidates.append("func_connectivity")
    if name.endswith(("_timeseries.tsv", "_timeseries.csv", "_timeseries.1d")) or (
        image and "desc-preproc" in name and "_bold." in name
    ):
        candidates.append("func_timeseries")
    if "confounds" in name and name.endswith((".tsv", ".csv")):
        candidates.append("confounds")
    if name.endswith(("_mask.nii.gz", "_dseg.nii.gz", "_xfm.h5", "_xfm.txt")):
        candidates.append("mri_transforms_masks")
    if (
        "eyetrack" in name or "gaze" in name or any("eyetrack" in p for p in parts[:-1])
    ) and name.endswith((".csv", ".tsv", ".mat")):
        candidates.append("native_eye")
    if (
        "eeg" in parts
        and any("preprocess" in p for p in parts)
        and name.endswith((".mat", ".set", ".fif"))
    ):
        candidates.append("eeg_legacy_processed")
    if image and any(
        re.search(r"(?:^|_)" + metric + r"(?:_|\.)", name) for metric in ("alff", "falff", "reho")
    ):
        candidates.append("func_maps")
    if image and re.search(r"(?:^|_)mti\.nii(?:\.gz)?$", name):
        candidates.append("mti")
    if image and re.search(r"(?:^|_)dki\.nii(?:\.gz)?$", name):
        candidates.append("dki")
    if name.endswith((".bdf", ".edf")):
        candidates.append("eeg_downsampled")
    allowed = set(allowed)
    matching = set(candidates) & allowed
    if len(matching) == 1:
        return matching.pop(), "data"
    if name.endswith((".json", ".bval", ".bvec", ".fdt", ".vmrk")) or name.endswith(
        ("_channels.tsv", "_electrodes.tsv")
    ):
        return None, "companion"
    if name.endswith((".zip", ".tar", ".tar.gz", ".tgz", ".tar.xz", ".tar.bz2")):
        return None, "archive"
    if not matching and primary_suffixes:
        # New catalog rules apply only where the existing rules found no candidates
        # for this resource. Companion and archive evidence keeps its original meaning.
        matches = [
            data_type
            for data_type, endings in primary_suffixes.items()
            if data_type in allowed and name.endswith(endings)
        ]
        if len(matches) == 1:
            return matches[0], "data"
    return None, "unclassified"
