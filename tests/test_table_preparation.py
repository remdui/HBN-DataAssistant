"""Use the same file interpretation and code rules in scripts and saved studies."""

import csv
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from hbn_dataassistant.api import Application, Input, Filter, recode_values
from hbn_dataassistant.cli import main
from hbn_dataassistant.research.tables import read_columns


A, B = "NDARAA123ABC", "NDARBB456DEF"


class TablePreparationTest(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.app = Application(runtime_dir=self.root / "state")
        self.path = self.root / "assessment.csv"
        self.path.write_bytes(
            (f"ID;État;Age;Visit\n{A};01;9,5;01\n{A};999;10,5;02\n{B};1;12,0;01\n").encode("windows-1252")
        )
        self.input = Input(
            "assessment", "loris", str(self.path), "table", "synthetic", "ID",
            encoding="windows-1252", delimiter="semicolon",
        )
        self.steps = [
            {"operation": "numeric_columns", "input": "assessment", "columns": ["Age"], "decimal": ","},
            {"operation": "recode_values", "input": "assessment", "column": "État",
             "output": "group_label", "mapping": {"01": "Contrôle", "1": "Observation", "999": None}},
        ]

    def test_import_reads_utf16_marker_and_rejects_an_unspecified_legacy_encoding(self):
        with self.assertRaisesRegex(UnicodeError, "Choose the file's text encoding"):
            read_columns(self.path, delimiter="semicolon")
        utf16 = self.root / "unicode.tsv"
        utf16.write_text(f"ID\tÉtat\n{A}\tContrôle\n", encoding="utf-16")
        self.assertEqual(read_columns(utf16), ["ID", "État"])
        data = self.app.study.prepare(inputs=[Input("test", "loris", str(utf16), "table", "synthetic", "ID")])
        self.assertEqual(data.tables["test"].rows[0]["État"], "Contrôle")

    def test_preparation_preserves_source_codes_and_replays_mapping_and_join(self):
        study = self.app.study
        data = study.prepare(inputs=[self.input], preprocessing=self.steps)
        table = data.tables["assessment"]
        self.assertEqual([row["État"] for row in table.rows], ["01", "999", "1"])
        self.assertEqual([row["group_label"] for row in table.rows], ["Contrôle", None, "Observation"])
        self.assertEqual([row["Age"] for row in table.rows], [9.5, 10.5, 12.0])
        selection = study.select(data, filters=[Filter("assessment", "group_label", "present")])
        plan = study.save_plan(selection, self.root / "protocol.json", matching_rows=True)
        result = Path(study.run_file(plan, authorized=True)["export"])
        with (result / "assessment.csv").open(newline="", encoding="utf-8") as stream:
            self.assertEqual([row["Visit"] for row in csv.DictReader(stream)], ["01", "01"])
        with (result / "columns.csv").open(newline="", encoding="utf-8") as stream:
            columns = {row["output_column"]: row for row in csv.DictReader(stream)}
        self.assertEqual(columns["group_label"]["source_field"], "État")
        self.assertIn("Recoded", columns["group_label"]["preparation"])
        provenance = json.loads((result / "provenance.json").read_text())
        self.assertEqual(provenance["table_provenance"]["assessment"]["table_reading"]["separator"], ";")
        self.assertEqual(self.path.read_bytes().decode("windows-1252").count("999"), 1)

    def test_recode_requires_rules_for_unknown_codes_by_default(self):
        data = self.app.study.prepare(inputs=[self.input])
        with self.assertRaisesRegex(ValueError, "row 2 has a code without a recode rule"):
            recode_values(data, "assessment", "État", "group_label", {"01": "Contrôle"})
        decoded = recode_values(
            data, "assessment", "État", "group_label", {"999": None}, unmapped="keep"
        )
        self.assertEqual([row["group_label"] for row in decoded.tables["assessment"].rows], ["01", None, "1"])
        self.assertNotIn("group_label", data.tables["assessment"].columns)

    def test_cli_registers_legacy_file_and_uses_ordered_preparation(self):
        steps = self.root / "preparation.json"
        steps.write_text(json.dumps(self.steps), encoding="utf-8")
        args = ["--runtime-dir", str(self.app.runtime_dir), "workspace"]
        stdout, stderr = StringIO(), StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            self.assertEqual(main([
                *args, "add", "assessment", "loris", str(self.path), "--authorized",
                "--kind", "table", "--id-column", "ID", "--version", "synthetic",
                "--encoding", "windows-1252", "--delimiter", "semicolon",
            ]), 0, stderr.getvalue())
            self.assertEqual(main([
                *args, "select", "--prepare", str(steps), "--filter", "assessment", "group_label", "=", "Contrôle",
            ]), 0, stderr.getvalue())
        self.assertEqual(json.loads(stdout.getvalue())["participants"], 1)

    def test_event_tables_preserve_run_context_and_distinct_source_codes(self):
        root = self.root / "events"
        directory = root / f"sub-{A}/ses-01/eeg"
        directory.mkdir(parents=True)
        first = directory / f"sub-{A}_ses-01_task-rest_acq-high_run-01_events.tsv"
        second = directory / f"sub-{A}_ses-01_task-rest_acq-high_run-02_events.tsv"
        first.write_text("onset\tduration\tevent_code\n-0.1\t0\t01\n", encoding="utf-8")
        second.write_text("onset\tduration\tHED\tevent_code\n2\tn/a\tCue\t1\n", encoding="utf-8")
        (root / "task-rest_events.json").write_text("{}", encoding="utf-8")
        study = self.app.study
        data = study.prepare(inputs=[Input("events", "eeg_bids_r11", str(root), "bids_events", "synthetic")])
        events = data.tables["events"]
        self.assertEqual([row["bids_run"] for row in events.rows], ["01", "02"])
        self.assertEqual([row["bids_acquisition"] for row in events.rows], ["high", "high"])
        self.assertEqual([row["onset"] for row in events.rows], [-0.1, 2.0])
        self.assertEqual([row["event_code"] for row in events.rows], ["01", "1"])
        self.assertIn("task-rest_events.json", events.provenance["event_sidecars_sha256"])
        selected = study.select(data, require_types=["eeg_events"], filters=[Filter("events", "HED", "=", "Cue")])
        output = study.save(selected, self.root / "trials", matching_rows=True)
        with (output / "events.csv").open(newline="", encoding="utf-8") as stream:
            row, = csv.DictReader(stream)
        self.assertEqual((row["bids_run"], row["event_code"], row["duration"]), ("02", "1", ""))
