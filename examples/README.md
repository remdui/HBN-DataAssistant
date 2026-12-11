# Try a small study

## Desktop

1. In **Participants**, choose **Add filter → Participant field**. Select **Participant availability and basic demographics** and load the fields. Choose a field and comparison, then find participants.
2. Keep a few selected participants and choose the same demographics table to download. The app adds the table to the study.
3. In **Dataset builder → Filters**, load the table. Use **Export** to choose columns and save the filtered result.

## Command line

Run the study plan from the project folder.

The [synthetic sample](synthetic_measurements.csv) has three made-up participants. The scripted plan selects the participant aged 8 or older with an observed score.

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

## Temporary study downloads

Add `"temporary": true` to a download in your study plan. Its destination is a logical input path inside the plan. The app creates a temporary folder on that same volume when the study runs.

```json
{
  "downloads": [
    {"record_id": "metadata_r11_1", "destination": "scratch/metadata", "table_only": true, "temporary": true}
  ],
  "inputs": [
    {"name": "demographics", "record_id": "metadata_r11_1", "path": "scratch/metadata/Metadata_R11.1.csv", "kind": "table", "version": "11.1", "id_column": "Identifier"}
  ],
  "export": {"destination": "data/demographics-example", "copy_files": false}
}
```

Save the plan as `study.json`, then use `hbn workspace estimate study.json --probe-sizes`. The app shows estimated peak use for each destination volume. It calculates the final table size once the input has been read. After checking the source terms, run `hbn workspace run study.json --authorized`.
