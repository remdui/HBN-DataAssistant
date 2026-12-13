"""A case must never show or export rows or files from another participant."""

import csv
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from hbn_dataassistant.api import Application, Input
from hbn_dataassistant.participants import Cohort
from hbn_dataassistant.research.participant_case import inspect_case_archive


A, B = "NDARAA123ABC", "NDARBB456DEF"


class ParticipantCaseTest(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.app = Application(runtime_dir=self.root / "state", data_dir=self.root / "data")
        self.study = self.app.study
        self.cohort = Cohort(self.app.archive.index, (A, B), {}, {
            "archive_selection": True, "live_resource_versions": {"eeg_bids_r11": "v1"},
        })
        table = self.root / "visits.csv"
        table.write_text(f"ID,Visit,Score\n{A},01,104\n{B},01,9999\n{A},02,111\n", encoding="utf-8")
        self.app.workspace.register(Input("visits", "loris", str(table), "table", "synthetic", "ID"))
        self.bids = self.root / "mri"
        self.bids.mkdir()
        (self.bids / "dataset_description.json").write_text('{"Name":"Synthetic","BIDSVersion":"1.10.0"}')
        for pid in (A, B):
            path = self.bids / f"sub-{pid}/ses-01/anat/sub-{pid}_ses-01_acq-high_T1w.nii.gz"
            path.parent.mkdir(parents=True)
            path.write_bytes(b"synthetic MRI")
        self.app.workspace.register(Input("mri", "rbc_bids", str(self.bids), "files", "synthetic"))

    def _record_download(self, path, record, *, participants=()):
        (path.parent / ".hbn-download.json").write_text(json.dumps({
            "record_id": record, "version": "fixture",
            "participants": participants, "files": {path.name: {}},
        }))
        self.app.datasets.record(path.parent, path.parent.name, downloaded=True)

    def test_case_combines_metadata_exact_paths_and_unregistered_downloads(self):
        folder = self.root / "shared"
        folder.mkdir()
        table = folder / "participants.tsv"
        table.write_text(f"participant_id\tsex\nsub-{A}\t01\nsub-{B}\t02\n", encoding="utf-8")
        self._record_download(table, "nemar_r11_participants")
        path = self.root / "whole" / "release.zip"
        path.parent.mkdir()
        with ZipFile(path, "w") as archive:
            archive.writestr(f"{A}/{A}.bdf", "synthetic")
            archive.writestr(f"{B}/{B}.bdf", "synthetic")
        self._record_download(path, "eeg_bdf_r11_mini")
        mismatched = self.root / "other" / f"{B}.zip"
        mismatched.parent.mkdir()
        with ZipFile(mismatched, "w"):
            pass
        self._record_download(mismatched, "eeg_bdf_r11_mini", participants=(B,))

        attributes = {"id": A, "files": [], "availability": {}, "attributes": [
            {"record_id": "metadata_r11_1", "version": "11.1", "index_scope": "bundled",
             "file_id": "source", "row_number": 2, "name": "Age", "value": "12"},
        ]}
        with patch.object(self.cohort.index, "participant", return_value=attributes):
            case = self.study.inspect_participant(A, cohort=self.cohort)
        self.assertEqual(case.cohort.participant_ids, (A,))
        self.assertEqual({source["record_id"] for source in case.sources},
                         {"loris", "rbc_bids", "eeg_bids_r11", "nemar_r11_participants",
                          "eeg_bdf_r11_mini", "metadata_r11_1"})
        self.assertEqual([row["Visit"] for row in case.tables[0].table.rows], ["01", "02"])
        self.assertEqual(case.tables[-1].table.rows, ({"participant_id": A, "Age": "12"},))
        self.assertEqual({pkg.name for pkg in case.packages}, {"whole", "shared"})
        self.assertTrue(all(B not in str(file.path) for file in case.files))
        self.assertEqual(next(file.member for file in case.files if file.path == path), f"{A}/{A}.bdf")
        self.assertFalse(case.issues)
        case = inspect_case_archive(case, path)
        self.assertEqual([row["member"] for row in case.archive_members[str(path)]], [f"{A}/{A}.bdf"])

        destination = self.study.export_participant(case, self.root / "case.zip")
        with ZipFile(destination) as archive:
            output = list(csv.DictReader(StringIO(archive.read("tables/visits.csv").decode())))
            self.assertEqual([row["participant_id"] for row in output], [A, A])
            self.assertTrue(all(B not in file for file in archive.namelist()))
            self.assertNotIn(".nii.gz", " ".join(archive.namelist()))
            inventory = archive.read("local_files.tsv").decode()
            self.assertNotIn(B, inventory)
            self.assertNotIn(B, archive.read("archive_members.tsv").decode())
            report = list(csv.DictReader(StringIO(inventory), delimiter="\t"))
            self.assertTrue(any(row["ses"] == "01" for row in report))
        self.assertEqual(self.app.datasets.entries()[str(destination)]["participants"], [A])

    def test_older_study_exports_are_matched_by_recorded_rows(self):
        prepared = self.study.prepare(names=["visits"])
        selected = self.study.select(prepared, pinned_participants=(A, B))
        destination = self.study.save(
            selected, self.root / "study.zip", table_format="tsv", container="zip", remember=False,
        )
        self.app.datasets.record(destination, "Previous study")
        case = self.study.inspect_participant(A, cohort=self.cohort)
        self.assertEqual(case.packages[0].name, "Previous study")
        self.assertEqual([row["Score"] for row in case.tables[-1].table.rows], ["104", "111"])
        with self.assertRaisesRegex(ValueError, "outside this cohort"):
            self.study.inspect_participant("NDARCC789GHI", cohort=self.cohort)

    def test_changed_receipt_is_reported_without_claiming_availability(self):
        folder = self.root / "download"
        folder.mkdir()
        path = folder / f"{A}.bdf"
        path.write_bytes(b"local")
        self._record_download(path, "eeg_bdf_r11_mini", participants=(A,))
        (folder / ".hbn-download.json").write_text("{}")
        case = self.study.inspect_participant(A, cohort=self.cohort)
        self.assertFalse(case.packages)
        self.assertTrue(any("receipt is missing or changed" in issue for issue in case.issues))
        self.assertNotIn(path, {file.path for file in case.files})
