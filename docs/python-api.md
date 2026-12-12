# Python API

Install the package from the project directory with `python -m pip install .`. Add the `formats` extra for Excel and SPSS, `parquet` for Parquet, and `nitrc` for a NITRC session saved in your operating system’s credential store.

```python
from hbn_dataassistant.api import Application, Filter, Input

app = Application()
```

`Application()` opens the same settings, catalog, and workspace as the desktop app and starts offline. For a shared server or a separate project, pass `runtime_dir="project/state"` for settings and registrations and `data_dir="/work/hbn"` for the archive and downloaded data. These arguments apply to that instance. To save new defaults, use the desktop Settings page, `hbn settings set`, or `app.apply_settings(...)` with a `Settings` object.

## Find a resource or a field

```python
records = app.catalog.search("FreeSurfer")
release_11 = app.catalog.search(release="11", data_types=["bids_eeg"])
resource = app.resolve("metadata_r11_1")
guide = app.guide.for_resource("metadata_r11_1")
```

Each catalog record has an `id` that you can pass to download and reference methods. `app.resolve()` includes the source URL, access rules, dates, and observations where available. `guide.references` and `guide.sources` contain citations and provider links. `app.catalog.section("data_types")` gives the measurement keys, including `t1w` and `bids_eeg`. You can search by release, data type, category, provider, access or record kind.

```python
app.fields.search("WISC_FSIQ")
app.fields.search(record_id="metadata_r11_1")
profile = app.fields.describe("public:metadata_r11_1", "Sex", load_public=True)
print(profile.choices, profile.labels)
```

Field search reports the original column names and the access state. A result with a `source` can be used in a `Filter` once the values are available. An empty source with “LORIS export needed” means the field is documented and you need an approved export to work with the values. Register that export as a workspace input and use the registered name as the filter source.

`describe()` returns a `FieldValues` object with the observed value type, codes, labels, range, and counts of present and missing rows. `as_dict()` converts it to a JSON-friendly dictionary. Ranges describe the loaded sample. Use `app.fields.load(record_id)` to cache one public table ahead of an offline session.

## Select participants before downloading

```python
app.fields.load("metadata_r11_1")
cohort = app.archive.select(
    modalities=["MRI", "EEG"],
    filters=[Filter("public:metadata_r11_1", "Age", ">=", 10)],
)
print(cohort.summary())
cohort.save("cohort.json")
```

The archive installs the reviewed SQLite bundle on first use. Call `app.archive.initialize()` to prepare it explicitly and `app.archive.status()` to see coverage. A query can require specific measurement keys with `require`, membership in specific catalog resources with `records`, or a wider modality such as MRI. Pass `check_listings=True` to check the selected public resources that have no installed manifest. This reads file listings. It retains their revisions with the cohort for later download review.

`app.archive.measurement_coverage()` separates observed evidence from availability reported only in HBN’s metadata. Use `include_reported=False` on a selection when you need observed evidence. Use `app.browse_resources()` to apply the workspace’s LORIS and NITRC visibility preferences.

A `Cohort` contains the participant IDs, criteria, and pinned snapshots. `summary()` returns counts by resource. Pass `include_ids=True` when you need the IDs. Use `app.load_cohort(path)` to reopen a saved cohort, `app.archive.participant(id, cohort=cohort)` to inspect evidence for one participant, or `app.archive.export_participants(path, cohort=cohort, measurements=True, resources=True)` for a quick CSV or TSV. Set `reported_measurements=True` to add separate columns for measurements reported by HBN. Unknown availability is blank by default. You can add public table columns with `columns={"metadata_r11_1": ["Age", "Sex"]}`.

## Review a download and use it in a study

```python
request = app.study.plan_download(
    "rbc_freesurfer", cohort=cohort, features_only=True,
)
print(request.summary())
print(app.study.estimate_download(request, "data/freesurfer", probe_sizes=True))
# Review the source terms and estimated transfer first.
folder = app.study.transfer(request, "data/freesurfer", authorized=True, remember=True)
input_item = app.study.register_download(request, folder)
```

For a collection, choose a `cohort`, a saved `cohort_path`, or `full_collection=True`. Native NITRC releases also accept explicit `participant_ids` as a scope. A direct public file needs only its record ID. A shared table downloads as published. Apply your cohort to its rows during study selection.

A `DownloadPlan` contains the selected files, sizes when known, and source versions. Review `request.summary()` for counts and `estimate_download()` for estimated new bytes, reusable files, and free space at the destination. `probe_sizes=True` makes a bounded number of provider requests. `app.study.download()` combines planning and transferring. `register_download()` adds the downloaded data to the workspace when the file layout and participant identifiers can be recognized. For tables with a different identifier column, register an `Input` explicitly.

Pass `events_only=True` when planning a supported BIDS collection to acquire task events and their definitions. Register that download to use the events as one table. You can also prepare an existing BIDS event folder with `Input(kind="bids_events", ...)`. The event rows include participant, session, task, run, source filename, and timing for trial-level work.

Native NITRC releases use the desktop’s saved session on the same machine or the `HBN_NITRC_USERNAME` and `HBN_NITRC_PASSWORD` environment variables. Set credentials through your job’s secret settings. `app.nitrc.restore()` verifies a saved session, and `app.nitrc.sign_in_from_environment()` verifies credentials supplied by the job. `app.study.release_participants(record_id)` checks the native archive listing. LORIS data is imported from an approved local CSV.

## Prepare data, filter rows, and export

Use `Input` to identify a known HBN resource and the local version you used. Table inputs need the original ID column. Give `missing_codes` explicitly when the source uses tokens such as `-999` for missing values.

```python
table = Input(
    name="demographics",
    record_id="metadata_r11_1",
    path="data/metadata/Metadata_R11.1.csv",
    kind="table",
    version="11",
    id_column="Identifier",
)
data = app.study.prepare(inputs=[table])
selected = app.study.select(
    data,
    cohort=cohort,
    filters=[Filter("demographics", "Age", ">=", 10)],
)
print(selected.summary())
app.study.save(selected, "output/study.zip", table_format="xlsx", container="zip")
```

Use the actual downloaded filename and header in your study. If you have registered inputs through `app.workspace.register()` or the GUI, use `prepare(names=["demographics"])`. `app.workspace.inputs()` lists registrations. `update_table()` changes the settings for an existing table, and `remove(name)` removes its registration.

Study filters use the input name, original column, comparison, and value. Comparisons include equality, ordering, case-insensitive `contains`, `present`, and `missing`. Conditions on the same input must hold on the same row. Conditions on separate inputs combine by participant ID. Use `require` for the names of inputs that each participant must have and `require_types` for required measurements in the loaded data.

`ResearchData.tables` contains parsed `Table` objects. For example, `data.tables["demographics"].rows` can be passed to a dataframe library. `numeric_columns(data, "demographics", ["Age"])` returns prepared data with numeric measurements and a recorded preparation step. For custom Python transformations, use `data.transform_table(name, callback, label=..., parameters=...)`. The callback must preserve participant identifiers and row order.

`estimate_export()` reports output size and input coverage. Choose CSV, TSV, Excel (`xlsx`), SPSS (`sav`), or Parquet (`parquet`). The output can be a folder or a ZIP. Pass `columns={"demographics": ["Age"]}` to choose output columns for that input. Use `matching_rows=True` to retain only assessment rows that pass their table conditions, or `merge=True, join_keys=...` to match repeated observations by explicit visit or respondent fields. `file_layout="source"` keeps the original BIDS or FreeSurfer layout. `copy_files=False` records file locations while leaving the source files in place.

### Prepare values from a source dictionary

For table inputs, `encoding` can be `auto`, `utf-8`, `utf-16`, `windows-1252`, or `latin-1`. The default reads Unicode markers and otherwise expects UTF-8. Choose `delimiter="semicolon"` for semicolon-separated files or leave the delimiter on `auto` to use the filename extension.

```python
data = app.study.prepare(names=["example"], preprocessing=[
    {"operation": "recode_values", "input": "example", "column": "Score",
     "output": "Score_clean", "mapping": {"-999": None}, "unmapped": "keep"},
    {"operation": "numeric_columns", "input": "example", "columns": ["Score_clean"]},
])
```

The source column is kept. By default, an observed code without a rule stops recoding. Use `unmapped="keep"` when the mapping only needs to handle specific codes. `recode_values()` and `apply_preprocessing()` also work on data you already prepared. Use `decimal=","` for decimal commas. Saved plans replay the steps before participant selection. With Parquet, explicitly prepared numeric values stay numeric and unconverted source text stays text.

### Work with a DataFrame

Install the optional `analysis` extra with `python -m pip install ".[analysis]"` to use pandas. Choose a table from a study selection to get the same rows and columns you would export.

```python
table = app.study.analysis_table(selected, name="assessments", matching_rows=True)
frame = table.to_pandas()
```

For trials, regional MRI measurements, and repeated assessments, choose the table that supplies the rows. Attach other tables at the level where they have one matching record. This example attaches demographics by participant and scan quality by participant, session, and run. Use the actual field names and matching codes from your inputs.

```python
join = {
    "anchor": "trials",
    "keys": {
        "demographics": {},
        "quality": {"Session": "ScanSession", "Run": "ScanRun"},
    },
}
table = app.study.analysis_table(selected, anchor_join=join)
frame = table.to_pandas()
print(frame.attrs["join_coverage"])
app.study.save(selected, "output/trials", anchor_join=join, copy_files=False)
```

Participant IDs are always matched. An empty field mapping means the ID alone is enough. An attachment with multiple rows for a matched key stops the join so you can refine the key or filter those rows. Every row of the primary table is kept, including repeated trials and rows with unmatched attachments. Other loaded tables can still contribute to the participant filters. `participants.csv` lists the full selected cohort, and the join coverage reports how many of those people appear in `measurements.csv`.

The output prefixes fields with the input name to avoid ambiguous column names. Codes such as `"01"` stay text unless you prepare the column explicitly. In pandas, prepared numeric columns support missing cells. If you use another Python table library, start with `table.as_columns()` or `table.rows`. Use `limit=30` to inspect the first rows with coverage for the full selection. Use the same `anchor_join` with `estimate_export()` or `save_plan()`.

### Prepare a model split

Pass `model_split` to `estimate_export()`, `save()`, or `save_plan()`. An empty dictionary uses seed 42 and targets 70% training, 15% tuning, and 15% test, rounded to whole people. Specify a seed and percentages to control the assignment.

```python
split = {"seed": 42, "tune_percent": 10, "test_percent": 20}
preview = app.study.estimate_export(selected, "output/model-study", model_split=split)
print(preview["model_split"]["counts"])
app.study.save(selected, "output/model-study", model_split=split)
```

For a group holdout, supply `holdout={"input": "imaging_metadata", "column": "AcquisitionSite", "value": "RU"}` in the split dictionary and omit `test_percent`. Each selected participant needs one known group in that table. The `Site` field or equivalent should describe the acquisition group you intend to test. Join the exported `participant_splits.tsv` to features, labels, or the file inventory using `participant_id`. R users can run the saved plan through `hbn_run()` and read the assignments with `read.delim()`.

To keep assignments across exports, pass `model_split={"assignment_file": "output/model-study/participant_splits.tsv"}`. Relative assignment paths in a JSON plan are relative to the plan file. `save_plan()` records a checksum for reused assignments so edits are caught before output is written.

## Save a plan and run it elsewhere

```python
app.study.save_plan(selected, "study.json", table_format="tsv")
plan, estimate = app.study.preview_plan("study.json", "output/rerun")
print(estimate)
app.study.run_plan(plan, authorized=True)
```

The same JSON opens in the GUI and CLI. `preview_plan()` accepts a file path or a Python dictionary in the [study plan format](../hbn_dataassistant/schemas/study_plan.schema.json). For dictionaries, relative paths start in the working directory unless you pass `base_dir`. File-based plans resolve paths relative to their JSON file. `run_file(path, destination=..., authorized=True)` runs a file directly. `run_plan()` runs the reviewed `StudyPlan` returned by preview.

Saved plans retain participant membership, source fingerprints, output choices, and replayable numeric preparation steps. For recordings, the plan checks the selected filenames, sizes, and modification times. Each copied recording gets its own SHA-256 checksum in the export provenance. To replay a custom Python transformation, write its result as a new input table and save the plan with that input. Hand-written plans can declare downloads and temporary inputs, as shown in the [examples](../examples/README.md).

Download and study operations can accept a `progress(message)` callback. Long operations that take `cancelled` consult a function returning `True` when the caller requests cancellation. Results are returned as paths, counts, or documented result objects. Errors about missing inputs, unsupported formats, access, and source changes are raised to the caller. Completed managed output can be listed with `app.datasets.entries()`. `app.datasets.delete(path)` removes the recorded files after checking their identities and cleans up affected input registrations.

## Maintain the catalog and archive

```python
dev = Application(runtime_dir="review-state", data_dir="/work/hbn-review", developer_mode=True)
maintenance = dev.maintenance
report = maintenance.check_catalog(targets=["eeg_bids_r11"], inventory=True)
print(dev.repository.changes(report))
# Review the changes before applying them.
maintenance.apply_catalog(report)
maintenance.update_archive(targets=["eeg_bids_r11"])
```

Use a dedicated runtime and review workspace for release preparation. The API, CLI and developer-mode desktop use the same maintenance methods.

| Method | Use |
| --- | --- |
| `check_catalog`, `apply_catalog`, `restore_catalog` | Preview public source changes, activate a review, or restore a snapshot |
| `update_archive`, `rebuild_archive` | Collect listings or rebuild using source evidence already on disk |
| `audit_files` | Inspect eligible files within a byte budget and discard the temporary transfers |
| `inspect_release` | Inspect chosen NITRC participant archives or resume a budgeted release-wide check |
| `stage_release`, `bundle_release` | Create a public candidate, then package it with explicit source approvals |
| `rebase_release` | Carry a reviewed bundle across a catalog edit that leaves the approved source definitions intact |

Auditing and inspection use explicit byte budgets. Once you have confirmed the terms, use `audit_files(["metadata_r11_1"], max_bytes=8*1024**2, per_file_bytes=4*1024**2, authorized=True)` to check a small file. Use `inspect_release(record_id, participants=[...], max_bytes=..., authorized=True)` for known participants, or omit `participants` to resume checking a native release.

After collecting evidence, run `stage_release("candidate")`. Review the generated template against the source permissions, then use `bundle_release("candidate", "reviewed-release", approvals="approvals.json")`. The [maintainer guide](../CONTRIBUTING.md) explains how to release the bundle and when to change the archive generation.
