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

Use `hbn_catalog(app, "EEG")` to look up resources. You can preview a public download with `hbn_download(app, "nemar_r6_participants", table_only = TRUE)`.
