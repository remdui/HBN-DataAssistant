# The R bridge uses the same installed Python package as the command line.
hbn_connect <- function(python = NULL, runtime_dir = NULL, catalog_dir = NULL) {
  if (!requireNamespace("reticulate", quietly = TRUE)) {
    stop("Install the R package reticulate before connecting to HBN-DataAssistant.")
  }
  if (!is.null(python)) {
    reticulate::use_python(python, required = TRUE)
  }
  api <- reticulate::import("hbn_dataassistant.api", convert = FALSE)
  api$Application(runtime_dir = runtime_dir, catalog_dir = catalog_dir)
}

# Return catalog records as ordinary R lists.
hbn_catalog <- function(app, query = "") {
  reticulate::py_to_r(app$catalog$search(query))
}

# A dry run returns the transfer summary. A transfer returns the local folder.
hbn_download <- function(app, record_id, destination = NULL, cohort = NULL,
                         table_only = FALSE, features_only = FALSE,
                         authorized = FALSE) {
  plan <- app$study$plan_download(record_id, cohort_path = cohort,
                                  table_only = table_only,
                                  features_only = features_only)
  if (is.null(destination)) {
    return(reticulate::py_to_r(plan$summary()))
  }
  result <- app$study$transfer(plan, destination, authorized = authorized)
  builtins <- reticulate::import_builtins(convert = TRUE)
  builtins$str(result)
}

# Run the CLI's JSON format and return counts and paths as an R list.
hbn_run <- function(app, config, authorized = FALSE) {
  reticulate::py_to_r(app$study$run_file(config, authorized = authorized))
}
