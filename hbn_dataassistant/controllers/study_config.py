"""Read and execute the shared JSON format for repeatable studies."""

from dataclasses import replace
from pathlib import Path

from jsonschema import ValidationError

from ..core.catalog.load import read_json
from ..core.provenance import digest
from ..core.validation import validator
from ..research import Filter, Input
from ..research.preprocessing import numeric_columns


def run_study_file(study, path: Path, *, authorized, progress, cancelled) -> dict:
    """Validate a study plan before preparing inputs or performing any transfers."""
    path = path.expanduser().resolve()
    spec = read_json(path)
    try:
        validator("study_plan").validate(spec)
    except ValidationError as exc:
        location = ".".join(str(crumb) for crumb in exc.absolute_path) or "plan"
        raise ValueError(f"{path.name}: {location}: {exc.message}") from exc
    plan_digest = digest(spec)

    if (spec.get("downloads") or "inputs" in spec) and authorized is not True:
        raise ValueError(
            "Confirm authorization for the downloads and local data in this study plan"
        )

    def relative_to_plan(value):
        """Resolve relative paths next to the study plan, independent of the working directory."""
        return (path.parent / Path(value).expanduser()).resolve()

    output = dict(spec["export"])
    destination = relative_to_plan(output.pop("destination"))
    if destination.exists():
        raise FileExistsError(destination)

    local = [
        Input(**{**item, "path": str(relative_to_plan(item["path"]))})
        for item in spec.get("inputs", ())
    ]
    criteria = dict(spec.get("selection", {}))
    if "cohort" in criteria:
        criteria["cohort"] = study.application.participants.load_cohort(
            relative_to_plan(criteria["cohort"])
        )
    criteria["filters"] = [Filter(**fields) for fields in criteria.get("filters", ())]

    transfers = []
    destinations = {destination}
    for item in spec.get("downloads", ()):
        folder = relative_to_plan(item["destination"])
        if folder in destinations or destination in folder.parents:
            raise ValueError(f"Each download and export needs its own destination: {folder}")
        destinations.add(folder)
        cohort_path = relative_to_plan(item["cohort"]) if "cohort" in item else None
        request = study.plan_download(
            item["record_id"],
            cohort_path=cohort_path,
            participant_ids=item.get("participant_ids"),
            table_only=item.get("table_only", False),
            features_only=item.get("features_only", False),
            suffixes=item.get("suffixes", ()),
        )
        transfers.append((request, folder))

    downloaded = [
        str(
            study.transfer(
                request, folder, authorized=authorized, progress=progress, cancelled=cancelled
            )
        )
        for request, folder in transfers
    ]
    data = study.prepare(
        names=spec.get("registered_inputs"),
        inputs=local if "inputs" in spec else None,
        progress=progress,
        cancelled=cancelled,
    )
    for step in spec.get("preprocessing", ()):
        data = numeric_columns(data, step["input"], step["columns"], cancelled=cancelled)
    selection = study.select(data, **criteria)
    selection = replace(
        selection, criteria={**selection.criteria, "study_plan_digest": plan_digest}
    )
    export_path = study.save(
        selection, destination, **output, progress=progress, cancelled=cancelled
    )
    return {**selection.summary(), "downloads": downloaded, "export": str(export_path)}
