"""Exercise both participant workflows without a live provider or real IDs."""

import csv
from io import BytesIO
from pathlib import Path
import tempfile
import tarfile
import unittest
from unittest.mock import Mock, patch

from hbn_dataassistant.api import Application, Filter, Input
from hbn_dataassistant.core.observations import CheckResult, Observation
from hbn_dataassistant.participant_archive.listings import release_listing, table_listing
from hbn_dataassistant.participant_archive import release
from hbn_dataassistant.participants import ParticipantIndex, distribution
from hbn_dataassistant.providers.nitrc import Archive
from hbn_dataassistant.research.download_plan import DownloadFile, DownloadPlan, Location

A = "NDARAA123ABC"
B = "NDARBB456DEF"
MRI = "nitrc_mri_r11"
EEG = "eeg_bids_r1"
META = "metadata_r11_1"


class ParticipantArchiveTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.app = Application(runtime_dir=self.root / "runtime")
        self.archive = self.app.archive
        bundle = patch.object(release, "BUNDLED_ARCHIVE", self.root / "bundled-release")
        bundle.start()
        self.addCleanup(bundle.stop)

    def _seed(self, *, bids_context=False):
        path = f"sub-{A}/eeg/sub-{A}_task-rest_eeg.edf"
        file = {
            "relative_path": path,
            "size_bytes": 100,
            "locator": {"kind": "http", "url": "https://example.org/" + path},
        }
        eeg = self.app.catalog.get(EEG)
        files = [file]
        if bids_context:
            files.extend({
                "relative_path": name, "size_bytes": 100,
                "locator": {"kind": "http", "url": "https://example.org/" + name},
            } for name in ("dataset_description.json", "task-rest_eeg.json", "participants.tsv"))
        observation = Observation(
            EEG + ":files", eeg["provider"], EEG, eeg["url"], {"version": "fixture"}, files
        )
        repo = self.archive.index.repository
        repo.apply(CheckResult(repo.active, self.app.catalog.fingerprint, [observation]))
        items = (Archive(A, f"data/Archives/HBN/MRI/Site-CBIC/{A}.tar.gz"),)
        mri = self.app.catalog.get(MRI)
        metadata = self.app.catalog.get(META)
        client = Mock()
        client.get.return_value = f"Identifier,Age,Extra\n{A},12,note\n{B},9,other\n".encode()
        with (
            patch.object(self.app.nitrc, "public_release_archives", return_value=items),
            patch(
                "hbn_dataassistant.participant_archive.field_tables.table_listing",
                side_effect=lambda r, **options: table_listing(r, client=client, **options),
            ),
        ):
            self.archive.update(targets=(MRI, META))
        return mri, items

    def test_bids_download_includes_root_metadata_from_the_pinned_release(self):
        self._seed(bids_context=True)
        cohort = self.archive.select(require=["bids_eeg"])
        study = self.app.study
        request = study.plan_download(EEG, cohort=cohort)
        paths = {file.path for file in request.files}
        self.assertIn("dataset_description.json", paths)
        self.assertIn("task-rest_eeg.json", paths)
        self.assertNotIn("participants.tsv", paths)
        subset = study.plan_download(EEG, cohort=cohort, suffixes=[".edf"])
        self.assertEqual(len(subset.files), 1)

    def test_downsampled_eeg_zip_filters_work_from_the_shipped_archive(self):
        record_id = "eeg_bdf_r11_mini"
        bundled = Path(__file__).resolve().parents[1] / "hbn_dataassistant" / "resources" / "participant_archive"
        with patch.object(release, "BUNDLED_ARCHIVE", bundled):
            cohort = self.archive.select(require=("eeg_downsampled",), records=(record_id,), include_reported=False)
        self.assertEqual(cohort.count(), 20)
        rows = list(cohort.files(record_ids=(record_id,)))
        self.assertEqual({row["evidence_type"] for row in rows}, {"public_archive"})
        self.assertEqual(len({row["id"] for row in rows}), 1)
        plan = self.app.study.plan_download(record_id, cohort=cohort)
        self.assertEqual(len(plan.files), 1)
        self.assertEqual(plan.requested_participants, 20)
        self.assertEqual(set(plan.participants), set(cohort.participant_ids))

    def test_quick_export_uses_selected_ids_and_preserves_unknown_availability(self):
        self._seed()
        path = self.root / "participants.tsv"
        self.archive.export_participants(
            path, measurements=True, resources=True, columns={META: ("Age", "Extra")},
        )
        with path.open(newline="") as stream:
            matching, other = csv.DictReader(stream, delimiter="\t")
        self.assertEqual((matching["participant_id"], other["participant_id"]), (A, B))
        self.assertEqual(matching[f"{META}:Age"], "12")
        self.assertEqual(other[f"{META}:Extra"], "other")
        self.assertEqual(matching["measurement:bids_eeg"], "1")
        self.assertEqual(matching[f"dataset:{MRI}"], "1")
        self.assertEqual(other[f"dataset:{MRI}"], "")
        self.assertEqual(other[f"dataset:{EEG}"], "")

        path = self.root / "filtered.csv"
        cohort = self.archive.select(participant=B)
        table = self.app.catalog.get(META)
        self.archive.field_tables.store(table, f"Identifier,Age\n{B},9\n{B},10\n".encode())
        self.archive.export_participants(
            path, cohort=cohort, resources=True, columns={META: ("Age",)}, zero_for_unknown=True,
        )
        with path.open(newline="") as stream:
            row, = csv.DictReader(stream)
        self.assertEqual(row["participant_id"], B)
        self.assertEqual(row[f"dataset:{EEG}"], "0")
        self.assertEqual(row[f"{META}:Age"], "")

    def test_quick_export_distinguishes_reported_and_observed_measurements(self):
        self._seed()
        cohort = self.archive.select()
        availability = {
            A: {"bold": ["reported_available"], "t1w": ["file_observed", "reported_available"]},
            B: {"bold": ["file_observed"]},
        }
        path = self.root / "evidence.csv"
        with patch.object(type(cohort), "availability", return_value=availability):
            self.archive.export_participants(path, cohort=cohort, measurements=True, reported_measurements=True)
        with path.open(newline="") as stream:
            reported, observed = csv.DictReader(stream)
        self.assertEqual((reported["measurement:bold"], reported["measurement_reported:bold"]), ("", "1"))
        self.assertEqual((observed["measurement:bold"], observed["measurement_reported:bold"]), ("1", ""))
        self.assertEqual((reported["measurement:t1w"], reported["measurement_reported:t1w"]), ("1", "1"))

    def test_select_by_evidence_and_age_and_resolve_exact_files(self):
        self._seed()
        self.assertEqual(self.archive.status()["participants"], 2)
        cohort = self.archive.select(modalities=["MRI", "EEG"], age=(10, 15))
        self.assertEqual(cohort.participant_ids, (A,))
        self.assertEqual(self.archive.select(require=["t1w"]).count(), 0)
        self.assertEqual(
            cohort.index.records_for(cohort.participant_ids, cohort.snapshots),
            {EEG: 1, MRI: 1, META: 1},
        )
        eeg = self.app.study.plan_download(EEG, cohort=cohort)
        self.assertEqual(len(eeg.files), 1)
        self.assertTrue(eeg.files[0].path.endswith("_eeg.edf"))
        metadata = self.app.study.plan_download(META, cohort=cohort, table_only=True)
        self.assertEqual(metadata.participants, (A,))
        self.assertEqual(len(metadata.files), 1)
        self.assertTrue(metadata.files[0].checksum)
        saved = self.root / "cohort.json"
        cohort.save(saved)
        restored = self.app.load_cohort(saved)
        self.assertEqual(restored.participant_ids, cohort.participant_ids)
        self.assertEqual(restored.snapshots, cohort.snapshots)
        self.assertEqual(restored.criteria, cohort.criteria)

    def test_local_table_rules_apply_to_both_ways_of_finding_participants(self):
        self._seed()
        local = self.root / "demo.csv"
        local.write_text(f"ID,Score\n{A},8\n{B},3\n", encoding="utf-8")
        item = Input("demo", "loris", str(local), "table", "fixture", "ID")
        self.app.workspace.register(item)
        rule = Filter("demo", "Score", ">", "5")
        self.assertEqual(self.archive.select(filters=[rule]).participant_ids, (A,))
        study = self.app.study
        local_selection = study.select(study.prepare(), filters=[rule])
        cohort = self.archive.for_local_selection(local_selection)
        self.assertEqual(cohort.participant_ids, (A,))
        self.assertEqual(self.app.study.plan_download(EEG, cohort=cohort).participants, (A,))

    def test_public_fields_filter_offline_and_record_the_source(self):
        self._seed()
        source = f"public:{META}"
        self.assertIn("Extra", self.archive.field_tables.fields(META))
        with patch("hbn_dataassistant.providers.http.HTTPClient.get", side_effect=AssertionError("network")):
            cohort = self.archive.select(filters=[
                Filter(source, "Extra", "contains", "not"),
                Filter(source, "Age", ">=", 8),
            ])
        self.assertEqual(cohort.participant_ids, (A,))
        self.assertIn("sha256", cohort.criteria["table_fingerprints"][source])

    def test_imported_score_can_match_a_participant_absent_from_the_file_archive(self):
        self._seed()
        newer = "NDARCC789GHI"
        local = self.root / "wisc.csv"
        local.write_text(f"Identifiers,WISC_FSIQ\n{A},80\n{newer},115\n", encoding="utf-8")
        resource = "assessment_wechsler_intelligence_scale_for_children_5_child"
        self.app.workspace.register(Input("wisc", resource, str(local), "table", "approved", "Identifiers"))
        rule = Filter("wisc", "WISC_FSIQ", ">=", 100)
        self.assertEqual(self.archive.select(filters=[rule]).participant_ids, (newer,))
        self.assertEqual(self.archive.select(filters=[rule], participant=A).participant_ids, ())
        self.assertEqual(self.archive.select(filters=[rule], modalities=["MRI"]).participant_ids, ())

    def test_published_s3_table_uses_the_public_https_adapter(self):
        record = self.app.catalog.get("pod2_qc_table")
        client = Mock()
        client.get.return_value = f"subject_id\texpert_qc_score\nsub-{A}\t0.85\n".encode()
        result = table_listing(record, client=client)
        self.assertTrue(client.get.call_args.args[0].startswith("https://"))
        self.assertEqual(result["entries"][0]["locator"]["kind"], "s3")
        self.assertEqual(result["entries"][0]["participant"], A)

    def test_inspection_discards_raw_data_and_preserves_member_evidence(self):
        record, archives = self._seed()
        archive = archives[0]
        with patch.object(self.app.nitrc, "public_release_archives", return_value=archives):
            listing = release_listing(self.app.nitrc, record)
        relative = f"{A}/{A}.tar.gz"
        location = Location(MRI, listing["version"], archive.locator, access=record["access"])
        plan = DownloadPlan(
            MRI, listing["version"], (DownloadFile(relative, None, None, (location,)),), {}, (A,), 1
        )
        stage = []

        def transfer(request, destination, **_):
            stage.append(Path(destination))
            output = stage[-1] / request.files[0].path
            output.parent.mkdir()
            with tarfile.open(output, "w:gz") as stream:
                info = tarfile.TarInfo(f"{A}/anat_T1w/image.nii.gz")
                info.size = 3
                stream.addfile(info, BytesIO(b"mri"))

        cls = type(self.app.study)
        with (
            patch.object(cls, "plan_download", return_value=plan),
            patch.object(cls, "transfer", side_effect=transfer),
        ):
            self.archive.inspect_release(MRI, A, authorized=True, max_bytes=2048)
            resumed = self.archive.inspect_pending(MRI, authorized=True, max_bytes=2048)
        self.assertEqual(resumed["inspection"]["files_previously_inspected"], 1)
        self.assertEqual(resumed["inspection"]["transfer_bytes"], 0)
        self.assertEqual(len(stage), 1)
        self.assertFalse(stage[0].exists())
        self.assertGreater(self.archive._listings()[MRI]["entries"][0]["size"], 0)
        self.assertEqual(self.archive.select(require=["t1w"]).participant_ids, (A,))
        self.assertIsNotNone(self.archive.index.snapshots(include_private=True).get("private"))

    def test_seed_bootstraps_offline_and_a_generation_change_rebuilds_atomically(self):
        self._seed()
        candidate = ParticipantIndex(self.archive.index.repository, self.root / "seed-candidate")
        candidate.build(targets=[EEG])
        approvals = distribution.review_template(candidate)
        for approval in approvals.values():
            approval.update(
                approved=True,
                license="fixture",
                reference="fixture",
                attribution="fixture",
                reviewer="fixture",
                reviewed_at="2026-01-01",
            )
        distribution.export_index(candidate, release.BUNDLED_ARCHIVE, approvals)
        other = Application(runtime_dir=self.root / "clean").archive
        self.assertTrue(other.needs_initialization())
        with patch(
            "hbn_dataassistant.core.discovery.Discovery.check",
            side_effect=AssertionError("network"),
        ):
            initialized = other.initialize()
            self.assertEqual(initialized["participants"], 1)
            first = other.index.snapshots(include_private=True)
            self.assertIn("bundled", first)
            self.assertFalse(other.needs_initialization())
            cohort = other.select(require=["bids_eeg"])
            self.assertEqual(cohort.participant_ids, (A,))
            self.assertEqual(
                len(other.application.study.plan_download(EEG, cohort=cohort).files), 1
            )
            generation = release.generation()
            with patch.object(release, "generation", return_value=generation + 1):
                self.assertTrue(other.needs_initialization())
                with patch.object(other, "_rebuild", side_effect=OSError("failed")):
                    with self.assertRaises(OSError):
                        other.initialize()
                self.assertEqual(other.index.snapshots(include_private=True), first)
                self.assertEqual(other.status()["knowledge_generation"], generation)
                self.assertEqual(other.initialize()["knowledge_generation"], generation + 1)
                self.assertFalse(other.needs_initialization())
