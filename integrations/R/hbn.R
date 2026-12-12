# The R bridge uses the same installed Python package as the command line.
hbn_connect <- function(python = NULL, runtime_dir = NULL, catalog_dir = NULL,
                        data_dir = NULL, developer_mode = FALSE) {
  if (!requireNamespace("reticulate", quietly = TRUE)) {
    stop("Install the R package reticulate before connecting to HBN-DataAssistant.")
  }
  if (!is.null(python)) {
    reticulate::use_python(python, required = TRUE)
  }
  api <- reticulate::import("hbn_dataassistant.api", convert = FALSE)
  api$Application(runtime_dir = runtime_dir, catalog_dir = catalog_dir,
                  data_dir = data_dir, developer_mode = developer_mode)
}

# Return catalog records as ordinary R lists.
hbn_catalog <- function(app, query = "") {
  reticulate::py_to_r(app$catalog$search(query))
}

# Find original column names and the source identifier to use in a filter.
hbn_fields <- function(app, query = "", record_id = NULL) {
  reticulate::py_to_r(app$fields$search(query, record_id = record_id))
}

# Read the observed codes or range for a field in a loaded table.
hbn_field_values <- function(app, source, column, load_public = FALSE) {
  reticulate::py_to_r(app$fields$describe(source, column, load_public = load_public)$as_dict())
}

.hbn_filter_rules <- function(filters) {
  api <- reticulate::import("hbn_dataassistant.api", convert = FALSE)
  unname(lapply(filters, function(fields) do.call(api$Filter, fields)))
}

# Register an approved HBN table with the same encoding settings as the desktop.
hbn_register_table <- function(app, name, record_id, path, version, id_column,
                               encoding = "auto", delimiter = "auto",
                               missing_codes = character(), authorized = FALSE) {
  if (!isTRUE(authorized)) {
    stop("Confirm authorization to use this HBN table.")
  }
  api <- reticulate::import("hbn_dataassistant.api", convert = FALSE)
  item <- api$Input(name, record_id, path, "table", version, id_column,
                    missing_codes = unname(as.list(missing_codes)), encoding = encoding, delimiter = delimiter)
  app$workspace$register(item)
  invisible(item)
}

# Load workspace tables and apply a list of the same preparation steps used in JSON plans.
hbn_prepare <- function(app, names = NULL, preprocessing = list()) {
  selected <- if (is.null(names)) NULL else unname(as.list(names))
  app$study$prepare(names = selected, preprocessing = unname(preprocessing))
}

# Filter locally prepared data before exporting it.
hbn_select_study <- function(app, data, filters = list(), cohort = NULL,
                             require = character(), require_types = character()) {
  app$study$select(data, filters = .hbn_filter_rules(filters), cohort = cohort,
                   require = unname(as.list(require)), require_types = unname(as.list(require_types)))
}

.hbn_anchor_join <- function(spec) {
  if (!is.null(spec)) {
    # An unnamed empty R list becomes a Python list. An empty dict means match by ID.
    spec$keys <- lapply(spec$keys, function(fields) {
      if (length(fields)) as.list(fields) else reticulate::dict()
    })
  }
  spec
}

# Read the same selected rows as an export, directly into a base R data frame.
hbn_data_frame <- function(app, selection, name = NULL, anchor_join = NULL, ...) {
  table <- app$study$analysis_table(selection, name = name,
                                   anchor_join = .hbn_anchor_join(anchor_join), ...)
  # JSON keeps source codes as text and lets jsonlite protect large integers.
  json <- reticulate::import("json", convert = FALSE)$dumps(table$as_columns())
  columns <- jsonlite::fromJSON(reticulate::py_to_r(json), bigint_as_char = TRUE)
  columns <- lapply(columns, function(values) {
    if (!length(values)) return(logical())
    if (all(vapply(values, is.null, logical(1)))) return(rep(NA, length(values)))
    values
  })
  result <- as.data.frame(columns, check.names = FALSE, stringsAsFactors = FALSE)
  attr(result, "hbn_provenance") <- reticulate::py_to_r(table$provenance)
  result
}

# Use the shared export options, such as table_format, columns, or model_split.
hbn_save_study <- function(app, selection, destination, ..., anchor_join = NULL) {
  result <- app$study$save(selection, destination, anchor_join = .hbn_anchor_join(anchor_join), ...)
  reticulate::import_builtins(convert = TRUE)$str(result)
}

# Combine availability and measurement rules without downloading recordings.
hbn_select_participants <- function(app, measurements = character(), modalities = character(),
                                    resources = character(), participant = NULL, filters = list(),
                                    include_reported = TRUE) {
  app$archive$select(participant = participant, require = unname(as.list(measurements)),
                     modalities = unname(as.list(modalities)), records = unname(as.list(resources)),
                     filters = .hbn_filter_rules(filters), include_reported = include_reported)
}

# Save a participant table that R can read without building a full dataset.
hbn_export_participants <- function(app, destination, cohort = NULL, measurements = FALSE,
                                    reported_measurements = FALSE, resources = FALSE, columns = NULL,
                                    zero_for_unknown = FALSE, load_public = FALSE) {
  fields <- if (length(columns)) lapply(columns, function(names) unname(as.list(names))) else NULL
  result <- app$archive$export_participants(
    destination, cohort = cohort, measurements = measurements, reported_measurements = reported_measurements,
    resources = resources, columns = fields, zero_for_unknown = zero_for_unknown, load_public = load_public
  )
  reticulate::import_builtins(convert = TRUE)$str(result)
}

# Python keeps its own environment mapping after reticulate starts it.
.hbn_sync_nitrc_environment <- function() {
  values <- Sys.getenv(c("HBN_NITRC_USERNAME", "HBN_NITRC_PASSWORD"), unset = NA_character_)
  environment <- reticulate::import("os", convert = FALSE)$environ
  for (name in names(values)) {
    value <- values[[name]]
    if (is.na(value)) {
      environment$pop(name, NULL)
    } else {
      reticulate::py_set_item(environment, name, value)
    }
  }
}

# List the participant IDs available in a native NITRC release.
hbn_release_participants <- function(app, record_id) {
  .hbn_sync_nitrc_environment()
  ids <- reticulate::py_to_r(app$study$release_participants(record_id))
  as.character(unlist(ids, use.names = FALSE))
}

# A dry run returns the transfer summary. A transfer returns the local folder.
hbn_download <- function(app, record_id, destination = NULL, cohort = NULL,
                         table_only = FALSE, features_only = FALSE,
                         authorized = FALSE, participant_ids = NULL, progress = NULL,
                         full_collection = FALSE, register = FALSE, events_only = FALSE) {
  .hbn_sync_nitrc_environment()
  # Pass an unnamed list so both single IDs and named vectors reach Python as sequences.
  if (!is.null(participant_ids)) {
    participant_ids <- unname(as.list(participant_ids))
  }
  cohort_path <- if (is.character(cohort)) cohort else NULL
  selected <- if (is.character(cohort)) NULL else cohort
  plan <- app$study$plan_download(record_id, cohort = selected, cohort_path = cohort_path,
                                  table_only = table_only,
                                  features_only = features_only,
                                  events_only = events_only,
                                  participant_ids = participant_ids,
                                  full_collection = full_collection)
  if (is.null(destination)) {
    return(reticulate::py_to_r(plan$summary()))
  }
  result <- app$study$transfer(plan, destination, authorized = authorized, progress = progress,
                              remember = TRUE)
  if (register) {
    app$study$register_download(plan, result)
  }
  builtins <- reticulate::import_builtins(convert = TRUE)
  builtins$str(result)
}

# Run the CLI's JSON format and return counts and paths as an R list.
hbn_run <- function(app, config, authorized = FALSE, destination = NULL) {
  .hbn_sync_nitrc_environment()
  reticulate::py_to_r(app$study$run_file(config, authorized = authorized, destination = destination))
}

# Preview transfer and output disk space for a study plan.
hbn_estimate <- function(app, config, probe_sizes = FALSE) {
  .hbn_sync_nitrc_environment()
  reticulate::py_to_r(app$study$estimate_file(config, probe_sizes = probe_sizes))
}

# Review or export one participant's measurements and local file inventory.
hbn_participant_case <- function(app, participant_id, cohort = NULL, destination = NULL) {
  case <- app$study$inspect_participant(participant_id, cohort = cohort)
  result <- reticulate::py_to_r(case$summary())
  if (!is.null(destination)) {
    path <- app$study$export_participant(case, destination)
    result$output <- reticulate::import_builtins(convert = TRUE)$str(path)
  }
  result
}
