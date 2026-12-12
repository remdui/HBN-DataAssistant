"""Developer operations shared by Python, the command line, and the desktop."""

from pathlib import Path

from ..core.discovery import supported_targets
from ..participant_archive import release


class Maintenance:
    """Check sources and produce reviewed archive releases for a workspace."""

    def __init__(self, application):
        if not application.developer_mode:
            raise PermissionError("Enable developer mode to maintain the catalog or participant archive.")
        self.application = application

    def check_catalog(self, *, rebuild=False, inventory=False, targets=None,
                      progress=None, client=None, cancelled=None):
        """Preview changes to selected public sources without applying them."""
        if rebuild and not targets:
            targets = supported_targets(self.application.catalog)
        return self.application.check_updates(
            inventory=inventory or rebuild, targets=targets, progress=progress,
            client=client, cancelled=cancelled,
        )

    def apply_catalog(self, report):
        """Apply a checked catalog snapshot and return its ID."""
        return self.application.synchronize(report)

    def restore_catalog(self, snapshot):
        """Activate an earlier catalog snapshot for the same catalog baseline."""
        self.application.repository.restore(snapshot)
        return self.application.repository.active

    def update_archive(self, *, targets=(), public_tables=False, refresh=False,
                       signed_in=False, progress=None, cancelled=lambda: False):
        """Refresh published listings or cache the available public filter tables."""
        archive = self.application.archive
        if public_tables:
            if targets:
                raise ValueError("Choose individual resources or all supported public tables.")
            targets = tuple(record["id"] for record in archive.field_tables.records())
            if not targets:
                raise ValueError("This catalog has no supported public participant tables.")
        return archive.update(
            targets=targets, refresh=refresh, signed_in=signed_in, progress=progress,
            cancelled=cancelled,
        )

    def rebuild_archive(self, *, progress=None, cancelled=lambda: False):
        """Rebuild the searchable archive from observations already on disk."""
        return self.application.archive.rebuild(progress=progress, cancelled=cancelled)

    def audit_files(self, records=(), **options):
        """Inspect files within the caller's budget and discard the raw copies."""
        return self.application.file_audit.run(records, **options)

    def inspect_release(self, record_id, *, participants=None, **options):
        """Inspect listed participants or resume a budgeted check of a native release."""
        archive = self.application.archive
        if participants is None:
            return archive.inspect_pending(record_id, **options)
        return archive.inspect_releases(record_id, participants, **options)

    def archive_members(self, record_id, *, key=None):
        """Return the local member map without opening the provider or the archive."""
        from ..participant_archive.audit.store import file_key
        from ..research.download_plan import direct_file_plan, is_public_file

        catalog = self.application.catalog
        if key is None:
            if not is_public_file(catalog.get(record_id)):
                raise ValueError("Supply the file key printed by archive audit.")
            file, = direct_file_plan(catalog, record_id).files
            key = file_key(file)
        entries = self.application.file_audit.store.members(record_id, key)
        if entries is None:
            raise ValueError("No complete local file listing was recorded for this archive.")
        return [
            {"path": path, "size_bytes": size, "measurement": measurement}
            for path, size, measurement in entries
        ]

    def stage_release(self, destination, *, targets=(), progress=None, cancelled=lambda: False):
        """Prepare a public-only candidate and source-specific approval template."""
        return release.stage_public_release(
            self.application.archive, Path(destination), targets=targets, progress=progress,
            cancelled=cancelled,
        )

    def bundle_release(self, candidate, destination, *, approvals):
        """Package a candidate whose exact source observations have been approved."""
        return release.bundle_public_release(
            self.application.archive, Path(candidate), Path(destination), Path(approvals),
        )

    def rebase_release(self, previous_catalog, destination):
        """Check that reviewed evidence can carry over to an edited catalog."""
        return release.rebase_reviewed_release(
            self.application.archive, Path(previous_catalog), Path(destination),
        )
