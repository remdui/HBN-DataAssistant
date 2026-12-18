# Run from the checkout with the intended Python environment on PATH.
python <- Sys.which("python")
if (!nzchar(python)) python <- Sys.which("python3")
stopifnot(nzchar(python))
Sys.setenv(RETICULATE_PYTHON = python, RETICULATE_USE_MANAGED_VENV = "no")
source("integrations/R/hbn.R")
local({
  root <- tempfile("hbn smoke ")
  dir.create(root)
  on.exit(unlink(root, recursive = TRUE), add = TRUE)
  app <- hbn_connect(python = python, runtime_dir = file.path(root, "state"),
                     data_dir = file.path(root, "data"))
  source("examples/run_study.R", local = TRUE)
  stopifnot(is.data.frame(frame), nrow(frame) == 1L,
            frame$participant_id == "NDARBB456DEF",
            frame$Age == 9, frame$Score == 107,
            !is.null(attr(frame, "hbn_provenance")))
  result <- hbn_run(app, "examples/study.json", authorized = TRUE,
                    destination = file.path(root, "export"))
  exported <- read.csv(file.path(result$export, "measurements.csv"), check.names = FALSE)
  stopifnot(nrow(exported) == 1L, exported$participant_id == "NDARBB456DEF",
            exported[["demo.Age"]] == 9, exported[["demo.Score"]] == 107)
  native <- hbn_save_study(app, selected, file.path(root, "export-rds"), table_format = "rds")
  rds <- readRDS(file.path(native, "demo.rds"))
  stopifnot(is.data.frame(rds), nrow(rds) == 1L, rds$participant_id == "NDARBB456DEF",
            is.double(rds$Age), rds$Age == 9, rds$Score == 107)
  message("R bridge and RDS export: passed")
})
