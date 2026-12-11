# Try a small study

The [sample table](synthetic_measurements.csv) has three made-up participants. Keep anyone aged 8 or older who has a score. The table uses `-999` for a missing score, so only the 9-year-old should appear in the export.

## Desktop

1. Open **Dataset builder → Data → Add local data**. Pick **Full phenotypic assessments** as the catalog resource. Name the input `demo` and enter `example` for the version. Choose **Participant table (CSV / TSV)** and open `examples/synthetic_measurements.csv`.
2. Choose `SubjectID` as the participant ID column and enter `-999` in **Missing value codes**. Confirm and add the sample.
3. In **Filters**, click **Load selected data**. Add the conditions `Age >= 8` and `Score present`. Apply the filters and export to a new folder.

## Command line

Run the study plan from the project folder.

```sh
python main.py workspace run examples/study.json --authorized
```

The [plan](study.json) lists the input, the two filters, and the output folder. Paths in the plan are relative to the plan file. Open `data/example-study/measurements.csv` to see the result.

This command previews a public metadata download without transferring files.

```sh
python main.py workspace download nemar_r6_participants data/eeg-metadata --table --dry-run
```

## Python and R

After installing the package with `python -m pip install .`, run `python examples/run_study.py` from the project folder. It uses the library to do the same analysis and writes to `data/python-example`.

The [R example](../integrations/R/README.md) runs the JSON plan and reads the exported CSV. If you already ran the plan from the command line, change its export folder before running it again. Each export needs a new folder.

## Native MRI from the command line or Python

For this example, replace `NDARAA123ABC` with a participant ID from `hbn workspace list-release nitrc_mri_r11 --ids`. The first download command previews the size. To download, run it again with `--authorized` in place of `--dry-run` once you’ve checked the use terms.

```sh
hbn workspace download nitrc_mri_r11 data/mri-r11 --participant NDARAA123ABC --dry-run
hbn workspace download nitrc_mri_r11 data/mri-r11 --participant NDARAA123ABC --authorized
```

Python can reuse that download in the same folder. Keep the `.hbn-download.json` receipt with the archive so the app can verify the file and skip the transfer.

```python
from hbn_dataassistant.api import Application, Input

study = Application().study
release = "nitrc_mri_r11"
folder = "data/mri-r11"
plan = study.plan_download(release, participant_ids=["NDARAA123ABC"])
study.transfer(plan, folder, authorized=True)
data = study.prepare(inputs=[Input("native_mri", release, folder, "files", plan.version)])
selection = study.select(data, require_types=["t1w"])
study.save(selection, "data/mri-dataset")
```

Choose a participant with T1-weighted MRI if you use the `t1w` requirement. You can also omit that requirement to include participants with any MRI archive in the input.
