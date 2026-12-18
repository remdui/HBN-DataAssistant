"""Check portable study packages and native statistics formats."""

from csv import DictReader
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile
from xml.etree import ElementTree

from hbn_dataassistant.api import Application, Input
from hbn_dataassistant.research.local_datasets import LocalDatasets
from hbn_dataassistant.research.output_formats import available, write_output_table


PID = "NDARAA123ABC"


class ExportFormatsTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.app = Application(runtime_dir=self.root / "runtime")
        self.study = self.app.study
        table = self.root / "assessments.csv"
        table.write_text(
            f"ID,Visit code,Score,Test score,Test-score,Text\n"
            f"{PID},001,12.5,4,5,=1+1\n{PID},002,9,6,7,raw\n", encoding="utf-8",
        )
        self.table = Input("assessments", "loris", str(table), "table", "fixture", "ID")

    def selection(self, *inputs):
        return self.study.select(self.study.prepare(inputs=[self.table, *inputs]))

    def test_zip_contains_both_imaging_sessions_and_replays_saved_plan(self):
        source = self.root / "mri"
        paths = []
        for session in ("01", "02"):
            path = source / f"sub-{PID}/ses-{session}/anat/sub-{PID}_ses-{session}_run-01_T1w.nii.gz"
            path.parent.mkdir(parents=True)
            path.write_bytes(f"synthetic MRI, session {session}".encode())
            paths.append(path)
        item = Input("mri", "rbc_bids", str(source), "files", "test")
        selection = self.selection(item)
        options = {"container": "zip", "table_format": "tsv", "file_layout": "participant"}
        recipe = self.study.save_plan(selection, self.root / "protocol.json", **options)
        plan, _ = self.study.preview_plan(recipe, self.root / "dataset")
        result = self.study.run_plan(plan, authorized=True)
        output = Path(result["export"])
        self.assertEqual(output.name, "dataset.zip")
        with ZipFile(output) as package:
            self.assertIsNone(package.testzip())
            self.assertIn(f"{PID}\t2\tfiles/{PID}", package.read("participants.tsv").decode())
            self.assertEqual(len(package.read("assessments.tsv").splitlines()), 3)
            rows = list(DictReader(package.read("file_inventory.csv").decode().splitlines()))
            self.assertEqual({row["session"] for row in rows}, {"01", "02"})
            provenance = json.loads(package.read("provenance.json"))
            for entry, input_path in zip(provenance["files"], paths):
                self.assertEqual(entry["sha256"], sha256(input_path.read_bytes()).hexdigest())
                self.assertEqual(input_path.read_bytes(), package.read(entry["path"]))
        registry = LocalDatasets(self.root)
        registry.record(output, "dataset")
        self.assertEqual(registry.delete(output), {output})
        self.assertTrue(all(path.is_file() for path in paths))
        self.assertFalse(output.exists())
        paths[1].unlink()
        with self.assertRaisesRegex(ValueError, "Recording inventory changed.*mri"):
            self.study.preview_plan(recipe, self.root / "changed")
        with self.assertRaisesRegex(ValueError, "Recording inventory changed.*mri"):
            self.study.run_file(recipe, authorized=True, destination=self.root / "changed")
        self.assertFalse((self.root / "changed.zip").exists())

    @unittest.skipUnless(available("xlsx"), "optional Excel writer is missing")
    def test_excel_scores_are_numeric_and_codes_and_formulas_are_text(self):
        output = self.study.save(self.selection(), self.root / "excel", table_format="xlsx")
        with ZipFile(output / "assessments.xlsx") as workbook:
            sheet = workbook.read("xl/worksheets/sheet1.xml").decode()
        self.assertIn("<t>001</t>", sheet)
        self.assertIn("<t>=1+1</t>", sheet)
        self.assertNotIn("<f>", sheet)
        self.assertIn("<v>12.5</v>", sheet)

    def test_column_guide_points_to_actual_files_and_variables_in_each_format(self):
        selection = self.selection()
        for format_id in ("csv", "tsv", "xlsx", "sav", "parquet", "rds"):
            if not available(format_id):
                continue
            for merged in (False, True):
                with self.subTest(format=format_id, merged=merged):
                    output = self.study.save(
                        selection, self.root / f"{format_id}-{merged}.zip",
                        table_format=format_id, container="zip", merge=merged,
                        join_keys={"assessments": ["Visit code"]} if merged else None,
                    )
                    expected_file = f"{'measurements' if merged else 'assessments'}.{format_id}"
                    with ZipFile(output) as package:
                        guide = list(DictReader(StringIO(package.read("columns.csv").decode())))
                        self.assertEqual({row["output_file"] for row in guide}, {expected_file})
                        self.assertIn(expected_file, package.namelist())
                        columns = {row["source_field"]: row["output_column"]
                                   for row in guide if not row["output_column"].startswith("observation_key_")}
                        prefix = "assessments." if merged else ""
                        if format_id == "sav":
                            variable_map = list(DictReader(
                                StringIO(package.read("spss_variables.tsv").decode()), delimiter="\t"
                            ))
                            names = {row["source_column"]: row["output_column"]
                                     for row in variable_map if row["table"] == expected_file}
                            self.assertEqual(columns["Test-score"], names[prefix + "Test-score"])
                        else:
                            self.assertEqual(columns["Test-score"], prefix + "Test-score")

    @unittest.skipUnless(available("rds"), "optional RDS writer is missing")
    def test_rds_saved_plan_preserves_codes_typed_measurements_and_missing_values(self):
        import pandas as pd
        import rdata

        data = self.study.prepare(inputs=[self.table], preprocessing=[{
            "operation": "numeric_columns", "input": "assessments", "columns": ["Score"],
        }])
        selection = self.study.select(data)
        recipe = self.study.save_plan(selection, self.root / "r-study.json", table_format="rds")
        output = Path(self.study.run_file(recipe, authorized=True)["export"])
        table = rdata.read_rds(output / "assessments.rds")
        self.assertEqual(list(table["Visit code"]), ["001", "002"])
        self.assertEqual(list(table["Score"]), [12.5, 9.0])
        self.assertEqual(list(table["Test-score"]), ["5", "7"])

        path = self.root / "coded.rds"
        write_output_table(path, ["Code", "Large integer", "Missing score"], [
            {"Code": "étude", "Large integer": 2**53 + 1, "Missing score": 1.5}, {},
        ])
        table = rdata.read_rds(path)
        self.assertEqual(table.iloc[0].to_dict(), {
            "Code": "étude", "Large integer": str(2**53 + 1), "Missing score": 1.5,
        })
        self.assertTrue(pd.isna(table.iloc[1]).all())

    @unittest.skipUnless(available("parquet"), "optional Parquet writer is missing")
    def test_parquet_preserves_text_codes_and_typed_preparation_across_a_saved_plan(self):
        import pyarrow as arrow
        import pyarrow.parquet as parquet

        data = self.study.prepare(inputs=[self.table], preprocessing=[
            {"operation": "numeric_columns", "input": "assessments", "columns": ["Score"]},
            {"operation": "recode_values", "input": "assessments", "column": "Visit code",
             "output": "assessment_visit", "mapping": {"001": 1, "002": None}},
        ])
        plan = self.study.save_plan(self.study.select(data), self.root / "plan.json", table_format="parquet")
        output = Path(self.study.run_file(plan, authorized=True)["export"])
        table = parquet.read_table(output / "assessments.parquet")
        self.assertEqual(table.schema.field("Score").type, arrow.float64())
        self.assertEqual(table.column("assessment_visit").to_pylist(), [1, None])
        self.assertEqual(table.column("Visit code").to_pylist(), ["001", "002"])
        self.assertEqual(table.column("Text").to_pylist(), ["=1+1", "raw"])

    @unittest.skipUnless(available("xlsx"), "optional Excel writer is missing")
    def test_native_table_size_is_measured_beside_destination_and_cleans_up(self):
        destination = self.root / "volume" / "new-folder" / "result"
        volume = self.root / "volume"
        volume.mkdir()

        def verify(path, fields, rows, *, cancelled):
            self.assertEqual(path.parent.parent, volume)
            path.write_bytes(b"partial workbook")
            raise InterruptedError("stop after starting the workbook")

        with patch("hbn_dataassistant.research.output_formats.write_output_table", side_effect=verify):
            with self.assertRaisesRegex(InterruptedError, "stop after starting"):
                self.study.estimate_export(self.selection(), destination, table_format="xlsx")
        self.assertEqual(list(volume.iterdir()), [])

    @unittest.skipUnless(available("xlsx"), "optional Excel writer is missing")
    def test_excel_splits_large_tables_without_losing_columns_or_row_identity(self):
        with patch("hbn_dataassistant.research.output_formats.EXCEL_COLUMNS", 5), patch(
            "hbn_dataassistant.research.output_formats.EXCEL_DATA_ROWS", 1,
        ):
            output = self.study.save(self.selection(), self.root / "large", table_format="xlsx")
        with ZipFile(output / "assessments.xlsx") as workbook:
            pages = [workbook.read(f"xl/worksheets/sheet{i}.xml").decode() for i in range(1, 5)]
        for page in pages:
            self.assertIn("<t>participant_id</t>", page)
            self.assertIn("<t>export_row</t>", page)
            self.assertIn(f"<t>{PID}</t>", page)
        self.assertIn('<c r="B2"><v>1</v></c>', pages[1])
        self.assertIn('<c r="B2"><v>2</v></c>', pages[3])
        self.assertIn("<t>Test-score</t>", pages[1])
        self.assertIn("<t>Text</t>", pages[1])

    @unittest.skipUnless(available("sav"), "optional SPSS writer is missing")
    def test_spss_names_and_values_round_trip(self):
        import pyreadstat

        output = self.study.save(self.selection(), self.root / "spss", table_format="sav")
        table, metadata = pyreadstat.read_sav(output / "assessments.sav")
        self.assertEqual(list(table["Visit_code"]), ["001", "002"])
        self.assertEqual(list(table["Score"]), [12.5, 9.0])
        self.assertEqual(list(table["Test_score_2"]), [5.0, 7.0])
        self.assertIn("Test-score", metadata.column_labels)
        self.assertIn("Test-score\tTest_score_2", (output / "spss_variables.tsv").read_text())

    @unittest.skipUnless(available("xlsx") and available("sav"), "optional table writers are missing")
    def test_native_formats_preserve_typed_measurements_and_literal_codes(self):
        import pyreadstat

        measure = 1.234567890123456e-10
        code = "1234567890123456"
        row = {"participant_id": PID, "measure": measure, "code": code}
        excel = self.root / "measurements.xlsx"
        sav = self.root / "measurements.sav"
        for path in (excel, sav):
            write_output_table(path, tuple(row), [row])

        with ZipFile(excel) as workbook:
            sheet = ElementTree.fromstring(workbook.read("xl/worksheets/sheet1.xml"))
        cell = sheet.find(".//{*}c[@r='B2']")
        self.assertAlmostEqual(float(cell.find("{*}v").text), measure, delta=1e-24)
        cell = sheet.find(".//{*}c[@r='C2']")
        self.assertEqual(cell.find(".//{*}t").text, code)
        exported, _metadata = pyreadstat.read_sav(sav)
        self.assertEqual(exported["measure"].iloc[0], measure)
        self.assertEqual(exported["code"].iloc[0], code)
