"""Use cases and application state shared by GUI and CLI."""

from __future__ import annotations

from dataclasses import replace
import json
import logging
from pathlib import Path
from typing import TYPE_CHECKING

from .catalog import Catalog, CatalogError
from .repository import CatalogRepository
from .discovery import Discovery
from .settings import Settings, SettingsStore, default_catalog_dir
from .source_policy import public_manifest_records

if TYPE_CHECKING:
    from ..controllers.study import StudyController
    from ..participants import ParticipantIndex
    from ..research import Workspace
    from ..research.download_plan import DownloadPlan


class Application:
    """Open a local catalog, participant index, and research workspace."""

    def __init__(
        self,
        store: SettingsStore | None = None,
        *,
        catalog_dir: str | Path | None = None,
        runtime_dir: str | Path | None = None,
        data_dir: str | Path | None = None,
        developer_mode: bool = False,
    ):
        """Open a workspace offline, with optional per-process path overrides."""
        if store is not None and runtime_dir is not None:
            raise ValueError("Specify either a settings store or a runtime directory.")
        self.store = store if store is not None else SettingsStore(runtime_dir=runtime_dir)
        settings = self.store.load()
        if catalog_dir is not None:
            settings = replace(settings, catalog_dir=Path(catalog_dir))
        if data_dir is not None:
            settings = replace(settings, data_dir=Path(data_dir))
        self.developer_mode = developer_mode
        self._settings = settings
        try:
            self._catalog = Catalog(settings.catalog_dir)
        except CatalogError as exc:
            if catalog_dir is None and settings.catalog_dir != default_catalog_dir().resolve():
                raise CatalogError(
                    f"{exc}\nCheck the saved catalog path in {self.store.path}, "
                    "or use --catalog-dir to select a valid catalog for this run."
                ) from exc
            raise
        self.repository = self._repository(self._catalog)
        self._participants = None
        self._guide = None
        from ..providers.nitrc import NitrcSession

        self.nitrc = NitrcSession()

    @property
    def runtime_dir(self) -> Path:
        """Return the directory used for settings, snapshots, and workspace state."""
        return self.store.path.parent

    def _repository(self, catalog):
        """Open the snapshot database for a validated catalog."""
        return CatalogRepository(self.runtime_dir / "catalog.sqlite3", catalog)

    @property
    def participants(self) -> ParticipantIndex:
        """Open the index for this catalog, installing a bundled release if available."""
        if self._participants is None:
            from ..participants import ParticipantIndex, distribution

            directory = self.runtime_dir / "participants" / self.catalog.fingerprint
            index = ParticipantIndex(self.repository, directory)
            try:
                distribution.install_bundled(index)
            except (OSError, ValueError, KeyError) as exc:
                logging.getLogger(__name__).warning(
                    "Bundled participant index not installed: %s", exc
                )
            self._participants = index
        return self._participants

    @property
    def workspace(self) -> Workspace:
        """Access the registered research inputs for this runtime."""
        from ..research import Workspace

        return Workspace(self)

    @property
    def archive(self):
        """Open the participant archive under the configured study data folder."""
        from ..participant_archive import ParticipantArchive

        return ParticipantArchive(self)

    def load_cohort(self, path):
        """Reopen an archive cohort or one saved by an earlier release of the app."""
        document = json.loads(Path(path).read_text(encoding="utf-8"))
        if document.get("criteria", {}).get("archive_selection"):
            return self.archive.load_cohort(document)
        return self.participants.load_cohort(path)

    def check_updates(
        self, *, inventory=False, targets=None, progress=None, client=None, cancelled=None
    ):
        """Preview public source changes relative to the active catalog snapshot."""
        return Discovery(self.catalog, client).check(
            self.repository.active,
            inventory=inventory,
            targets=targets,
            progress=progress,
            cancelled=cancelled,
        )

    def synchronize(self, report):
        """Apply a discovery preview and return the active snapshot ID."""
        return self.repository.apply(report)

    def build_participant_index(
        self,
        *,
        snapshot=None,
        targets=None,
        discover=False,
        participant_tables=False,
        metadata_tables=(),
        progress=None,
        cancelled=None,
    ) -> tuple[str, dict[str, str]]:
        """Build a public index from cached manifests or refresh selected sources first.

        A failed source check can leave earlier cached evidence available. The
        returned errors describe any such failures so callers can show them
        along with the new index's coverage.
        """
        errors = {}
        if discover:
            if snapshot:
                raise ValueError("Cannot discover new data while pinning an old catalog snapshot")
            targets = targets or [record["id"] for record in public_manifest_records(self.catalog)]
            report = self.check_updates(
                targets=targets,
                inventory=True,
                progress=progress,
                cancelled=cancelled,
            )
            self.synchronize(report)
            errors = report.errors
        try:
            index_id = self.participants.build(
                snapshot=snapshot,
                targets=targets,
                participant_tables=participant_tables,
                metadata_tables=metadata_tables,
                progress=progress,
                cancelled=cancelled,
            )
        except ValueError as exc:
            if errors:
                raise ValueError(f"{exc}\n{json.dumps(errors, indent=2)}") from exc
            raise
        return index_id, errors

    def plan_download(self, record_id: str, **scope) -> DownloadPlan:
        """Plan a direct file, a cohort's files, or a full published collection."""
        return self.study.plan_download(record_id, **scope)

    @property
    def study(self) -> StudyController:
        """Access the workflow controller used by all application interfaces."""
        from ..controllers.study import StudyController

        return StudyController(self)

    @property
    def field_inventory(self):
        """Read published and observed field lists for the desktop catalog."""
        from .catalog.fields import FieldInventory

        return FieldInventory(
            self.catalog, self.runtime_dir / "catalog-fields",
            self.archive.field_tables, audit=self.file_audit,
        )

    @property
    def fields(self):
        """Find published fields and inspect loaded values for participant filters."""
        from ..controllers.fields import ParticipantFields

        return ParticipantFields(self)

    @property
    def datasets(self):
        """List or remove managed downloads and exports for this runtime."""
        from ..research.local_datasets import LocalDatasets

        return LocalDatasets(self.runtime_dir, workspace=self.workspace)

    @property
    def maintenance(self):
        """Access source and archive maintenance when developer mode is enabled."""
        from ..controllers.maintenance import Maintenance

        return Maintenance(self)

    @property
    def guide(self):
        """Open the offline study guide for the active catalog."""
        from .guide import ResearchGuide

        if self._guide is None or self._guide.catalog is not self.catalog:
            self._guide = ResearchGuide(self.catalog)
        return self._guide

    @property
    def file_audit(self):
        """Inspect files and read their on-volume evidence."""
        from ..participant_archive.audit import FileAudit

        return FileAudit(self)

    def resolve(self, record_id):
        """Explain a resource's access terms, distribution options, and observations."""
        from dataclasses import asdict

        result = self.catalog.resolve(record_id)
        from .distributions import preferred_sources

        result["preferred_distributions"] = list(preferred_sources(self.catalog, record_id))
        result["alternative_policy"] = "File checksum must establish equivalence before fallback."
        result["dates"] = [asdict(event) for event in self.guide.timeline(record_id)]
        result["observations"] = [
            row for row in self.repository.observations() if row["record_id"] == record_id
        ]
        from ..research.download_plan import is_public_file
        from ..providers.nemar import published_member, published_member_url

        record = self.catalog.get(record_id)
        if member := published_member(record):
            result["published_manifest_member"] = member
            if member["path"]:
                result["source_url"] = published_member_url(record, member)
        if is_public_file(record):
            if evidence := self.file_audit.direct_observation(record):
                result["file_inspection"] = evidence
        return result

    def browse_resources(self, query="", **filters):
        """Search the catalog using the researcher's provider visibility preferences."""
        from ..research.access import LORIS, NITRC

        if self.settings.show_unavailable_loris and self.settings.show_unavailable_nitrc:
            return self.catalog.search(query, **filters)
        local = [item for item in self.workspace.inputs() if Path(item.path).exists()]
        registered = {item.record_id for item in local}
        registered_tables = {item.record_id for item in local if item.kind == "table"}
        nitrc_confirmed = self.nitrc.status.state == "project_confirmed"
        verified_releases = self.nitrc.inventories if self.nitrc.signed_in else {}
        return [
            record for record in self.catalog.search(query, **filters)
            if (
                record["access"] != LORIS
                or self.settings.show_unavailable_loris
                or record["id"] in registered_tables
            ) and (
                record["access"] != NITRC
                or self.settings.show_unavailable_nitrc
                or nitrc_confirmed
                or record["id"] in verified_releases
                or record["id"] in registered
            )
        ]

    @property
    def settings(self) -> Settings:
        """Return the validated settings used by the current application."""
        return self._settings

    @property
    def catalog(self) -> Catalog:
        """Return the current curated catalog."""
        return self._catalog

    def apply_settings(self, settings: Settings) -> None:
        """Validate a settings change and switch the application to it."""
        catalog_changed = settings.catalog_dir != self.settings.catalog_dir
        storage_changed = settings.data_dir != self.settings.data_dir
        if catalog_changed:
            # Validate before committing so a bad catalog leaves the active one available.
            candidate = Catalog(settings.catalog_dir)
            repository = self._repository(candidate)
        self.store.save(settings)
        self._settings = settings
        if catalog_changed:
            self._catalog, self.repository = candidate, repository
        if catalog_changed or storage_changed:
            self._participants = None

    def reload_catalog(self) -> None:
        """Reopen the configured catalog after validating its current contents."""
        candidate = Catalog(self.settings.catalog_dir)
        repository = self._repository(candidate)
        self._catalog, self.repository = candidate, repository
        self._participants = None
