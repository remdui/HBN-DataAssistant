# Command-line guide

Install the package in your Python environment with `python -m pip install .`. Use `hbn` in that environment, or replace it with `python main.py` from the checkout. Run `hbn --version` to see the software version.

Run `hbn settings show` to check the workspace. Its defaults match the desktop app. Set a permanent data folder with `hbn settings set --data-dir /work/hbn`, or pass `--runtime-dir` and `--data-dir` before a command to use another workspace for that run.

Use `hbn settings set --no-show-unavailable-loris --no-show-unavailable-nitrc` to hide the two restricted groups until access is available. Use `catalog list --all-access` for a one-off search across all entries.

## Find data and inspect fields

```sh
hbn catalog list --query EEG --release 11
hbn catalog list --data-type t1w --observed --json
hbn catalog show metadata_r11_1
hbn catalog references metadata_r11_1
hbn catalog fields metadata_r11_1
hbn fields find WISC_FSIQ
hbn fields show public:metadata_r11_1 Sex --load-public
```

`catalog types` lists measurement keys. `catalog releases` and `catalog sources` list the release notes and provider references. `--observed` narrows the results to resources with participant evidence in the installed archive. `fields find` includes documented clinical fields and identifies which ones require an approved LORIS export. Use the returned `source` and original column names when writing filters. `fields load RESOURCE` caches a supported public table without starting a study.

## Select participants and review files

```sh
hbn archive select --modality MRI --modality EEG \
  --filter public:metadata_r11_1 Age '>=' 10 --save cohort.json
hbn archive plan cohort.json metadata_r11_1 rbc_freesurfer \
  --features-only rbc_freesurfer --probe-sizes
hbn archive export participants.tsv --cohort cohort.json --measurements --reported-measurements --datasets
```

Use `--require-type t1w` for a specific measurement and `--require-resource RESOURCE_ID` for evidence from one catalog resource. Add `--check-listings` to check the selected public sources missing from the offline archive. Use `archive show PARTICIPANT_ID` to inspect evidence for one participant, or `archive status` for source coverage. Include `--ids` on a selection when you need individual IDs in the result. For a presence filter, pass `present ''` or `missing ''` as the operator and its empty value.

Availability filters include acquisitions reported in HBN metadata by default. To require observed files or rows, use `archive select --observed-only`. The table export can include separate columns for observed and HBN-reported measurements. A blank is the default when the corresponding evidence is unavailable.

```sh
hbn workspace download eeg_bids_r11 work/eeg --full-collection --dry-run
hbn workspace download metadata_r11_1 work/demographics --authorized --register
```

Use `--cohort cohort.json` instead of `--full-collection` to select one cohort’s files. A direct shared table is downloaded as published. `--register` adds it to the study when its participant format can be recognized. For a native MRI or EEG release, use a saved NITRC session or supply the credential environment variables described in the [Python guide](python-api.md#review-a-download-and-use-it-in-a-study). Use `hbn access status --restore` to check a saved session and `hbn access sign-in --remember` to store a session from environment credentials. Without `--remember`, that sign-in is just a check in the current process.

## Build and repeat a study

Run the following from the project folder to try the workflow on the included synthetic table.

```sh
hbn workspace add example loris examples/synthetic_measurements.csv \
  --kind table --version synthetic --id-column SubjectID --authorized
hbn workspace select --input example
hbn workspace save-plan example-study.json --input example --table-format tsv
hbn workspace estimate example-study.json --output results
hbn workspace run example-study.json --output results --authorized
```

Use `workspace export DESTINATION` for a one-off export, and add `--dry-run` to see size and coverage. Export and save-plan share options for output columns (`--column INPUT COLUMN`), table format, copies, ZIP packaging, and matching assessment rows. Use `--join-key INPUT COLUMN` for explicit observation keys and `--numeric INPUT COLUMN` to prepare numeric measurements. Repeat those options to select several fields. Run `workspace export --help` for the complete list.

Use `workspace add` or `workspace edit-table` with `--encoding windows-1252 --delimiter semicolon` for a table saved that way. Set either option to `auto` to use the default. Use `--prepare preparation.json` with `select`, `export`, or `save-plan` to run a list of preparation steps before filtering. The [synthetic workflow](../examples/README.md#prepare-a-coded-assessment) includes a sample preparation file. If you also use `--numeric`, those conversions run after the steps in the file.

Use `--table-format parquet` for columnar tables. Install the `parquet` extra to enable this writer.

To keep one row per trial, scan, or assessment, designate its table as the primary table and attach the information each row needs. Names here refer to registered inputs and their actual headers.

```sh
hbn workspace export output/trials --input trials --input demographics --input quality \
  --primary-table trials --attach-by-participant demographics \
  --attach-key quality Session ScanSession --attach-key quality Run ScanRun \
  --tables-only --table-format tsv --dry-run
```

The preview reports matching rows for each attachment. Remove `--dry-run` to write the dataset with `join_coverage.tsv`. An attachment must have at most one matching row per key. Rows without a match stay in the output with blank attachment fields. Use the same flags with `workspace save-plan` to save this layout.

For a model dataset, add `--model-split --tune-percent 10 --test-percent 20 --split-seed 42` to an export or saved plan. This assigns whole participants to training, tuning, and test sets. For a group holdout, use `--holdout imaging_metadata AcquisitionSite RU` in place of `--test-percent 20`, using your input name, source column, and recorded value. The tuning percentage then applies to those outside the held-out group. Use `--dry-run` to check the counts before exporting.

Use `--reuse-split earlier-export/participant_splits.tsv` when exporting different measurements for the same people or a subset. Every selected participant needs an assignment in that file.

Use `workspace list` for registered inputs and `workspace edit-table` to change the ID column, version, or missing codes. `workspace remove NAME` unregisters an input. Use `workspace datasets` to list recorded downloads and exports. To remove an app-created dataset, use `workspace delete-dataset PATH --yes`.

## Maintain a release

Use `hbn --developer-mode` before catalog or archive maintenance commands. The desktop equivalent is `hbn gui --developer-mode`. Start with [the release workflow in Contributing](../CONTRIBUTING.md#maintain-the-participant-archive), which covers source checks, bounded inspections, release review, and rebuilding the shipped archive. Normal researchers receive the reviewed bundle through application releases.
