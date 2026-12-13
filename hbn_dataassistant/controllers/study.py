"""Coordinate acquisition, preparation, cohort selection, and export."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from ..research.download_plan import (
    DownloadFile,
    DownloadPlan,
    Location,
    direct_file_plan,
    is_downloadable_table,
    is_public_file,
    is_public_repository_table,
    plan,
    plan_collection,
    plan_public_listing,
    repository_table_plan,
    shared_file_plan,
    table_plan,
)
from ..core.identity import normalize
from ..core.catalog.load import read_json
from ..core.provenance import digest
from ..core.source_policy import has_public_manifest
from ..providers.nemar import published_member
from ..providers.nitrc import ARCHIVE_BUCKET, Archive, archive_sizes
from ..research.access import NITRC, access_gaps
from ..research.analysis_tables import analysis_table
from ..research.bids_events import EVENT_DOWNLOAD_SUFFIXES, offers_event_tables
from ..research.downloads import Downloader
from ..research.export import export
from ..research.preprocessing import apply_preprocessing
from ..research.rbc import DOWNLOAD_SUFFIXES, offers_precomputed_tables
from ..research.tables import Table
from ..research.workspace import ResearchData

if TYPE_CHECKING:
    from ..core.application import Application
    from ..participants import Cohort


@dataclass(frozen=True)
class StudySelection:
    """Prepared measurements, the selected participants, and how they were chosen."""

    data: ResearchData
    participant_ids: tuple[str, ...]
    criteria: dict

    def summary(self, *, include_ids: bool = False) -> dict:
        """Return the count, with participant IDs only when requested."""
        result = {"participants": len(self.participant_ids)}
        if include_ids:
            result["ids"] = list(self.participant_ids)
        return result


def _nitrc_revision(record, archives):
    return "nitrc-" + digest([record["target_url"], [item.key for item in archives]])[:24]


class StudyController:
    """Expose the same study operations to the GUI, CLI, Python, and R."""

    def __init__(self, application: Application):
        """Use the current catalog and workspace for this application."""
        self.application = application

    def plan_download(
        self,
        record_id: str,
        *,
        cohort: Cohort | None = None,
        cohort_path: str | Path | None = None,
        table_only: bool = False,
        features_only: bool = False,
        events_only: bool = False,
        suffixes=(),
        participant_ids=None,
        full_collection=False,
        repository_files_only=False,
    ) -> DownloadPlan:
        """Plan a public file or collection using a pinned cohort when needed."""
        if cohort is not None and cohort_path is not None:
            raise ValueError("Provide either a cohort or a saved cohort file")
        if full_collection and any(value is not None for value in (cohort, cohort_path, participant_ids)):
            raise ValueError("Choose either the full collection or a participant selection.")
        catalog = self.application.catalog
        record = catalog.get(record_id)
        if repository_files_only and not (full_collection and record["route"] == "datalad_tree"):
            raise ValueError("The repository-only option applies to a whole DataLad collection.")
        member = published_member(record)
        if member is not None and not member["path"]:
            raise ValueError("This document is absent from the published dataset manifest.")
        if events_only:
            if table_only or features_only or suffixes or not offers_event_tables(record):
                raise ValueError("Choose event tables from a supported BIDS collection.")
            suffixes = EVENT_DOWNLOAD_SUFFIXES
        if participant_ids is not None:
            if cohort is not None or cohort_path is not None or record["access"] != NITRC:
                raise ValueError(
                    "Explicit participant IDs apply to a NITRC release without a saved cohort."
                )
            if table_only or features_only or suffixes:
                raise ValueError("Select complete NITRC archives.")
            requested = {normalize(value) for value in participant_ids}
            if not requested or None in requested:
                raise ValueError("Choose at least one valid HBN participant ID.")
            return self._plan_nitrc(record, requested, {})
        if is_public_repository_table(record):
            if features_only or suffixes:
                raise ValueError("Choose the repository table as published.")
            if cohort_path is not None:
                self.application.load_cohort(cohort_path)
            return repository_table_plan(catalog, record_id)
        if features_only:
            if (
                table_only
                or suffixes
                or is_public_file(record)
                or not offers_precomputed_tables(record)
            ):
                raise ValueError(
                    "The precomputed FreeSurfer option applies to a supported collection only"
                )
            suffixes = DOWNLOAD_SUFFIXES
        if table_only:
            table = table_plan(catalog, record_id)
            if cohort is None and not cohort_path:
                return table
        if cohort is not None or cohort_path:
            if cohort is None:
                cohort = self.application.load_cohort(cohort_path)
            elif cohort.index.repository.catalog.fingerprint != catalog.fingerprint:
                raise ValueError("The cohort uses a different catalog")
            if record["access"] == NITRC:
                if features_only or suffixes:
                    raise ValueError("Select complete NITRC archives.")
                if cohort.criteria.get("archive_selection") is True:
                    cached = self._cached_release(record, cohort)
                    if cached is not None:
                        return cached
                return self._plan_nitrc(record, set(cohort.participant_ids), cohort.snapshots)
            if is_public_file(record):
                return shared_file_plan(catalog, record_id, cohort)
            if self._needs_public_listing(record, cohort.index, cohort.snapshots):
                return plan_public_listing(
                    catalog, record, cohort.snapshots, participants=cohort.participant_ids, suffixes=suffixes,
                    expected_version=cohort.criteria.get("live_resource_versions", {}).get(record_id),
                )
            return plan(cohort.index, cohort, record_id, suffixes=suffixes)
        if is_public_file(record):
            return direct_file_plan(catalog, record_id)
        if full_collection:
            if record["access"] == NITRC:
                if suffixes:
                    raise ValueError("Choose complete NITRC archives.")
                return self._plan_nitrc(record, None, {})
            archive = self.application.archive
            if archive.needs_initialization():
                archive.initialize()
            snapshots = archive.index.snapshots()
            if self._needs_public_listing(record, archive.index, snapshots):
                return plan_public_listing(
                    catalog, record, snapshots, suffixes=suffixes,
                    repository_files_only=repository_files_only,
                )
            return plan_collection(archive.index, snapshots, record_id, suffixes=suffixes)
        raise ValueError(
            "Choose a participant cohort or request the full published collection."
        )

    @staticmethod
    def _needs_public_listing(record, index, snapshots):
        return has_public_manifest(record) and not index.has_published_manifest(record["id"], snapshots)

    def release_participants(self, record_id: str) -> tuple[str, ...]:
        """List participants in a NITRC release without fetching archive content."""
        record = self.application.catalog.get(record_id)
        archives = self.application.nitrc.discover_release(record)
        return tuple(sorted({archive.participant for archive in archives}))

    def _plan_nitrc(self, record, requested, snapshots):
        """Select exact archive keys confirmed by the current release listing."""
        archives = self.application.nitrc.discover_release(record)
        if requested is None:
            requested = {archive.participant for archive in archives}
        selected = tuple(archive for archive in archives if archive.participant in requested)
        if not selected:
            raise ValueError("No matching archives in the verified NITRC release.")
        version = _nitrc_revision(record, archives)
        return self._native_plan(
            record["id"], version, selected, archive_sizes(selected), requested, snapshots
        )

    def _cached_release(self, record, cohort):
        """Plan from observed archive keys, leaving account verification to transfer time."""
        rid = record["id"]
        rows = [
            row
            for row in cohort.files(record_ids=(rid,))
            if row["evidence_type"] == "release_archive"
        ]
        if not rows:
            return None
        versions = {row["version"] for row in rows}
        if len(versions) != 1:
            raise ValueError("The cohort has more than one revision of this release.")
        sizes_by_key = {
            row["locator"]["key"]: row["size_bytes"]
            for row in cohort.files(record_ids=("archive_s3",))
            if row["locator"].get("bucket") == ARCHIVE_BUCKET
        }
        sizes = {}
        for row in rows:
            item = Archive(row["participant_id"], row["locator"]["key"])
            sizes[item] = sizes_by_key.get(item.key, row["size_bytes"])
        selected = sorted(sizes, key=lambda archive: archive.key)
        return self._native_plan(
            rid, versions.pop(), selected, sizes, cohort.participant_ids, cohort.snapshots
        )

    @staticmethod
    def _native_plan(rid, version, selected, sizes, requested, snapshots):
        """Translate observed archive locations to an exact transfer plan."""
        files = tuple(
            DownloadFile(
                f"{item.participant}/{PurePosixPath(item.key).name}",
                sizes[item],
                None,
                (
                    Location(
                        rid,
                        version,
                        item.locator,
                        access=NITRC,
                    ),
                ),
            )
            for item in selected
        )
        if len({file.path for file in files}) != len(files):
            raise ValueError("NITRC archive names conflict within this selection.")
        return DownloadPlan(
            rid,
            version,
            files,
            dict(snapshots),
            tuple(sorted({item.participant for item in selected})),
            len(requested),
        )

    def transfer(
        self,
        request: DownloadPlan,
        destination,
        *,
        authorized=False,
        progress=None,
        transfer_progress=None,
        cancelled=lambda: False,
        downloader=None,
        remember=False,
    ) -> Path:
        """Execute the reviewed plan after the caller confirms its source terms."""
        if authorized is not True:
            raise ValueError("Confirm that the source terms permit this download")
        record = self.application.catalog.get(request.record_id)
        if record["access"] == NITRC:
            archives = self.application.nitrc.discover_release(record)
            available = {item.key for item in archives}
            current_version = _nitrc_revision(record, archives)
            if request.version != current_version:
                raise ValueError("The NITRC release listing changed. Review a new download plan.")
            for file in request.files:
                for location in file.locations:
                    locator = location.locator
                    if (
                        location.record_id != request.record_id
                        or locator.get("kind") != "s3"
                        or locator.get("bucket") != ARCHIVE_BUCKET
                        or locator.get("key") not in available
                        or locator.get("version_id") is not None
                    ):
                        raise ValueError("Download location is outside the verified NITRC release.")
        transport = downloader if downloader is not None else Downloader()
        updates = {"transfer_progress": transfer_progress} if transfer_progress is not None else {}
        store = self.application.file_audit.store
        if downloader is None:
            updates["sized_plan"] = store.estimate(request)
        path = transport.execute(request, destination, progress=progress, cancelled=cancelled, **updates)
        if remember:
            self.application.datasets.record(path, record["name"], downloaded=True)
            receipt = read_json(path / ".hbn-download.json")
            store.record_download(request, receipt["files"])
        return path

    def estimate_download(self, request, destination, *, probe_sizes=False):
        """Report new transfer bytes and volume capacity without transferring file contents."""
        sized = self.download_sizes(request, probe_sizes=probe_sizes)
        return Downloader().estimate(request, destination, sized_plan=sized)

    def download_sizes(self, request, *, probe_sizes=False):
        """Return a copy with known source sizes for reporting, independent of destination."""
        from ..research.sizes import fill_sizes

        sized = self.application.file_audit.store.estimate(request)
        if probe_sizes:
            # A direct URL can be updated in place. Prefer its current HTTP length.
            if len(request.files) == 1 and is_public_file(self.application.catalog.get(request.record_id)):
                checked = fill_sizes(request)
                if checked.files[0].size is not None:
                    sized = checked
            else:
                sized = fill_sizes(sized)
        return sized

    def download(
        self,
        record_id: str,
        destination,
        *,
        authorized=False,
        progress=None,
        transfer_progress=None,
        cancelled=lambda: False,
        remember=True,
        **selection,
    ) -> Path:
        """Plan and transfer a resource in one call. See plan_download for options."""
        request = self.plan_download(record_id, **selection)
        return self.transfer(
            request,
            destination,
            authorized=authorized,
            progress=progress,
            transfer_progress=transfer_progress,
            cancelled=cancelled,
            remember=remember,
        )

    def register_download(self, request, destination, *, kind=None):
        """Use a completed download as a workspace input when its shape is recognized."""
        from ..research.input_sources import attach_download, import_kinds, is_event_download

        record = self.application.catalog.get(request.record_id)
        if kind is None:
            if is_downloadable_table(record):
                kind = "table"
            elif offers_precomputed_tables(record) and all(
                item.path.endswith(DOWNLOAD_SUFFIXES) for item in request.files
            ):
                kind = "rbc"
            elif "bids_events" in import_kinds(record) and is_event_download(request):
                kind = "bids_events"
            elif "files" in import_kinds(record):
                kind = "files"
        if kind and kind not in import_kinds(record):
            raise ValueError(f"{kind} is not a supported input format for {record['name']}.")
        return attach_download(self.application.workspace, request, destination, kind)

    def prepare(
        self, *, names=None, inputs=None, preprocessing=(), progress=None, cancelled=lambda: False
    ) -> ResearchData:
        """Load workspace inputs or pass Input objects for a study without registration."""
        workspace = self.application.workspace
        if inputs is not None and names is not None:
            raise ValueError("Choose registered input names or supply Input objects")
        if inputs is None:
            data = workspace.prepare(names, progress=progress, cancelled=cancelled)
        else:
            data = workspace.prepare_inputs(inputs, progress=progress, cancelled=cancelled)
        return apply_preprocessing(data, preprocessing, cancelled=cancelled)

    def select(
        self,
        data: ResearchData,
        *,
        require=(),
        require_types=(),
        filters=(),
        cohort: Cohort | None = None,
        pinned_participants=None,
    ) -> StudySelection:
        """Apply local study criteria, optionally limited to a pinned index cohort."""
        require, require_types, filters = tuple(require), tuple(require_types), tuple(filters)
        available = cohort.participant_ids if cohort is not None else None
        pinned = None
        if pinned_participants is not None:
            pinned = {normalize(pid) for pid in pinned_participants}
            if not pinned or None in pinned:
                raise ValueError("The study plan contains an invalid participant selection.")
            available = pinned if available is None else pinned.intersection(available)
        ids = data.select(
            require=require,
            require_types=require_types,
            filters=filters,
            participants=available,
        )
        if pinned is not None and pinned != set(ids):
            raise ValueError("The loaded data and filters no longer reproduce the saved cohort.")
        return StudySelection(
            data,
            ids,
            {
                "require": list(require),
                "require_types": list(require_types),
                "filters": [asdict(rule) for rule in filters],
                "cohort_snapshots": dict(cohort.snapshots) if cohort is not None else {},
                "cohort_criteria": dict(cohort.criteria) if cohort is not None else {},
            },
        )

    def export_access_gaps(self, selection: StudySelection) -> list[dict]:
        """Review the sources loaded into this dataset before exporting it."""
        records = {item.record_id for item in selection.data.inputs}
        return access_gaps(
            self.application,
            participants=selection.participant_ids,
            record_ids=records,
            prepared=selection.data,
        )

    def check_access(self, *, records=(), cohort=None):
        """Report access requirements and known coverage for specified resources."""
        return access_gaps(
            self.application, record_ids=records, cohort=cohort,
            participants=cohort.participant_ids if cohort is not None else None,
        )

    def analysis_table(
        self, selection: StudySelection, *, name=None, columns=None, matching_rows=False,
        merge=False, join_keys=None, anchor_join=None, limit=None, cancelled=lambda: False,
    ) -> Table:
        """Read a selected table into memory using the same options as a dataset export."""
        return analysis_table(
            selection, name=name, columns=columns, matching_rows=matching_rows, merge=merge,
            join_keys=join_keys, anchor_join=anchor_join, limit=limit, cancelled=cancelled,
        )

    def inspect_participant(self, participant_id, *, cohort=None, cancelled=lambda: False):
        """Review one person's archived evidence and accessible local data."""
        from ..research.participant_case import inspect_participant

        return inspect_participant(self.application, participant_id, cohort=cohort, cancelled=cancelled)

    def export_participant(self, case, destination, *, cancelled=lambda: False, remember=True):
        """Save the case's selected rows and local file references to a new ZIP."""
        from ..research.participant_case.export import export_case

        path = export_case(case, destination, cancelled=cancelled)
        if remember:
            self.application.datasets.record(path, path.name, participants=(case.participant_id,))
        return path

    def save(
        self,
        selection: StudySelection,
        destination,
        *,
        merge=False,
        copy_files=True,
        columns=None,
        access_report=None,
        matching_rows=False,
        file_layout="participant",
        join_keys=None,
        table_format="csv",
        container="folder",
        model_split=None,
        anchor_join=None,
        progress=None,
        cancelled=lambda: False,
        remember=True,
    ) -> Path:
        """Write a selected study to a new directory with shared export provenance."""
        if access_report is None:
            access_report = self.export_access_gaps(selection)
        path = export(
            selection.data,
            selection.participant_ids,
            destination,
            merge=merge,
            copy_files=copy_files,
            columns=columns,
            criteria=selection.criteria,
            access_report=access_report,
            matching_rows=matching_rows,
            file_layout=file_layout,
            join_keys=join_keys,
            table_format=table_format,
            container=container,
            model_split=model_split,
            anchor_join=anchor_join,
            field_resolver=self.application.field_inventory.for_resource,
            reference_resolver=self.application.guide.export_links,
            progress=progress,
            cancelled=cancelled,
        )
        if remember:
            self.application.datasets.record(path, path.name, participants=selection.participant_ids)
        return path

    def estimate_export(self, selection, destination, **options):
        """Report space for the prepared dataset before writing its output."""
        from ..research.export import estimate_export

        if options.get("access_report") is None:
            options["access_report"] = self.export_access_gaps(selection)
        return estimate_export(
            selection.data, selection.participant_ids, destination,
            criteria=selection.criteria, field_resolver=self.application.field_inventory.for_resource,
            reference_resolver=self.application.guide.export_links,
            **options,
        )

    def run_file(self, config, *, authorized=False, destination=None,
                 progress=None, transfer_progress=None, cancelled=lambda: False) -> dict:
        """Run a declarative study from a JSON file and return counts and output paths."""
        from .study_config import run_study_file

        return run_study_file(
            self, Path(config), authorized=authorized, destination=destination,
            progress=progress, transfer_progress=transfer_progress, cancelled=cancelled,
        )

    def estimate_file(self, config, *, destination=None, probe_sizes=False) -> dict:
        """Preview the transfer, staged input and output space of a saved study."""
        _, report = self.preview_plan(Path(config), destination, probe_sizes=probe_sizes)
        return report

    def preview_plan(self, config, destination=None, *, base_dir=None,
                     probe_sizes=False, cancelled=lambda: False):
        """Review a plan from a path or dictionary before any data files are transferred."""
        from .study_config import preview_study

        return preview_study(self, config, destination, base_dir=base_dir,
                             probe_sizes=probe_sizes, cancelled=cancelled)

    def run_plan(self, plan, *, authorized=False, progress=None, transfer_progress=None, cancelled=lambda: False):
        """Run the exact configuration returned by preview_plan."""
        from .study_config import run_study_plan

        return run_study_plan(
            self, plan, authorized=authorized, progress=progress, transfer_progress=transfer_progress,
            cancelled=cancelled,
        )

    def save_plan(self, selection, path, **output):
        """Save local study choices in the same format used by the command line."""
        from .study_recipe import write_recipe

        return write_recipe(selection, path, output)
