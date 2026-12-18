import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from hbn_dataassistant import bootstrap

ROOT = Path(__file__).resolve().parents[1]


class BootstrapTests(unittest.TestCase):
    def test_requirements_separate_gui(self):
        self.assertTrue(any("jsonschema" in r for r in bootstrap.requirements(ROOT, False)))
        self.assertFalse(any("PySide" in r for r in bootstrap.requirements(ROOT, False)))
        self.assertTrue(any("PySide" in r for r in bootstrap.requirements(ROOT, True)))

    @patch.object(bootstrap, "missing_requirements", return_value=[])
    @patch.object(bootstrap, "probe", return_value=True)
    @patch.object(bootstrap.subprocess, "call")
    def test_ready_does_not_install(self, call, probe, missing):
        self.assertIsNone(bootstrap.ensure(ROOT, gui=False, no_install=False, argv=[]))
        call.assert_not_called()

    @patch.object(bootstrap, "missing_requirements", return_value=["missing"])
    @patch.object(bootstrap.subprocess, "run")
    def test_no_install_blocks(self, run, missing):
        with self.assertRaises(bootstrap.BootstrapError):
            bootstrap.ensure(ROOT, gui=True, no_install=True, argv=[])
        run.assert_not_called()

    @patch.object(bootstrap, "missing_requirements", return_value=["missing"])
    @patch.object(bootstrap, "in_venv", return_value=False)
    @patch.object(bootstrap, "venv_python")
    @patch.object(bootstrap.subprocess, "call", return_value=7)
    @patch.object(bootstrap.subprocess, "run")
    def test_reuses_project_venv(self, run, call, venv, in_venv, missing):
        venv.return_value = Path(sys.executable)
        self.assertEqual(bootstrap.ensure(ROOT, gui=False, no_install=False, argv=["validate"]), 7)
        run.assert_not_called()
        self.assertEqual(call.call_args.args[0], [sys.executable, str(ROOT / "main.py"), "validate"])

    @patch.object(bootstrap, "missing_requirements", return_value=["missing"])
    @patch.object(bootstrap, "in_venv", return_value=True)
    @patch.object(bootstrap.subprocess, "call", return_value=0)
    @patch.object(bootstrap.subprocess, "run")
    def test_install_uses_active_interpreter(self, run, call, in_venv, missing):
        self.assertEqual(bootstrap.ensure(ROOT, gui=False, no_install=False, argv=["validate"]), 0)
        self.assertEqual(run.call_args.args[0][:4], [sys.executable, "-m", "pip", "install"])
        self.assertIn("--no-install", call.call_args.args[0])


class CLITests(unittest.TestCase):
    def invoke(self, *args):
        with tempfile.TemporaryDirectory() as config:
            return subprocess.run([sys.executable, str(ROOT / "main.py"), "--no-install", *args],
                                  cwd=config, env={**os.environ, "HBN_CONFIG_DIR": config},
                                  capture_output=True, text=True, timeout=30)

    def test_validate(self):
        result = self.invoke("validate")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["records"], 455)

    def test_validate_with_relocated_catalog_settings(self):
        with tempfile.TemporaryDirectory() as folder:
            runtime = Path(folder).resolve()
            data_dir = runtime / "research"
            (runtime / "settings.json").write_text(json.dumps({
                "catalog_dir": str(runtime / "old" / "HBN-DataAssistant" / "catalog"),
                "data_dir": str(data_dir),
                "theme": "dark",
            }), encoding="utf-8")
            result = self.invoke("--runtime-dir", str(runtime), "validate")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)["records"], 455)

    def test_query(self):
        result = self.invoke("catalog", "show", "metadata_r11_1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["record"]["id"], "metadata_r11_1")

    def test_maintenance_requires_developer_mode(self):
        for command in (("catalog", "check"), ("archive", "rebuild")):
            with self.subTest(command=command):
                result = self.invoke(*command)
                self.assertEqual(result.returncode, 2)
                self.assertIn("--developer-mode", result.stderr)

    def test_error_exit(self):
        result = self.invoke("catalog", "show", "absent")
        self.assertNotEqual(result.returncode, 0)

    def test_runtime_flag_overrides_environment(self):
        with tempfile.TemporaryDirectory() as folder:
            runtime = Path(folder) / 'runtime'
            result = self.invoke('--runtime-dir', str(runtime), 'settings', 'show')
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(Path(json.loads(result.stdout)['runtime_dir']), runtime.resolve())

    def test_participant_status_summary(self):
        result = self.invoke('participants', 'status', '--summary')
        self.assertEqual(result.returncode, 0, result.stderr)
        for row in json.loads(result.stdout):
            self.assertIn('coverage_counts', row)
            self.assertNotIn('coverage', row)

    def test_api_does_not_import_qt(self):
        result = subprocess.run([sys.executable, "-c", "import sys; from hbn_dataassistant.api import Catalog; assert not any(n.startswith('PySide6') for n in sys.modules)"], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
