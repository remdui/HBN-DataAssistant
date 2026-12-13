# Python API

With Python 3.11 or later, run `python -m pip install ".[analysis]"` from the extracted source folder to use pandas, or `python -m pip install .` for the core API. If you installed the [release wheel](cli.md), install pandas in the same environment to run the example below.

## Read a study into pandas

Run this from the checkout using the included synthetic table.

```python
from hbn_dataassistant.api import Application, Filter, Input

app = Application()
source = Input(
    name="demo",
    record_id="loris",
    path="examples/synthetic_measurements.csv",
    kind="table",
    version="example",
    id_column="SubjectID",
    missing_codes=("-999",),
)
data = app.study.prepare(inputs=[source], preprocessing=[
    {"operation": "numeric_columns", "input": "demo", "columns": ["Age", "Score"]},
])
selection = app.study.select(data, filters=[
    Filter("demo", "Age", ">=", 8),
    Filter("demo", "Score", "present"),
])
table = app.study.analysis_table(selection, name="demo")
frame = table.to_pandas()
print(frame)
```

This returns one row. Use `table.rows` or `table.as_columns()` if you work with another library. Add valid source codes or missing values deliberately when preparing a table. Imported text such as `"01"` stays text until you convert it.

## Find and acquire data

```python
app.catalog.search("EEG")
app.fields.search("age", record_id="metadata_r11_1")
guide = app.guide.for_resource("metadata_r11_1")
print(guide.references)

request = app.study.plan_download("metadata_r11_1", table_only=True)
print(app.study.estimate_download(request, "data/demographics"))
```

After checking the [source terms](data.md#access), use `transfer(request, destination, authorized=True)` and `register_download(request, destination)`. Pass a `cohort` to scope a collection. Direct shared tables are downloaded as published and filtered when you prepare the study.

For DataLad, pass `full_collection=True, repository_files_only=True` to plan the files listed directly in a repository. Linked datasets have their own locations.

Pass `transfer_progress=callback` to receive `TransferProgress` updates with per-file bytes, verified totals, transfer speed, and an estimated time when known.

| Task | API |
| --- | --- |
| Select participants using the offline archive | `app.archive.select(modalities=["MRI", "EEG"])` |
| Inspect observed values in a registered table | `app.fields.describe(input_name, column)` |
| Use inputs registered in the desktop app | `app.study.prepare(names=["input_name"])` |
| Apply a release-specific recode | `recode_values()` or `app.study.prepare(preprocessing=...)` |
| Estimate or save a dataset | `app.study.estimate_export()`, `app.study.save()` |
| Write or run the same JSON plan used by the desktop and CLI | `app.study.save_plan()`, `app.study.run_file()` |

## Combine or export tables

Use `matching_rows=True` to keep only rows passing their table’s filters. When combining tables with different numbers of observations per person, choose the input that supplies the rows.

```python
join = {"anchor": "scans", "keys": {"demographics": {}, "quality": {"Session": "ScanSession"}}}
table = app.study.analysis_table(selection, anchor_join=join)
print(table.provenance["join_coverage"])
```

Use this form with your own input names and headers. An empty mapping matches by participant ID alone. The result keeps each primary row and leaves unmatched fields empty. Ambiguous source matches stop the join. Use the same `anchor_join` with `save()` and `save_plan()`.

## Reuse a workspace or plan

`Application()` uses the default workspace for its installation. Desktop and Python share that workspace when they use the same installation. Pass `Application(runtime_dir="project/state", data_dir="project/data")` to choose specific folders. Optional extras are listed in [pyproject.toml](../pyproject.toml). See the [study plan schema](../hbn_dataassistant/schemas/study_plan.schema.json), [runnable examples](../examples/README.md), and [API entry point](../hbn_dataassistant/api.py).

Use `app.study.inspect_participant(participant_id)` to read the case’s tables, local files, and source evidence. Pass the result to `app.study.export_participant(case, "case.zip")` to save the case.
