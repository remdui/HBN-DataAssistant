"""Check that the CLI and public Python API can share one workspace and study plan."""

from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from io import StringIO
import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from hbn_dataassistant.api import Application, Input, StudyPlan
from hbn_dataassistant.cli import main
from hbn_dataassistant.providers.nitrc import SessionStatus


class SharedInterfacesTest(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(TemporaryDirectory())
        self.root = Path(root).resolve()
        self.runtime = self.root / "state"
        self.data = self.root / "data"
        self.app = Application(runtime_dir=self.runtime, data_dir=self.data)
        self.table = self.root / "scores.csv"
        self.table.write_text("ID,Score\nNDARAA123ABC,10\nNDARBB456DEF,2\n", encoding="utf-8")
        self.app.workspace.register(Input("scores", "loris", str(self.table), "table", "synthetic", "ID"))

    def cli(self, *args, status=0):
        stdout, stderr = StringIO(), StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            result = main([
                "--runtime-dir", str(self.runtime), "--data-dir", str(self.data), *map(str, args),
            ])
        self.assertEqual(result, status, stderr.getvalue())
        return stdout.getvalue().strip()

    def test_numeric_plan_written_in_cli_replays_in_python_and_remembers_output(self):
        profile = self.app.fields.describe("scores", "Score")
        self.assertEqual(profile.bounds, (2, 10))
        report = json.loads(self.cli("fields", "show", "scores", "Score"))
        self.assertEqual(report["bounds"], [2, 10])
        config = self.root / "scores-plan.json"
        self.cli("workspace", "save-plan", config, "--numeric", "scores", "Score",
                 "--filter", "scores", "Score", ">=", "5")
        specification = json.loads(config.read_text(encoding="utf-8"))
        self.assertEqual(specification["preprocessing"], [
            {"operation": "numeric_columns", "input": "scores", "columns": ["Score"]},
        ])
        destination = self.root / "checked-output"
        plan, estimate = self.app.study.preview_plan(specification, destination, base_dir=self.root)
        self.assertIsInstance(plan, StudyPlan)
        self.assertEqual(estimate["participants"], 1)
        self.app.study.run_plan(plan, authorized=True)
        with (destination / "scores.csv").open(newline="", encoding="utf-8") as stream:
            self.assertEqual(next(csv.DictReader(stream))["Score"], "10.0")
        self.assertIn(str(destination), json.loads(self.cli("workspace", "datasets")))
        self.cli("workspace", "delete-dataset", destination, "--yes")
        self.assertFalse(destination.exists())
        self.assertTrue(self.table.is_file())

    def test_developer_mode_uses_the_same_maintenance_adapter(self):
        with self.assertRaises(PermissionError):
            self.app.maintenance
        self.cli("archive", "stage-release", self.root / "candidate", status=2)
        with patch("hbn_dataassistant.participant_archive.release.stage_public_release",
                   return_value={"sources": 1}) as stage:
            dev = Application(runtime_dir=self.runtime, data_dir=self.data, developer_mode=True)
            self.assertEqual(dev.maintenance.stage_release(self.root / "python-candidate"), {"sources": 1})
            result = self.cli("--developer-mode", "archive", "stage-release", self.root / "cli-candidate",
                              "--target", "eeg_bids_r11")
        self.assertEqual(json.loads(result), {"sources": 1})
        self.assertEqual(stage.call_args.kwargs["targets"], ["eeg_bids_r11"])

    def test_release_and_field_search_use_the_same_catalog(self):
        python = self.app.catalog.search(release="11.0", data_types=["bids_eeg"])
        cli = json.loads(self.cli("catalog", "list", "--release", "11", "--data-type", "bids_eeg", "--json"))
        self.assertTrue(python)
        self.assertEqual(cli, python)
        self.assertEqual(json.loads(self.cli("fields", "find", "WISC_FSIQ"))[0]["state"],
                         "LORIS export needed")

    def test_browser_verification_is_distinct_from_a_provider_outage(self):
        state = SessionStatus("unavailable", remembered=True, browser_required=True)
        with patch("hbn_dataassistant.providers.nitrc.NitrcSession.restore",
                   autospec=True, side_effect=lambda session: self._set_session_status(session, state)):
            report = json.loads(self.cli("access", "status", "--restore", "nitrc_mri_r11"))
        self.assertEqual(report["resources"][0]["reason"], "nitrc_browser_verification_required")
        self.assertTrue(report["nitrc_links"]["sign_in"].startswith("https://"))

    def test_restricted_visibility_preferences_are_independent(self):
        nitrc = "nitrc_mri_r11"
        loris = "assessment_wechsler_intelligence_scale_for_children_5_child"
        public = "metadata_r11_1"

        def visible():
            return {record["id"] for record in self.app.browse_resources()}

        self.assertTrue({nitrc, loris, public} <= visible())
        self.app.apply_settings(replace(self.app.settings, show_unavailable_loris=False))
        self.assertNotIn(loris, visible())
        self.assertIn(nitrc, visible())
        self.app.apply_settings(replace(self.app.settings, show_unavailable_nitrc=False))
        self.assertNotIn(nitrc, visible())
        self.assertIn(public, visible())
        self.app.workspace.register(Input("wisc", loris, str(self.table), "table", "synthetic", "ID"))
        self.assertIn(loris, visible())
        self.app.nitrc.status = SessionStatus("project_confirmed")
        self.assertIn(nitrc, visible())
        stored = Application(runtime_dir=self.runtime).settings
        self.assertFalse(stored.show_unavailable_loris)
        self.assertFalse(stored.show_unavailable_nitrc)

    def test_bundled_acquisition_coverage_is_available_offline(self):
        with patch("hbn_dataassistant.providers.http.HTTPClient.get", side_effect=AssertionError("network")):
            report = self.app.archive.initialize()
            counts = self.app.archive.measurement_coverage()
            self.assertGreater(report["participants"], 6000)
            for name in ("t1w", "t2w", "bold", "dwi", "fmap", "mti"):
                with self.subTest(measurement=name):
                    self.assertGreater(counts[name]["reported_only"], 0)
                    reported = self.app.archive.select(require=(name,))
                    observed = self.app.archive.select(require=(name,), include_reported=False)
                    self.assertEqual(observed.count(), counts[name]["observed"])
                    self.assertEqual(reported.count(), counts[name]["observed"] + counts[name]["reported_only"])

    @staticmethod
    def _set_session_status(session, status):
        session.status = status
        return status
