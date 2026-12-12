"""Primary table joins preserve repeated HBN observations across interfaces."""

import csv
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import importlib.util
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from hbn_dataassistant.api import Application, Filter, Input, Table
from hbn_dataassistant.cli import main


A, B, C = "NDARAA123ABC", "NDARBB456DEF", "NDARCC789GHI"


class AnalysisTableTest(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.app = Application(runtime_dir=self.root / "state")
        self.study = self.app.study
        self.sources = [
            self.input("trials", "Visit,Run,RT", [
                f"{A},02,01,0.5", f"{A},02,01,0.6", f"{A},02,1,0.7",
                f"{A},01,01,0.8", f"{A},,01,0.9", f"{C},02,01,1.0",
            ]),
            self.input("demographics", "Sex", [f"{A},01", f"{B},1"]),
            self.input("visits", "Session,Age", [f"{A},02,12", f"{A},01,11"]),
            self.input("quality", "Session,RunID,Accept", [
                f"{A},02,01,yes", f"{A},02,1,no", f"{A},,01,yes",
                f"{A},03,01,no", f"{A},03,01,yes",
            ]),
            self.input("eligibility", "Eligible", [f"{A},yes", f"{B},yes"]),
        ]
        self.join = {
            "anchor": "trials",
            "keys": {"demographics": {}, "visits": {"Visit": "Session"},
                     "quality": {"Visit": "Session", "Run": "RunID"}},
        }
        self.columns = {"trials": ["RT"], "visits": ["Age"], "quality": ["Accept"]}
        self.selection = self.study.select(self.study.prepare(inputs=self.sources), require=["eligibility"])

    def input(self, name, headers, rows):
        """Create a small table with synthetic HBN identifiers."""
        path = self.root / f"{name}.csv"
        path.write_text("\n".join([f"ID,{headers}", *rows, ""]), encoding="utf-8")
        return Input(name, "loris", str(path), "table", "synthetic", "ID")

    def test_analysis_table_and_saved_export_have_the_same_rows(self):
        table = self.study.analysis_table(self.selection, anchor_join=self.join, columns=self.columns)
        self.assertEqual(table.columns, ("participant_id", "trials.RT", "demographics.Sex", "visits.Age", "quality.Accept"))
        self.assertEqual(table.as_columns(), {
            "participant_id": [A] * 5,
            "trials.RT": ["0.5", "0.6", "0.7", "0.8", "0.9"],
            "demographics.Sex": ["01"] * 5,
            "visits.Age": ["12", "12", "12", "11", None],
            "quality.Accept": ["yes", "yes", "no", None, None],
        })
        coverage = table.provenance["join_coverage"]
        preview = self.study.analysis_table(self.selection, anchor_join=self.join, columns=self.columns, limit=2)
        self.assertEqual(preview.rows, table.rows[:2])
        self.assertEqual(preview.provenance, {**table.provenance, "row_count": 5})
        self.assertEqual(coverage["participants_with_primary_rows"], 1)
        self.assertEqual(coverage["selected_participants"], 2)
        self.assertEqual(coverage["attachments"][-1], {
            "input": "quality", "matched_rows": 3, "unmatched_rows": 2,
            "primary_rows_without_key": 1, "source_rows_without_key": 1,
        })
        plan = self.study.save_plan(self.selection, self.root / "trials.json", anchor_join=self.join, columns=self.columns)
        self.assertEqual(self.study.estimate_file(plan)["join_coverage"], coverage)
        destination = Path(self.study.run_file(plan, authorized=True)["export"])
        with (destination / "measurements.csv").open(newline="", encoding="utf-8") as stream:
            self.assertEqual(list(csv.DictReader(stream)), [
                {key: value if value is not None else "" for key, value in row.items()} for row in table.rows
            ])
        self.assertTrue((destination / "join_coverage.tsv").is_file())
        self.assertNotIn("eligibility", (destination / "columns.csv").read_text())
        with (destination / "participants.csv").open(newline="", encoding="utf-8") as stream:
            self.assertEqual([row["participant_id"] for row in csv.DictReader(stream)], [A, B])

    def test_ambiguous_used_keys_stop_export_and_row_filters_resolve_them(self):
        quality = self.sources[3]
        with Path(quality.path).open("a", encoding="utf-8") as stream:
            stream.write(f"{A},02,01,no\n")
        selected = self.study.select(
            self.study.prepare(inputs=self.sources), filters=[Filter("quality", "Accept", "=", "yes")],
        )
        destination = self.root / "ambiguous"
        with self.assertRaisesRegex(ValueError, "quality has multiple matching rows for participant ID"):
            self.study.save(selected, destination, anchor_join=self.join)
        self.assertFalse(destination.exists())
        table = self.study.analysis_table(selected, anchor_join=self.join, matching_rows=True)
        self.assertEqual(table.as_columns()["quality.Accept"], ["yes", "yes", None, None, None])

    def test_single_table_respects_row_filters_and_is_an_independent_result(self):
        selected = self.study.select(self.selection.data, filters=[Filter("trials", "Visit", "=", "01")])
        table = self.study.analysis_table(selected, name="trials", matching_rows=True, columns=self.columns)
        self.assertEqual(table.rows, ({"participant_id": A, "RT": "0.8"},))
        table.rows[0]["RT"] = "changed"
        self.assertEqual(selected.data.tables["trials"].rows[3]["RT"], "0.8")
        with self.assertRaisesRegex(ValueError, "Choose a loaded input table"):
            self.study.analysis_table(selected)
        with self.assertRaisesRegex(ValueError, "Choose either a primary table or an all-table merge"):
            self.study.save_plan(selected, self.root / "invalid.json", anchor_join=self.join, merge=True)

    def test_cli_reports_join_coverage_without_writing_a_dataset(self):
        for item in self.sources:
            self.app.workspace.register(item)
        stdout, stderr = StringIO(), StringIO()
        target = self.root / "cli-output"
        with redirect_stdout(stdout), redirect_stderr(stderr):
            status = main([
                "--runtime-dir", str(self.app.runtime_dir), "workspace", "export", str(target),
                "--dry-run", "--require", "eligibility", "--primary-table", "trials",
                "--attach-by-participant", "demographics", "--attach-key", "visits", "Visit", "Session",
                "--attach-key", "quality", "Visit", "Session", "--attach-key", "quality", "Run", "RunID",
            ])
        self.assertEqual(status, 0, stderr.getvalue())
        estimate = json.loads(stdout.getvalue())
        self.assertEqual(estimate["join_coverage"]["primary_rows"], 5)
        self.assertEqual(estimate["join_coverage"]["attachments"][-1]["matched_rows"], 3)
        self.assertFalse(target.exists())

    @unittest.skipUnless(importlib.util.find_spec("pandas"), "Optional pandas dependency not installed")
    def test_pandas_preserves_exact_codes_and_nullable_numeric_values(self):
        import pandas as pd

        table = Table(("participant_id", "code", "age", "count", "mixed"), (
            {"participant_id": A, "code": "01", "age": 11.5, "count": 2**53 + 1, "mixed": 1},
            {"participant_id": A, "code": "1", "age": None, "count": None, "mixed": "01"},
        ), {"release": "synthetic"})
        frame = table.to_pandas()
        self.assertEqual(list(frame["code"]), ["01", "1"])
        self.assertEqual(frame["count"][0], 2**53 + 1)
        self.assertTrue(pd.isna(frame["age"][1]))
        self.assertEqual(str(frame["age"].dtype), "Float64")
        self.assertEqual(list(frame["mixed"]), [1, "01"])
        self.assertEqual(frame.attrs["release"], "synthetic")
