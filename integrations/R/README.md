# Use HBN-DataAssistant from R

Create a Python 3.11 or later [virtual environment](../../docs/development.md) and run `python -m pip install .` from the extracted source folder. In R, run `install.packages(c("reticulate", "jsonlite"))`. Start an R session in the source folder so it can find the bridge and example files.

## Read a study into R

```r
source("integrations/R/hbn.R")
app <- hbn_connect(python = normalizePath(".venv/bin/python", mustWork = TRUE),
                   runtime_dir = tempfile("hbn-example-"))
source("examples/run_study.R")
head(frame)
```

Use the Python executable from the environment where you installed the package. On Windows with a project virtual environment, use `.venv/Scripts/python.exe`. The temporary workspace keeps the example separate from your own study. The [example script](../../examples/run_study.R) registers the synthetic table, selects one participant, and returns a base R data frame with numeric age and score.

## Run a saved study

```r
result <- hbn_run(app, "examples/study.json", authorized = TRUE,
                  destination = "data/r-example")
read.csv(file.path(result$export, "measurements.csv"), check.names = FALSE)
```

Choose a new destination on reruns. The same plan opens in the desktop app and CLI.

## Find and use HBN data

| Task | Function |
| --- | --- |
| Search records or original field names | `hbn_catalog()`, `hbn_fields()` |
| Select participants and review a download | `hbn_select_participants()`, `hbn_download()` without a destination |
| Load tables and choose rows | `hbn_prepare()`, `hbn_select_study()` |
| Read or save the result | `hbn_data_frame()`, `hbn_save_study()` |

To keep a primary table’s rows, use `anchor_join = list(anchor = "scans", keys = list(demographics = list()))`. This example attaches demographics by participant ID. Use a named field mapping to also match on visit or session. `attr(frame, "hbn_provenance")` gives the selection and match counts.

See [HBN access and credentials](../../docs/data.md#access) and the [examples](../../examples/README.md).

Use `hbn_participant_case(app, participant_id, destination = "case.zip")` to save the tables and file inventory for one participant.

## Open an RDS export

Install the export writer in the Python environment used by HBN DataAssistant.

```sh
python -m pip install "hbn-dataassistant[rds]"
```

Choose **R data frame (.rds)** in the desktop Export tab, or use
`--table-format rds` in the CLI. A study folder contains one RDS file per
exported table, alongside the study provenance and any selected recordings.
Unzip a ZIP export before opening its tables.

```r
output <- hbn_save_study(app, selected, "my-study", table_format = "rds")
participants <- readRDS(file.path(output, "participants.rds"))
```

Recorded text such as `"001"` stays character. Columns explicitly converted
to numbers in the study remain numeric when R can represent them exactly.
Missing values read as `NA`.
