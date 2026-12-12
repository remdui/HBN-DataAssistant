# Try a small study

## Exports for different studies

| Study | Set up the export |
| --- | --- |
| Child development, education, and behavioral research | Start with the relevant assessment and demographics. Keep age at assessment, visit labels, and child, parent, or teacher reports as separate fields when they affect your analysis. Use **Input coverage** to check how many participants have each measure. |
| Clinical psychology and psychiatry | Keep the instrument, informant, visit, and diagnosis certainty fields available. Choose **Keep only assessment rows that pass the table filters** for a visit-specific selection. The HBN dictionaries describe the fields and coding for each release. [HBN phenotypic documentation](https://fcon_1000.projects.nitrc.org/indi/cmi_healthy_brain_network/Phenotypic.html) · [Release 11 notes](https://fcon_1000.projects.nitrc.org/indi/cmi_healthy_brain_network/release/release_notes11_0.html) |
| Neuropsychology and multimodal studies | Load cognitive or behavioral scores alongside the relevant MRI or EEG inputs. Use documented visit and informant fields to match observations, and keep scanner site, scan QC, and derivative versions when your analysis needs them. [HBN MRI and EEG guide](https://fcon_1000.projects.nitrc.org/indi/cmi_healthy_brain_network/MRI_EEG.html) · [Reproducible Brain Charts downloads](https://reprobrainchart.github.io/docs/get_data) |
| Precision health and prediction | Define the outcome and when it is measured. Keep clinician consensus and uncertainty codes, acquisition metadata, and the original QC results with your study. Reuse participant assignments when adding new modalities. [HBN diagnostic terms](https://fcon_1000.projects.nitrc.org/indi/cmi_healthy_brain_network/File/_pheno/HBN_DiagnosticProcess_v3.pdf) · [Reproducible Brain Charts data paper](https://pmc.ncbi.nlm.nih.gov/articles/PMC12950001/) |
| EEG, eye tracking, and imaging methods | Retain the source dataset with the recording, events, channel information, and sidecars. Use the recording inventory to choose sessions, tasks, and runs. Keep the provider’s task documentation with your analysis. [MNE-BIDS reader](https://mne.tools/mne-bids/stable/generated/mne_bids.read_raw_bids.html) · [fMRIPrep usage](https://fmriprep.org/en/latest/usage.html) |
| Population and methods research | Use the saved study plan and coverage table to document how each measure limits the analysis sample. Review HBN’s recruitment and visit structure when interpreting results. [HBN study design](https://fcon_1000.projects.nitrc.org/indi/cmi_healthy_brain_network/Project.html) |

The Catalog lists the raw wrist actigraphy archives separately from HBN’s pending full release and the historical Release 9 processed tables. Check the individual entry for its availability. Biological samples have separate access terms. [Actigraphy overview](https://fcon_1000.projects.nitrc.org/indi/cmi_healthy_brain_network/Actigraphy.html) · [Release 9 actigraphy](https://fcon_1000.projects.nitrc.org/indi/cmi_healthy_brain_network/downloads/downloads_actigraphy_R9.html) · [HBN data FAQ](https://fcon_1000.projects.nitrc.org/indi/cmi_healthy_brain_network/FAQ.html)

### Match assessment rows

In **Export**, choose **Merge by visit or informant**. For each repeated table, choose the corresponding fields in the same order. For example, match `Visit` to `Timepoint` first and `Informant` to `Rater` second. Mark demographics as participant-level data to carry those fields across observations. Use the source dictionaries to establish that the key values mean the same thing.

The merge keeps each observed key, leaves blanks where a table has no matching row, and stops if a table has duplicate or missing keys. The participant filters establish who is eligible. The observation keys establish which rows are aligned in the export. `columns.csv` maps renamed columns to their source fields and records documented types when the input release matches the dictionary.

### Prepare a coded assessment

HBN’s instrument dictionaries describe questions and scores. Use the dictionary for the release and respondent you imported. When an instrument codes a missing answer, create a recoded column so the original code stays available for review. Studies such as ABCD and HBCD also document missingness separately from observed values. [HBN phenotypic access](https://fcon_1000.projects.nitrc.org/indi/cmi_healthy_brain_network/Phenotypic.html) · [HBCD tabulated data](https://docs.hbcdstudy.org/latest/datacuration/phenotypes/)

In the desktop app, check the header when importing a table. Set **Text encoding** and **Field delimiter** for files saved with a different locale. In **Filters**, choose a column and select **Recode values…**. Enter the exact source code and replacement. Leave the replacement blank to mark that code as missing. You can filter by the new column while keeping the original in the export.

This command uses the included synthetic table. It marks `-999` as missing only in the new score column, then converts age and the clean score to numbers.

```sh
hbn workspace add example loris examples/synthetic_measurements.csv --kind table --version synthetic --id-column SubjectID --authorized
hbn workspace export prepared-study --input example --prepare examples/prepare_measurements.json
```

In a semicolon-separated table with decimal commas, choose the correct delimiter first. Use **Convert selected column to numbers** and select the decimal mark. The preparation uses the decimal mark you specify and rejects ambiguous punctuation.

### Open selected recordings in a BIDS pipeline

`bids_files.tsv` lists primary recordings from inputs with a recognized local raw BIDS root. Choose **Copy with source layout** for copies with shared BIDS metadata. If the source has a `participants.tsv`, its columns are kept for the copied participants. Use `exported_bids_root` relative to the export folder, or `bids_root` if you kept the original files in place. Inventory-only exports of temporary downloads have relative filenames and source versions. To open them in a pipeline, keep a copy of the BIDS source. Pass the root and `subject` labels to fMRIPrep. MNE-BIDS also uses the exact recording entities. [BIDS metadata inheritance](https://bids-specification.readthedocs.io/en/stable/common-principles.html#the-inheritance-principle)

```python
import csv
from pathlib import Path

from mne_bids import BIDSPath, read_raw_bids

study = Path("study")
with (study / "bids_files.tsv").open(newline="", encoding="utf-8") as file:
    recording = next(row for row in csv.DictReader(file, delimiter="\t")
                     if row["datatype"] == "eeg")

path = BIDSPath(
    root=study / recording["exported_bids_root"] if recording["exported_bids_root"] else recording["bids_root"],
    **{key: recording[key] or None for key in
       ("subject", "session", "task", "acquisition", "run", "recording",
        "split", "datatype", "suffix", "extension")},
)
raw = read_raw_bids(path)
```

For native archives and inputs without a recognized BIDS root, use `file_inventory.csv` to find the original files and follow the provider’s format and preparation instructions.

### Work with EEG task events

For behavior or event timing, download just the task event tables from a BIDS EEG release. In the desktop app, choose **Only task events and their definitions**. From the command line, use a small saved cohort.

```sh
hbn workspace download eeg_bids_r11 eeg-events --cohort cohort.json --events-only --authorized --register
hbn workspace export event-study --input eeg_bids_r11 --table-format tsv
```

The registered event table adds participant ID, BIDS session, task, and run to each event. It also keeps the source file and event number, so you can link repeated trials back to the recording. Source event codes and task-specific fields keep their meanings and spelling. Use the accompanying JSON definitions and HED annotations when choosing comparable conditions across tasks or releases. For an EEG analysis pipeline, keep the recordings and event definitions together. [HBN EEG releases and HED](https://neuromechanist.github.io/data/hbn/) · [BIDS events](https://bids-specification.readthedocs.io/en/stable/modality-agnostic-files/events.html)

To study how task responses vary with age or published CBCL factors, download the participant table from the same NEMAR release. Keep the event rows and attach the participant fields by ID.

```sh
hbn workspace download nemar_r11_participants eeg-metadata --table --authorized --register
hbn workspace export event-context --input eeg_bids_r11 --input nemar_r11_participants \
  --require eeg_bids_r11 --primary-table eeg_bids_r11 --attach-by-participant nemar_r11_participants \
  --tables-only --table-format tsv
```

In the desktop app, select **Keep rows from one table** in Export, choose the events as the primary table, and attach the NEMAR participant table by ID. Use **Preview rows** to inspect the matched fields and exact event codes. The release page describes the quality-control and CBCL-derived columns. [NEMAR HBN EEG Release 11](https://www.nemar.org/dataset/on005516)

### Package a study for analysis

Set **Table format** to TSV for R or Python, or to Excel or SPSS if you use those tools. Choose **ZIP file** for a portable copy. These choices are saved in the study plan. With registered inputs, the command line can make the same package.

```bash
hbn workspace export study.zip --table-format tsv --container zip --file-layout source
```

Use Parquet for large analysis tables or when source codes and prepared numbers need distinct data types. Install the `parquet` extra for writing. Read with `pandas.read_parquet()` in Python or `arrow::read_parquet()` in R. [Apache Arrow Parquet guide](https://arrow.apache.org/docs/python/parquet/parquet.html)

### Export regional FreeSurfer measures with demographics

Use the [surface metrics example](export_surface_metrics.py) to make a CSV with participant ID, scan number, age, sex, MRI acquisition site, hemisphere, atlas, region, and published FreeSurfer measures. It downloads the precomputed regional tables, which the app reads without a FreeSurfer installation. A row is one region in one scan. Atlas labels are preserved so you can select the parcellation for your analysis. [RBC download guide](https://reprobrainchart.github.io/docs/get_data) · [RBC data paper](https://pmc.ncbi.nlm.nih.gov/articles/PMC12950001/)

```sh
python -m examples.export_surface_metrics /path/to/surface-example --authorized
```

Run this from the project folder after reviewing the data use terms. It defaults to a sample of four participants and a 24 MiB transfer limit. Use `--cohort cohort.json --limit N` to choose a small saved cohort. The example joins RBC metadata by participant and session when possible. For one scan with a single metadata row, it matches by participant when the scan has no session label. The source defines age as age at scan or intake. Scan numbers distinguish repeated outputs within a participant in source label order. The accompanying provenance file records the source revisions and join rules. The example removes downloaded inputs and leaves the CSV and provenance in the output folder.

### Prepare a cohort for model evaluation

After choosing the cohort, open **Dataset builder → Export → Model split…**. Choose a seeded participant split or hold out a group using a recorded column, such as acquisition site. For a site holdout, pick the field that identifies the scanner site of the scans you are studying. A missing or conflicting group value stops the split so you can review that participant's data.

Join `participant_splits.tsv` to your features and labels by `participant_id`. Choose **Reuse saved assignments** when exporting another set of measurements for the same cohort or a subset. Extract the assignment table first if the earlier export is a ZIP. Open `split_coverage.tsv` to compare how many people and records each input contributes to each split. Saved plans pin the assignment file by checksum. Recreating a generated split uses the same cohort and seed. Selecting a different cohort can change newly generated assignments.

Fit imputation, scaling, site harmonization, and feature selection inside the training data or training folds. Check outcome counts before fitting and use measurements available at the time you intend to make the prediction. A held-out HBN site measures transfer across sites within HBN. Use a separate cohort to test performance in another population. [CLAIM checklist](https://github.com/RSNA/CLAIM/blob/main/claim_full.md) · [TRIPOD+AI guidance](https://www.bmj.com/content/385/bmj-2023-078378)

## Desktop

1. In **Participants**, choose **Add filter → Participant field**. Select **Participant availability and basic demographics** and load the fields. Choose a field and comparison, then find participants.
2. Keep a few selected participants and choose the same demographics table to download. The app adds the table to the study.
3. In **Dataset builder → Filters**, load the table. Use **Export** to choose columns and save the filtered result.

## Command line

Run the study plan from the project folder.

The [synthetic sample](synthetic_measurements.csv) has three made-up participants. The scripted plan selects the participant aged 8 or older with an observed score.

```sh
python main.py workspace run examples/study.json --authorized
```

The [plan](study.json) lists the input, the two filters, and the output folder. Paths in the plan are relative to the plan file. Open `data/example-study/measurements.csv` to see the result.

This command previews a public metadata download without transferring files.

```sh
python main.py workspace download nemar_r6_participants data/eeg-metadata --table --dry-run
```

## Python and R

After installing the package with `python -m pip install .`, run `python examples/run_study.py` from the project folder. It uses the library to do the same analysis and writes to `data/python-example`.

The [R example](../integrations/R/README.md) runs the JSON plan and reads the exported CSV. If you already ran the plan from the command line, change its export folder before running it again. Each export needs a new folder.

## Native MRI from the command line or Python

For this example, replace `NDARAA123ABC` with a participant ID from `hbn workspace list-release nitrc_mri_r11 --ids`. The first download command previews the size. To download, run it again with `--authorized` in place of `--dry-run` once you’ve checked the use terms.

```sh
hbn workspace download nitrc_mri_r11 data/mri-r11 --participant NDARAA123ABC --dry-run
hbn workspace download nitrc_mri_r11 data/mri-r11 --participant NDARAA123ABC --authorized
```

Python can reuse that download in the same folder. Keep the `.hbn-download.json` receipt with the archive so the app can verify the file and skip the transfer.

```python
from hbn_dataassistant.api import Application, Input

study = Application().study
release = "nitrc_mri_r11"
folder = "data/mri-r11"
plan = study.plan_download(release, participant_ids=["NDARAA123ABC"])
study.transfer(plan, folder, authorized=True)
data = study.prepare(inputs=[Input("native_mri", release, folder, "files", plan.version)])
selection = study.select(data, require_types=["t1w"])
study.save(selection, "data/mri-dataset")
```

Choose a participant with T1-weighted MRI if you use the `t1w` requirement. You can also omit that requirement to include participants with any MRI archive in the input.

## Temporary study downloads

Add `"temporary": true` to a download in your study plan. Its destination is a logical input path inside the plan. The app creates a temporary folder on that same volume when the study runs.

```json
{
  "downloads": [
    {"record_id": "metadata_r11_1", "destination": "scratch/metadata", "table_only": true, "temporary": true}
  ],
  "inputs": [
    {"name": "demographics", "record_id": "metadata_r11_1", "path": "scratch/metadata/Metadata_R11.1.csv", "kind": "table", "version": "11.1", "id_column": "Identifier"}
  ],
  "export": {"destination": "data/demographics-example", "copy_files": false}
}
```

Save the plan as `study.json`, then use `hbn workspace estimate study.json --probe-sizes`. The app shows estimated peak use for each destination volume. It calculates the final table size once the input has been read. After checking the source terms, run `hbn workspace run study.json --authorized`.
