"""Verify that model exports keep repeated HBN observations together."""

import csv
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from hbn_dataassistant.api import Application, Input
from hbn_dataassistant.cli import main
from hbn_dataassistant.research.partitions import participant_split
from hbn_dataassistant.research.tables import Table


IDS = tuple(f"NDARAB{number:03}DEF" for number in range(12))


class ModelSplitTest(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.app = Application(runtime_dir=self.root / "state")
        study = self.app.study
        sites = self.root / "sites.csv"
        sites.write_text(
            "ID,Site\n" + "".join(f"{pid},{'RU' if pid in IDS[:3] else 'CBIC'}\n" for pid in IDS),
            encoding="utf-8",
        )
        assessments = self.root / "visits.csv"
        assessments.write_text(
            "ID,Visit,Score\n" + "".join(
                f"{pid},1,2\n{pid},2,3\n" for pid in IDS[1:]
            ),
            encoding="utf-8",
        )
        imaging = self.root / "imaging"
        for session in (1, 2):
            file = imaging / f"sub-{IDS[0]}/ses-{session}/anat/sub-{IDS[0]}_ses-{session}_T1w.nii.gz"
            file.parent.mkdir(parents=True)
            file.write_bytes(b"synthetic MRI")
        inputs = (
            Input("sites", "loris", str(sites), "table", "synthetic", "ID"),
            Input("visits", "loris", str(assessments), "table", "synthetic", "ID"),
            Input("mri", "rbc_bids", str(imaging), "files", "synthetic"),
        )
        for item in inputs:
            self.app.workspace.register(item)
        self.data = study.prepare()
        self.selection = study.select(self.data)

    def test_seeded_split_is_independent_of_input_order(self):
        tables = self.data.tables
        settings = {"seed": 71, "tune_percent": 20, "test_percent": 25}
        split, details = participant_split(tables, IDS, settings)
        self.assertEqual(split, participant_split(tables, IDS[::-1], settings)[0])
        self.assertEqual(details["counts"], {"train": 7, "tune": 2, "test": 3})
        self.assertEqual(set.union(*split.values()), set(IDS))
        self.assertFalse(split["train"] & split["test"] or split["train"] & split["tune"])
        self.assertFalse(split["test"] & split["tune"])
        with self.assertRaisesRegex(ValueError, "selection is too small"):
            participant_split(tables, IDS[:2], {})

    def test_holdout_requires_a_single_known_group_for_every_participant(self):
        holdout = {"input": "sites", "column": "Site", "value": "RU"}
        settings = {"holdout": holdout}
        rows = [
            {"participant_id": IDS[0], "Site": "RU"},
            {"participant_id": IDS[0], "Site": "CBIC"},
            {"participant_id": IDS[1], "Site": ""},
        ]
        tables = {"sites": Table(("participant_id", "Site"), tuple(rows))}
        with self.assertRaisesRegex(ValueError, "missing group values for 2.*conflicting group values for 1"):
            participant_split(tables, IDS[:3], settings)
        with self.assertRaisesRegex(ValueError, "determines the test size"):
            participant_split(self.data.tables, IDS, {**settings, "test_percent": 30})
        with self.assertRaisesRegex(ValueError, "no participants"):
            participant_split(self.data.tables, IDS, {"holdout": {**holdout, "value": "SI"}})

    def test_api_preview_and_saved_zip_keep_holdout_people_and_all_their_records(self):
        options = {
            "container": "zip",
            "columns": {"sites": []},
            "model_split": {"tune_percent": 20, "holdout": {"input": "sites", "column": "Site", "value": "RU"}},
        }
        study = self.app.study
        plan = study.save_plan(self.selection, self.root / "study.json", **options)
        reviewed, estimate = study.preview_plan(plan)
        self.assertEqual(estimate["model_split"]["counts"], {"train": 7, "tune": 2, "test": 3})
        output = Path(study.run_plan(reviewed, authorized=True)["export"])
        with ZipFile(output) as package:
            assignments = package.read("participant_splits.tsv")
            rows = list(csv.DictReader(StringIO(assignments.decode()), delimiter="\t"))
            self.assertEqual({row["participant_id"] for row in rows if row["split"] == "test"}, set(IDS[:3]))
            coverage = {
                (row["split"], row["input"]): row for row in
                csv.DictReader(StringIO(package.read("split_coverage.tsv").decode()), delimiter="\t")
            }
            self.assertEqual(coverage[("test", "visits")]["records"], "4")
            self.assertEqual(coverage[("test", "visits")]["participants_without_data"], "1")
            self.assertEqual(coverage[("test", "mri")]["records"], "2")
            self.assertEqual(package.read("sites.csv").splitlines()[0], b"participant_id")
            self.assertEqual(json.loads(package.read("provenance.json"))["model_split"], estimate["model_split"])
        another = study.save(self.selection, self.root / "another.zip", **options)
        with ZipFile(another) as package:
            self.assertEqual(package.read("participant_splits.tsv"), assignments)

    def test_cli_preview_can_enable_a_split_with_just_the_holdout_flag(self):
        stdout, stderr = StringIO(), StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            status = main([
                "--runtime-dir", str(self.app.runtime_dir), "workspace", "export",
                str(self.root / "preview"), "--dry-run", "--holdout", "sites", "Site", "RU",
            ])
        self.assertEqual(status, 0, stderr.getvalue())
        self.assertEqual(json.loads(stdout.getvalue())["model_split"]["counts"]["test"], 3)
        self.assertFalse((self.root / "preview").exists())

    def test_reuse_keeps_assignments_for_a_subset_and_pins_saved_file(self):
        study = self.app.study
        earlier = study.save(self.selection, self.root / "whole", model_split={}, copy_files=False)
        assignments = earlier / "participant_splits.tsv"
        with assignments.open(newline="") as stream:
            whole = {row["participant_id"]: row["split"] for row in csv.DictReader(stream, delimiter="\t")}
        subset = study.select(self.data, pinned_participants=IDS[:4])
        options = {"assignment_file": str(assignments)}
        plan = study.save_plan(subset, self.root / "subset.json", model_split=options, copy_files=False)
        config = json.loads(plan.read_text())
        self.assertIn("assignment_sha256", config["export"]["model_split"])
        config["export"]["model_split"]["assignment_file"] = "whole/participant_splits.tsv"
        plan.write_text(json.dumps(config), encoding="utf-8")
        result = study.run_file(plan, authorized=True)
        with (Path(result["export"]) / "participant_splits.tsv").open(newline="") as stream:
            observed = {row["participant_id"]: row["split"] for row in csv.DictReader(stream, delimiter="\t")}
        self.assertEqual(observed, {pid: whole[pid] for pid in IDS[:4]})
        assignments.write_text(f"participant_id\tsplit\n{IDS[0]}\ttest\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "changed since it was reviewed"):
            study.preview_plan(plan, self.root / "changed")
        with self.assertRaisesRegex(ValueError, "missing 3 participants"):
            study.estimate_export(subset, self.root / "missing", model_split=options)
        with assignments.open("a", encoding="utf-8") as stream:
            stream.write(f"{IDS[0]}\ttrain\n")
        with self.assertRaisesRegex(ValueError, "participant repeated"):
            study.estimate_export(subset, self.root / "ambiguous", model_split=options)
