"""Plan and execute repeatable studies without keeping temporary inputs."""

from contextlib import ExitStack
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass, replace
from pathlib import Path
from tempfile import TemporaryDirectory

from jsonschema import ValidationError

from ..core.catalog.load import read_json
from ..core.provenance import digest
from ..core.validation import validator
from ..research import Filter, Input
from ..research.download_plan import DownloadPlan
from ..research.preprocessing import apply_preprocessing
from ..research.storage import available_bytes, require_space, volume_directory
from .study_recipe import file_fingerprints, table_fingerprints


@dataclass(frozen=True)
class Transfer:
    """One planned acquisition and the inputs that will consume it."""

    request: DownloadPlan
    destination: Path
    temporary: bool
    inputs: tuple

    def keep_until_export(self, copy_files):
        """Raw files selected for output need their source until export finishes."""
        return self.temporary and copy_files and any(item.kind == "files" for item in self.inputs)


@dataclass(frozen=True)
class StudyPlan:
    """A validated workflow with exact source files and a separate output location."""

    specification: dict
    destination: Path
    transfers: tuple
    local: tuple | None
    criteria: dict
    output: dict


def _check_authorization(spec, authorized):
    """Require the caller to confirm permission before executing a saved plan."""
    if authorized is False and (spec.get("downloads") or "inputs" in spec):
        raise ValueError("Confirm authorization for the downloads and local data in this study plan")


def _read_plan(study, config, *, authorized=None, output_destination=None,
               base_dir=None, cancelled=lambda: False):
    """Resolve the plan's destinations, inputs and criteria before any data is fetched."""
    if isinstance(config, Mapping):
        source = "Study plan"
        folder = Path(base_dir).expanduser().resolve() if base_dir is not None else Path.cwd()
        spec = deepcopy(dict(config))
    else:
        if base_dir is not None:
            raise ValueError("A base directory applies to a plan supplied as a dictionary.")
        path = Path(config).expanduser().resolve()
        source, folder = path.name, path.parent
        spec = read_json(path)
    try:
        validator("study_plan").validate(spec)
    except ValidationError as exc:
        location = ".".join(str(crumb) for crumb in exc.absolute_path) or "plan"
        raise ValueError(f"{source}: {location}: {exc.message}") from exc
    _check_authorization(spec, authorized)

    def absolute(value):
        return (folder / Path(value).expanduser()).resolve()

    output = dict(spec["export"])
    if (split := output.get("model_split")) and "assignment_file" in split:
        output["model_split"] = {**split, "assignment_file": str(absolute(split["assignment_file"]))}
    destination = absolute(output.pop("destination"))
    if output_destination is not None:
        destination = Path(output_destination).expanduser().resolve()
        if output.get("container") == "zip" and destination.suffix.lower() != ".zip":
            destination = destination.with_name(destination.name + ".zip")
    from ..research.export import validate_output

    validate_output(output.get("table_format", "csv"), output.get("container", "folder"), destination)
    if destination.exists():
        raise FileExistsError(destination)
    local = (
        tuple(Input(**{**item, "path": str(absolute(item["path"]))}) for item in spec["inputs"])
        if "inputs" in spec
        else None
    )
    if local and len({item.name.casefold() for item in local}) != len(local):
        raise ValueError("Study input names must be unique.")
    criteria = dict(spec.get("selection", {}))
    if "cohort" in criteria:
        criteria["cohort"] = study.application.load_cohort(absolute(criteria["cohort"]))
    criteria["filters"] = [Filter(**fields) for fields in criteria.get("filters", ())]

    transfers = []
    destinations = {destination}
    for item in spec.get("downloads", ()):
        if cancelled():
            raise InterruptedError("Study plan review cancelled.")
        transfer_folder = absolute(item["destination"])
        if any(
            transfer_folder == other or transfer_folder in other.parents or other in transfer_folder.parents
            for other in destinations
        ):
            raise ValueError(f"Each download and export needs its own destination: {transfer_folder}")
        destinations.add(transfer_folder)
        cohort_path = absolute(item["cohort"]) if "cohort" in item else None
        temporary = item.get("temporary", False)
        inputs = tuple(
            source
            for source in local or ()
            if Path(source.path) == transfer_folder or transfer_folder in Path(source.path).parents
        )
        if temporary and (not inputs or transfer_folder.exists()):
            raise ValueError(
                "A temporary download needs an explicit study input and a new destination path."
            )
        selection = item.get("participant_ids")
        full = item.get("full_collection", False)
        request = study.plan_download(
            item["record_id"],
            cohort_path=cohort_path,
            participant_ids=selection,
            full_collection=full,
            repository_files_only=item.get("repository_files_only", False),
            cohort=criteria.get("cohort") if cohort_path is None and selection is None and not full else None,
            table_only=item.get("table_only", False),
            features_only=item.get("features_only", False),
            events_only=item.get("events_only", False),
            suffixes=item.get("suffixes", ()),
        )
        transfers.append(Transfer(request, transfer_folder, temporary, inputs))
    return StudyPlan(spec, destination, tuple(transfers), local, criteria, output)


def preview_study(study, config, destination, *, base_dir=None, probe_sizes=False, cancelled):
    """Return a reviewed plan and its disk estimate."""
    plan = _read_plan(study, config, output_destination=destination, base_dir=base_dir, cancelled=cancelled)
    if plan.local is None:
        names = plan.specification.get("registered_inputs")
        plan = replace(plan, local=study.application.workspace.selected_inputs(names))
    return plan, _space(study, plan, probe_sizes=probe_sizes, cancelled=cancelled)


def _space(study, plan, *, probe_sizes=False, read_local=True, cancelled=lambda: False):
    """Account for persistent downloads, scratch inputs and output on each volume."""
    volumes = {}

    def volume(path):
        parent = volume_directory(path)
        key = parent.stat().st_dev
        return volumes.setdefault(
            key,
            {
                "near": str(parent),
                "available_bytes": available_bytes(parent),
                "retained_download_bytes": 0,
                "held_temporary_bytes": 0,
                "reusable_scratch_bytes": 0,
                "unknown_download_files": 0,
                "estimated_output_bytes": 0,
            },
        )

    copy_files = plan.output.get("copy_files", True)
    transfers = []
    for transfer in plan.transfers:
        if cancelled():
            raise InterruptedError("Study plan review cancelled.")
        size = study.estimate_download(
            transfer.request, transfer.destination, probe_sizes=probe_sizes
        )
        disk = volume(transfer.destination)
        known = size["known_download_bytes"]
        disk["unknown_download_files"] += size["unknown_download_files"]
        if not transfer.temporary:
            disk["retained_download_bytes"] += known
        elif transfer.keep_until_export(copy_files):
            disk["held_temporary_bytes"] += known
        else:
            disk["reusable_scratch_bytes"] = max(disk["reusable_scratch_bytes"], known)
        transfers.append(
            {"resource": transfer.request.record_id, "temporary": transfer.temporary, **size}
        )

    output = volume(plan.destination)
    deferred = bool(plan.transfers) or not read_local
    participants = None
    table_details = {}
    if not deferred:
        data = _prepare(study, plan, plan.local, None, cancelled)
        data = _preprocess(plan, data, cancelled)
        selected = _verify_selection(study, plan, data, cancelled)
        participants = len(selected.participant_ids)
        estimate = study.estimate_export(selected, plan.destination, cancelled=cancelled, **plan.output)
        table_details = {key: estimate[key] for key in ("model_split", "join_coverage") if key in estimate}
        output["estimated_output_bytes"] = (
            estimate["output_bytes"] + estimate["estimated_overhead_bytes"]
        )
    elif copy_files:
        output["estimated_output_bytes"] = sum(
            probe["known_source_bytes"]
            for transfer, probe in zip(plan.transfers, transfers)
            if any(item.kind == "files" for item in transfer.inputs)
        )

    for disk in volumes.values():
        disk["estimated_peak_bytes"] = (
            disk["retained_download_bytes"]
            + disk["held_temporary_bytes"]
            + max(disk["reusable_scratch_bytes"], disk["estimated_output_bytes"])
        )
    return {
        "downloads": transfers,
        "volumes": list(volumes.values()),
        "output_destination": str(plan.destination),
        "output_estimate_pending": deferred,
        "participants": participants,
        **table_details,
    }


def _prepare(study, plan, inputs, progress, cancelled):
    """Load registered or explicitly listed inputs for this study."""
    if inputs is None:
        return study.prepare(
            names=plan.specification.get("registered_inputs"),
            progress=progress,
            cancelled=cancelled,
        )
    return study.prepare(inputs=inputs, progress=progress, cancelled=cancelled)


def _preprocess(plan, data, cancelled):
    """Apply the same transformations in the study preview and the export."""
    return apply_preprocessing(data, plan.specification.get("preprocessing", ()), cancelled=cancelled)


def _verify_selection(study, plan, data, cancelled):
    """Check that the inputs and membership still match a saved recipe."""
    expected = plan.specification.get("table_fingerprints", {})
    if expected:
        actual = table_fingerprints(data)
        changed = [name for name, checksum in expected.items() if actual.get(name) != checksum]
        if changed:
            raise ValueError(f"Tables changed since the study plan was saved: {', '.join(changed)}")
    selection = study.select(data, **plan.criteria)
    expected_files = plan.specification.get("file_fingerprints", {})
    if expected_files:
        actual = file_fingerprints(data, selection.participant_ids, cancelled=cancelled)
        changed = [name for name, checksum in expected_files.items() if actual.get(name) != checksum]
        if changed:
            raise ValueError(f"Recording inventory changed since the study plan was saved: {', '.join(changed)}")
    origin = plan.specification.get("cohort_origin")
    if origin:
        selection = replace(selection, criteria={**selection.criteria, **origin})
    return selection


def _temporary_inputs(study, transfer, staging, progress, cancelled, *, copy_files, transfer_updates):
    """Consume one acquisition before the next, reusing scratch space when possible."""
    transfer.destination.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(
        staging.enter_context(
            TemporaryDirectory(prefix=".hbn-input-", dir=transfer.destination.parent)
        )
    )
    folder = stage / transfer.destination.name
    if notify := transfer_updates.get("transfer_progress"):
        transfer_updates = {"transfer_progress": lambda update: notify(replace(update, temporary=True))}
    study.transfer(
        transfer.request, folder, authorized=True, progress=progress, cancelled=cancelled, **transfer_updates
    )
    inputs = [
        replace(item, path=str(folder / Path(item.path).relative_to(transfer.destination)))
        for item in transfer.inputs
    ]
    batch = study.prepare(inputs=inputs, progress=progress, cancelled=cancelled)
    batch.remember_staged_files(copy_files=copy_files, cancelled=cancelled)
    return batch


def run_study_file(study, config, *, authorized, progress, cancelled, destination=None, base_dir=None,
                   transfer_progress=None):
    """Preflight, consume the chosen inputs, and publish the resulting dataset."""
    plan = _read_plan(
        study, config, authorized=authorized is True, output_destination=destination,
        base_dir=base_dir, cancelled=cancelled,
    )
    return run_study_plan(
        study, plan, authorized=authorized, progress=progress, cancelled=cancelled,
        transfer_progress=transfer_progress,
    )


def run_study_plan(study, plan, *, authorized, progress, cancelled, transfer_progress=None):
    """Execute the same plan the researcher reviewed, even if its JSON file changes."""
    _check_authorization(plan.specification, authorized is True)
    if plan.destination.exists():
        raise FileExistsError(plan.destination)
    estimate = _space(study, plan, read_local=False, cancelled=cancelled)
    for disk in estimate["volumes"]:
        require_space(disk["near"], disk["estimated_peak_bytes"])

    downloads, staged = [], []
    original = plan.local
    copy_files = plan.output.get("copy_files", True)
    transfer_updates = {"transfer_progress": transfer_progress} if transfer_progress is not None else {}
    with ExitStack() as retained:
        for transfer in plan.transfers:
            if transfer.temporary:
                with ExitStack() as scratch:
                    lifetime = retained if transfer.keep_until_export(copy_files) else scratch
                    staged.append(_temporary_inputs(
                        study, transfer, lifetime, progress, cancelled,
                        copy_files=copy_files, transfer_updates=transfer_updates,
                    ))
            else:
                downloads.append(
                    str(
                        study.transfer(
                            transfer.request,
                            transfer.destination,
                            authorized=authorized,
                            progress=progress,
                            cancelled=cancelled,
                            remember=True,
                            **transfer_updates,
                        )
                    )
                )
        consumed = {item.name for batch in staged for item in batch.inputs}
        remaining = (
            tuple(item for item in original if item.name not in consumed)
            if original is not None
            else None
        )
        data = _prepare(study, plan, remaining, progress, cancelled)
        for batch in staged:
            data.tables.update(batch.tables)
            data.files.update(batch.files)
            data.staged_files.update(batch.staged_files)
            for measurement, ids in batch.types.items():
                data.types.setdefault(measurement, set()).update(ids)
        if original is not None:
            data.inputs = original

        data = _preprocess(plan, data, cancelled)
        selection = _verify_selection(study, plan, data, cancelled)
        selection = replace(
            selection,
            criteria={
                **selection.criteria,
                "study_plan_digest": digest(plan.specification),
                "temporary_sources": [
                    item.request.summary() for item in plan.transfers if item.temporary
                ],
            },
        )
        result = study.save(
            selection,
            plan.destination,
            **plan.output,
            progress=progress,
            cancelled=cancelled,
        )
        return {**selection.summary(), "downloads": downloads, "export": str(result)}
