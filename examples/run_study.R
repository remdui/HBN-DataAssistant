# Run from the project folder after connecting with hbn_connect().
hbn_register_table(app, "demo", "loris", "examples/synthetic_measurements.csv",
                   "example", "SubjectID", missing_codes = "-999", authorized = TRUE)

data <- hbn_prepare(app, names = "demo", preprocessing = list(
  list(operation = "numeric_columns", input = "demo", columns = list("Age", "Score"))
))
selected <- hbn_select_study(app, data, filters = list(
  list(source = "demo", column = "Age", operator = ">=", value = 8),
  list(source = "demo", column = "Score", operator = "present", value = "")
))
frame <- hbn_data_frame(app, selected, name = "demo")
