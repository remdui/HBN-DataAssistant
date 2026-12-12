# Use HBN-DataAssistant from R

Install HBN-DataAssistant with `python -m pip install .` from the project folder. In R, install `reticulate` with `install.packages("reticulate")`.

Start a fresh R session in the project folder and run the [example study](../../examples/README.md).

```r
source("integrations/R/hbn.R")
app <- hbn_connect(python = normalizePath(".venv/bin/python"))
result <- hbn_run(app, "examples/study.json", authorized = TRUE)
read.csv(file.path(result$export, "measurements.csv"))
```

Use the Python executable from the environment where you installed the package. On Windows, a project environment usually uses `.venv/Scripts/python.exe`. If you already ran the study from the command line, change the output folder in `examples/study.json` first.

For TSV, set `"table_format": "tsv"` in the plan's `export` and use `read.delim()`. Set `"container": "zip"` with a `.zip` destination to write one archive. Extract it before opening relative recording paths. Keep IDs and source codes with leading zeros as text when reading tables.

Use `hbn_catalog(app, "EEG")` to look up resources. You can preview a public download with `hbn_download(app, "nemar_r6_participants", table_only = TRUE)`.

## Prepare an assessment table from R

This example uses the included synthetic file. It keeps the original score and marks the synthetic missing code only in a new column.

```r
hbn_register_table(app, "example", "loris", "examples/synthetic_measurements.csv",
                   "synthetic", "SubjectID", authorized = TRUE)
steps <- list(
  list(operation = "recode_values", input = "example", column = "Score",
       output = "Score_clean", mapping = list("-999" = NULL), unmapped = "keep"),
  list(operation = "numeric_columns", input = "example", columns = list("Score_clean"))
)
prepared <- hbn_prepare(app, names = "example", preprocessing = steps)
selected <- hbn_select_study(app, prepared, filters = list(
  list(source = "example", column = "Score_clean", operator = "present", value = "")
))
folder <- hbn_save_study(app, selected, "data/r-prepared-study", matching_rows = TRUE)
read.csv(file.path(folder, "example.csv"))
```

For a file saved with a different locale, supply `encoding` and `delimiter` when registering. Pass `table_format = "parquet"` to export Parquet if the Python environment has the `parquet` extra. Read that output in R with `arrow::read_parquet()`.

## Work with a data frame

Use `hbn_data_frame(app, selected, name = "example", matching_rows = TRUE)` to read the selected rows without saving a dataset. It uses `jsonlite` to retain original column names and text codes, including leading zeros. Large integers that R cannot represent safely are read as character values.

With several loaded tables, keep the rows from one table and attach the context each row needs. Here, demographics match by participant ID and quality ratings also match by session.

```r
join <- list(anchor = "trials", keys = list(
  demographics = list(),
  quality = list(Session = "ScanSession")
))
frame <- hbn_data_frame(app, selected, anchor_join = join)
attr(frame, "hbn_provenance")$join_coverage
```

Pass the same `anchor_join` to `hbn_save_study()` to write a dataset with match counts and source provenance.

## Find participants and save a table

The participant archive can find a cohort before you download recordings. This example looks for T1-weighted MRI and EEG, then saves both kinds of availability evidence.

```r
cohort <- hbn_select_participants(app, measurements = "t1w", modalities = "EEG")
table <- hbn_export_participants(app, "participants.tsv", cohort = cohort,
                                 measurements = TRUE, reported_measurements = TRUE)
read.delim(table, check.names = FALSE)
```

Set `include_reported = FALSE` to require observed data. For measurement values, pass `filters` as a list of rules. Each rule has `source`, `column`, `operator`, and `value`, using the source and field names returned by `hbn_fields()`. The [Python guide](../../docs/python-api.md#select-participants-before-downloading) describes how to load public fields or use approved local tables.

For BIDS EEG task events, pass the cohort to `hbn_download()` with `events_only = TRUE`. Set `register = TRUE` to prepare and filter the combined event table in R. The [event example](../../examples/README.md#work-with-eeg-task-events) describes the source labels and definitions.

## Native MRI

To use the session saved by the desktop app, install the Python package with `python -m pip install ".[nitrc]"` on the same machine and use that Python environment in `hbn_connect()`.

For an automated job, provide `HBN_NITRC_USERNAME` and `HBN_NITRC_PASSWORD` through the job’s secret settings when starting R. You can also set them with `Sys.setenv()` before your first NITRC request in R. When there is no saved session, a restricted request reports any missing variables. Public downloads and local analysis need no NITRC credentials.

Choose a participant ID from `hbn_release_participants()`. The first `hbn_download()` call previews the size. Confirm the use terms before running the transfer.

```r
release <- "nitrc_mri_r11"
ids <- hbn_release_participants(app, release)
participant <- "NDARAA123ABC" # Replace with the ID you need from ids.
hbn_download(app, release, participant_ids = participant)
folder <- hbn_download(app, release, "data/mri-r11",
                       participant_ids = participant, authorized = TRUE)
```

Repeat the download with the same participant selection and destination to reuse the verified archive. Keep the `.hbn-download.json` receipt in that folder. To filter and export, use `hbn_run()` with a [study plan](../../examples/study.json) that has a `files` input pointing to the download folder. Set `require_types` to `["t1w"]` in the plan’s `selection` to keep participants with T1-weighted MRI.

Use `hbn_fields(app, "WISC_FSIQ")` to find a documented measure and `hbn_field_values(app, "public:metadata_r11_1", "Sex", load_public = TRUE)` to read the codes in a public table. Pass `destination` to `hbn_run()` to repeat a study in a new output folder. The [Python guide](../../docs/python-api.md) also describes the application methods available through reticulate.
