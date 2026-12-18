# Command-line guide

Use Python 3.11 or later. Either download the wheel from [GitHub Releases](https://github.com/remdui/HBN-DataAssistant/releases) and install that file with `python -m pip install "path/to/downloaded.whl"`, or run `python -m pip install .` from the extracted source folder. Use a virtual environment for either installation.

Run `hbn --help` in the same environment. You can also use `python -m hbn_dataassistant` in place of `hbn`. From the extracted source folder, `python main.py` accepts the same CLI commands and can install the core dependencies in a virtual environment.

## Run a first study

Run the commands below from the extracted source folder or a checkout. For a wheel install, get the `examples/` folder from the source archive for the same release. Use the same new output path for the estimate and the run.

```sh
hbn workspace estimate examples/study.json --output data/cli-example
hbn workspace run examples/study.json --authorized --output data/cli-example
```

Open `data/cli-example/measurements.csv`. The [plan](../examples/study.json) selects one participant aged 8 or older with a recorded score. You can open the same plan in the desktop app. The example uses synthetic data and runs offline after installation.

## Find and download data

```sh
hbn catalog list --query EEG
hbn catalog fields metadata_r11_1
hbn fields find WISC_FSIQ
hbn workspace download metadata_r11_1 data/demographics --table --dry-run
```

After reviewing the size and source terms, replace `--dry-run` with `--authorized --register` to download and add the table to the workspace. Collections can use `--cohort COHORT.json` to limit the download. [Access and credentials](data.md#access)

For all files listed directly in a DataLad repository, use `--full-collection --repository-files-only --dry-run`. Linked datasets have separate download locations. Files that require a DataLad transfer need DataLad, Git, and git-annex on your PATH.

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

Set `"temporary": true` on a download in a [study plan](../hbn_dataassistant/schemas/study_plan.schema.json) to discard the input files after use. Give the download a new destination and define its study inputs in the plan.

Use `hbn workspace participant-case PARTICIPANT_ID --output case.zip` to save a single participant’s tables and file inventory.

## Workspace settings

`hbn settings show` displays the workspace. Use `hbn settings set --data-dir PATH` to choose another data drive. For one command, put `--runtime-dir` or `--data-dir` before the command group. Run `hbn gui` with the same environment and settings to open the same workspace after installing the `gui` extra.

See [examples](../examples/README.md) for more workflows or the [maintainer guide](maintenance.md) for developer mode.
