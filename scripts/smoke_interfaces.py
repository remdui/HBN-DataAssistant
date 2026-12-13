"""Exercise the installed CLI and public Python API with the offline sample."""

import csv
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from hbn_dataassistant.api import Application, Filter, Input

ROOT = Path(__file__).resolve().parents[1]
PARTICIPANT = "NDARBB456DEF"


def main():
    with TemporaryDirectory(prefix="hbn smoke ") as directory:
        root = Path(directory)
        app = Application(runtime_dir=root / "python-state", data_dir=root / "python-data")
        source = Input(
            name="demo", record_id="loris",
            path=str(ROOT / "examples/synthetic_measurements.csv"),
            kind="table", version="example", id_column="SubjectID",
            missing_codes=("-999",),
        )
        data = app.study.prepare(inputs=[source], preprocessing=[
            {"operation": "numeric_columns", "input": "demo", "columns": ["Age", "Score"]},
        ])
        selection = app.study.select(data, filters=[
            Filter("demo", "Age", ">=", 8), Filter("demo", "Score", "present"),
        ])
        frame = app.study.analysis_table(selection, name="demo").to_pandas()
        assert selection.participant_ids == (PARTICIPANT,)
        assert len(frame) == 1
        assert frame["Age"].iloc[0] == 9
        assert frame["Score"].iloc[0] == 107
        print("Python API: passed", flush=True)

        executable = shutil.which("hbn")
        assert executable is not None, "Installed hbn entry point missing"
        subprocess.run([executable, "--version"], cwd=root, check=True, timeout=30)
        subprocess.run([sys.executable, "-m", "hbn_dataassistant", "--version"],
                       cwd=root, check=True, timeout=30)
        destination = root / "cli-output"
        subprocess.run([
            executable, "--runtime-dir", str(root / "cli-state"),
            "--data-dir", str(root / "cli-data"), "workspace", "run",
            str(ROOT / "examples/study.json"), "--authorized", "--output", str(destination),
        ], cwd=root, check=True, timeout=120)
        with (destination / "measurements.csv").open(newline="", encoding="utf-8") as stream:
            rows = list(csv.DictReader(stream))
        assert len(rows) == 1, rows
        assert rows[0]["participant_id"] == PARTICIPANT
        assert rows[0]["demo.Age"] == "9"
        assert rows[0]["demo.Score"] == "107"
        assert (destination / "provenance.json").is_file()
        print("CLI: passed", flush=True)


if __name__ == "__main__":
    main()
