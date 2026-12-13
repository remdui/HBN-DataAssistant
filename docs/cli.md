# Command-line guide

From the project folder, install with `python -m pip install .`. Run `hbn --help` in that Python environment. You can also use `python -m hbn_dataassistant` in place of `hbn`.

## Run a first study

This runs the included synthetic study. Choose a new destination whenever you rerun it.

```sh
hbn workspace estimate examples/study.json
hbn workspace run examples/study.json --authorized --output data/cli-example
```

Open `data/cli-example/measurements.csv`. The [plan](../examples/study.json) contains the input table, two filters, and output settings. You can also open it in the desktop app.

## Find and download data

```sh
hbn catalog list --query EEG
hbn catalog fields metadata_r11_1
hbn fields find WISC_FSIQ
hbn workspace download metadata_r11_1 data/demographics --table --dry-run
```

After reviewing the size and source terms, replace `--dry-run` with `--authorized --register` to download and add the table to the workspace. Collections can use `--cohort COHORT.json` to limit the download. [Access and credentials](data.md#access)

For all files listed directly in a DataLad repository, use `--full-collection --repository-files-only --dry-run`. Linked datasets have separate download locations.

To start with participants who have MRI and EEG, save a cohort and review the files for a particular release.

```sh
hbn archive select --modality MRI --modality EEG --save cohort.json
hbn archive plan cohort.json eeg_bids_r11
```

## Build a study from your inputs

| Task | Command |
| --- | --- |
| Choose participants before downloading | `hbn archive select --help` |
| Plan files for a saved cohort | `hbn archive plan --help` |
| Register an approved HBN table | `hbn workspace add --help` |
| Filter downloaded or imported data | `hbn workspace select --help` |
| Preview or save a dataset | `hbn workspace export --help` |
| Keep the workflow for later | `hbn workspace save-plan --help` |

After registering the public demographics table, make a small export.

```sh
hbn workspace export data/demographics-study --input metadata_r11_1 --table-format tsv
```

Use `workspace list` to check input names. `--column INPUT COLUMN` selects fields and `--filter INPUT COLUMN OPERATOR VALUE` selects participants. Quote shell operators such as `'>='`. For `present` or `missing`, use an empty value. Use `--matching-rows` to keep only matching rows in filtered assessment tables.

Set `"temporary": true` on a download in a [study plan](../hbn_dataassistant/schemas/study_plan.schema.json) to discard the input files after use.

Use `hbn workspace participant-case PARTICIPANT_ID --output case.zip` to save a single participant’s tables and file inventory.

## Workspace settings

`hbn settings show` displays the workspace. Use `hbn settings set --data-dir PATH` to choose another data drive. For one command, put `--runtime-dir` or `--data-dir` before the command group.

See [examples](../examples/README.md) for more workflows or the [maintainer guide](maintenance.md) for developer mode.
