"""Offline checks for the study workflow shared by the public interfaces."""

import csv
from contextlib import redirect_stdout, redirect_stderr
from dataclasses import replace
from io import BytesIO, StringIO
import json
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from hbn_dataassistant.api import Application, Filter, Input, numeric_columns
from hbn_dataassistant.cli import main
from hbn_dataassistant.research.downloads import Downloader
from hbn_dataassistant.research.input_sources import attach_download, import_kinds

A = "NDARAA123ABC"
B = "NDARBB456DEF"


class StudyTests(unittest.TestCase):
    def test_completed_hbn_download_is_added_with_its_source_and_reused(self):
        study = self.app.study
        record = self.app.catalog.get("metadata_r11_1")
        request = study.plan_download(record["id"])
        destination = self.root / "download"
        destination.mkdir()
        (destination / request.files[0].path).write_text(
            f"Identifier,Age\n{A},11\n", encoding="utf-8"
        )
        item = attach_download(self.app.workspace, request, destination, "table")
        self.assertEqual(item.id_column, "Identifier")
        self.assertEqual(item.version, request.version)
        self.assertEqual(attach_download(self.app.workspace, request, destination, "table"), item)
        self.assertEqual(self.app.workspace.inputs(), [item])
        self.assertEqual(import_kinds(self.app.catalog.get("pheno_dictionary_r11")), ())
    def test_saved_study_plan_replays_and_detects_a_changed_input(self):
        source = self.root / "assessments.csv"
        source.write_text(f"ID,Visit\n{A},baseline\n{B},followup\n", encoding="utf-8")
        study = self.app.study
        data = study.prepare(inputs=[Input("visits", "loris", str(source), "table", "test", "ID")])
        selected = study.select(data, pinned_participants=[A])
        recipe = study.save_plan(selected, self.root / "recipe.json", copy_files=False)
        document = json.loads(recipe.read_text())
        self.assertEqual(document["selection"]["pinned_participants"], [A])
        with redirect_stdout(StringIO()):
            result = study.run_file(recipe, authorized=True)
        output = Path(result["export"])
        self.assertEqual(output.name, "recipe-dataset")
        self.assertNotIn(B, (output / "visits.csv").read_text())

        source.write_text(f"ID,Visit\n{A},followup\n", encoding="utf-8")
        document["export"]["destination"] = "changed"
        recipe.write_text(json.dumps(document), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Tables changed.*visits"):
            study.run_file(recipe, authorized=True)
        self.assertFalse((self.root / "changed").exists())

    def test_imaging_inventory_preserves_acquisition_and_source_paths(self):
        scans = self.root / "scans"
        image = scans / f"sub-{A}/ses-01/func/sub-{A}_ses-01_task-rest_run-2_bold.nii.gz"
        image.parent.mkdir(parents=True)
        image.write_bytes(b"synthetic imaging bytes")
        study = self.app.study
        data = study.prepare(inputs=[Input("mri", "rbc_bids", str(scans), "files", "test")])
        selected = study.select(data)
        linked = study.save(selected, self.root / "links", copy_files=False)
        with (linked / "file_inventory.csv").open(newline="") as stream:
            row, = csv.DictReader(stream)
        self.assertEqual((row["session"], row["task"], row["run"]), ("01", "rest", "2"))
        self.assertEqual(Path(row["source_path"]), image)
        self.assertEqual(row["exported_path"], "")
        self.assertFalse((linked / "files").exists())

        copied = study.save(selected, self.root / "copies", file_layout="source")
        with (copied / "file_inventory.csv").open(newline="") as stream:
            row, = csv.DictReader(stream)
        exported = copied / row["exported_path"]
        self.assertEqual(exported, copied / "files/mri" / image.relative_to(scans))
        self.assertEqual(exported.read_bytes(), image.read_bytes())

    def test_export_reports_missing_participant_data_and_repeated_assessments(self):
        assessments = self.root / "assessments.csv"
        assessments.write_text(f"ID,Visit\n{A},baseline\n{A},followup\n", encoding="utf-8")
        demographics = self.root / "demographics.csv"
        demographics.write_text(f"ID,Age\n{A},12\n{B},11\n", encoding="utf-8")
        study = self.app.study
        data = study.prepare(inputs=[
            Input("assessments", "loris", str(assessments), "table", "test", "ID"),
            Input("demographics", "loris", str(demographics), "table", "test", "ID"),
        ])
        selection = study.select(data)
        output = study.save(selection, self.root / "coverage")
        with (output / "input_coverage.csv").open(newline="") as stream:
            counts = {row["input"]: row for row in csv.DictReader(stream)}
        self.assertEqual(counts["assessments"]["participants_without_data"], "1")
        self.assertEqual(counts["assessments"]["participants_with_repeated_rows"], "1")
        self.assertEqual(counts["assessments"]["records"], "2")
        self.assertEqual(counts["demographics"]["participants_without_data"], "0")

    def test_assessment_export_can_keep_only_the_rows_that_matched(self):
        assessments = self.root / "assessments.csv"
        assessments.write_text(
            f"ID,Visit,Score\n{A},baseline,12\n{A},followup,30\n{B},baseline,30\n",
            encoding="utf-8",
        )
        demographics = self.root / "demographics.csv"
        demographics.write_text(f"ID,Age\n{A},12\n{B},11\n", encoding="utf-8")
        study = self.app.study
        data = study.prepare(inputs=[
            Input("assessments", "loris", str(assessments), "table", "test", "ID"),
            Input("demographics", "loris", str(demographics), "table", "test", "ID"),
        ])
        selection = study.select(data, filters=[
            Filter("assessments", "Visit", "=", "baseline"),
            Filter("assessments", "Score", "<", 20),
        ])
        self.assertEqual(selection.participant_ids, (A,))
        output = study.save(
            selection, self.root / "baseline", matching_rows=True,
            columns={"assessments": ["Visit"]},
        )
        with (output / "assessments.csv").open(newline="") as stream:
            self.assertEqual(list(csv.DictReader(stream)), [{"participant_id": A, "Visit": "baseline"}])
        self.assertIn(A, (output / "demographics.csv").read_text())
        provenance = json.loads((output / "provenance.json").read_text())
        self.assertEqual(provenance["assessment_rows"], "matching_rows")

    def test_export_estimate_counts_provenance(self):
        source = self.root / "fields.csv"
        columns = [f"field_with_a_long_name_{index}" for index in range(500)]
        with source.open("w", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["ID", *columns])
            writer.writerow([A, *(["7"] * len(columns))])
        study = self.app.study
        data = study.prepare(inputs=[Input("fields", "loris", str(source), "table", "test", "ID")])
        selection = study.select(data)
        destination = self.root / "wide-output"
        access = study.export_access_gaps(selection)
        estimate = study.estimate_export(selection, destination, access_report=access)
        study.save(selection, destination, access_report=access)
        self.assertEqual(estimate["output_bytes"], sum(file.stat().st_size for file in destination.iterdir()))

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.app = Application(runtime_dir=self.root / "runtime")

    def test_python_prepare_transform_select_and_save(self):
        file = self.root / "measurements.csv"
        file.write_text(f"ID,Age\n{A},8\n{B},-999\n", encoding="utf-8")
        study = self.app.study
        loaded = study.prepare(
            inputs=[Input("demo", "loris", str(file), "table", "v1", "ID", ("-999",))]
        )
        data = numeric_columns(loaded, "demo", ["Age"])
        self.assertEqual(loaded.tables["demo"].rows[0]["Age"], "8")
        self.assertIsNone(data.tables["demo"].rows[1]["Age"])
        with self.assertRaisesRegex(ValueError, "preserve participant"):
            data.transform_table(
                "demo", lambda table: replace(table, rows=table.rows[::-1]), label="reverse"
            )
        selection = study.select(data, filters=[Filter("demo", "Age", "=", "8")])
        self.assertEqual(selection.participant_ids, (A,))
        destination = study.save(selection, self.root / "result", merge=True)
        with (destination / "measurements.csv").open(newline="", encoding="utf-8") as stream:
            self.assertEqual(
                list(csv.DictReader(stream)), [{"participant_id": A, "demo.Age": "8.0"}]
            )
        provenance = json.loads((destination / "provenance.json").read_text())
        self.assertEqual(
            provenance["table_provenance"]["demo"]["preprocessing"],
            [{"name": "numeric_columns", "parameters": {"columns": ["Age"]}}],
        )
        self.assertEqual(self.app.workspace.inputs(), [])

    def test_cli_downloads_and_runs_the_plan_relative_to_its_file(self):
        body = f"ID,Age\n{A},8\n{B},10\n".encode()

        class Response(BytesIO):
            headers = {"Content-Type": "text/csv", "Content-Length": str(len(body))}

            def geturl(self):
                return "https://example.org/metadata.csv"

        class Opener:
            def open(self, request, timeout):
                return Response(body)

        plan = self.root / "study.json"
        plan.write_text(
            json.dumps(
                {
                    "downloads": [
                        {
                            "record_id": "metadata_r11_1",
                            "destination": "download",
                            "table_only": True,
                        }
                    ],
                    "inputs": [
                        {
                            "name": "demo",
                            "record_id": "metadata_r11_1",
                            "kind": "table",
                            "path": "download/Metadata_R11.1.csv",
                            "version": "fixture",
                            "id_column": "ID",
                        }
                    ],
                    "preprocessing": [
                        {"operation": "numeric_columns", "input": "demo", "columns": ["Age"]}
                    ],
                    "selection": {
                        "filters": [
                            {"source": "demo", "column": "Age", "operator": ">=", "value": 9}
                        ]
                    },
                    "export": {"destination": "dataset", "merge": True, "copy_files": False},
                }
            ),
            encoding="utf-8",
        )
        args = ["--runtime-dir", str(self.app.runtime_dir), "workspace", "run", str(plan)]
        with patch(
            "hbn_dataassistant.controllers.study.Downloader", return_value=Downloader(Opener())
        ) as transport:
            with redirect_stderr(StringIO()):
                self.assertEqual(main(args), 1)
            transport.assert_not_called()
            output = StringIO()
            with redirect_stdout(output), redirect_stderr(StringIO()):
                self.assertEqual(main([*args, "--authorized"]), 0)
        self.assertEqual(json.loads(output.getvalue())["participants"], 1)
        self.assertTrue((self.root / "download" / ".hbn-download.json").is_file())
        provenance = json.loads((self.root / "dataset" / "provenance.json").read_text())
        self.assertIn("study_plan_digest", provenance["criteria"])

    def test_select_native_mri_by_scan_type_without_unpacking(self):
        scans = self.root / "scans"
        scans.mkdir()
        archive = scans / f"sub-{A}.tar.gz"
        with tarfile.open(archive, "w:gz") as output:
            for name in (
                f"{A}/anat_T1w/image.nii.gz",
                f"{A}/ses-1_dwi.json",
                f"{B}/anat_T2w/image.nii.gz",
            ):
                info = tarfile.TarInfo(name)
                info.size = 3
                output.addfile(info, BytesIO(b"MRI"))

        study = self.app.study
        data = study.prepare(
            inputs=[Input("native_mri", "nitrc_mri_r11", str(scans), "files", "11")]
        )
        self.assertEqual(data.types, {"t1w": {A}})
        selection = study.select(data, require_types=["t1w"])
        self.assertEqual(selection.participant_ids, (A,))
        output = study.save(selection, self.root / "dataset")
        self.assertEqual(list(scans.iterdir()), [archive])
        self.assertEqual(next(output.rglob("*.tar.gz")).read_bytes(), archive.read_bytes())

    def test_bad_config_reports_the_field(self):
        plan = self.root / "bad.json"
        plan.write_text('{"export":{"destination":"output", "merge":"true"}}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, r"bad.json: export.merge:"):
            self.app.study.run_file(plan)
        self.assertFalse((self.root / "output").exists())

    def test_preflight_and_discard_temporary_table_after_use(self):
        body = f"ID,Age\n{A},8\n{B},10\n".encode()
        config = self.root / "study.json"
        config.write_text(
            json.dumps(
                {
                    "downloads": [
                        {"record_id": "metadata_r11_1", "destination": "scratch", "temporary": True}
                    ],
                    "inputs": [
                        {
                            "name": "demo",
                            "kind": "table",
                            "record_id": "metadata_r11_1",
                            "path": "scratch/Metadata_R11.1.csv",
                            "version": "test",
                            "id_column": "ID",
                        }
                    ],
                    "selection": {
                        "filters": [
                            {"source": "demo", "column": "Age", "operator": ">=", "value": 9}
                        ]
                    },
                    "export": {"destination": "output", "copy_files": False},
                }
            ),
            encoding="utf-8",
        )
        study = self.app.study
        preview = study.estimate_file(config)
        self.assertTrue(preview["output_estimate_pending"])
        self.assertEqual(preview["downloads"][0]["unknown_download_files"], 1)
        self.assertFalse((self.root / "output").exists())
        self.assertFalse((self.root / "scratch").exists())

        def fake_transfer(request, destination, **_):
            destination.mkdir()
            (destination / request.files[0].path).write_bytes(body)

        with patch.object(study, "transfer", side_effect=fake_transfer):
            result = study.run_file(config, authorized=True)
        self.assertEqual(result["participants"], 1)
        self.assertEqual(result["downloads"], [])
        self.assertEqual(list(self.root.glob(".hbn-input-*")), [])
        self.assertFalse((self.root / "scratch").exists())
        with (self.root / "output" / "demo.csv").open(newline="") as stream:
            self.assertEqual(list(csv.DictReader(stream)), [{"participant_id": B, "Age": "10"}])

    def test_insufficient_preflight_space_stops_before_transfer(self):
        config = self.root / "study.json"
        config.write_text(
            '{"downloads":[{"record_id":"metadata_r11_1","destination":"downloads"}],"export":{"destination":"result"}}',
            encoding="utf-8",
        )
        study = self.app.study
        with (
            patch.object(
                study,
                "estimate_download",
                return_value={"known_download_bytes": 100, "unknown_download_files": 0},
            ),
            patch("hbn_dataassistant.research.storage.available_bytes", return_value=0),
            patch.object(study, "transfer") as transfer,
        ):
            with self.assertRaisesRegex(OSError, "Disk space needed"):
                study.run_file(config, authorized=True)
            transfer.assert_not_called()
