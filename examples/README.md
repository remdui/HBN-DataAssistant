# Examples

## Start with the same small study

The [sample table](synthetic_measurements.csv) has three made-up participants. The [study plan](study.json) selects one person aged 8 or older with a recorded score. It uses no HBN account or download.

| Interface | Run the study |
| --- | --- |
| Desktop | [Open the plan in Dataset builder](../docs/desktop.md#try-a-small-study) |
| Command line | `hbn workspace run examples/study.json --authorized --output data/cli-example` |
| Python | [Read into pandas](../docs/python-api.md#read-a-study-into-pandas), or run `python examples/run_study.py data/python-example` to export |
| R | [Connect and run the data-frame example](../integrations/R/README.md#read-a-study-into-r) |

Run commands from the extracted source folder or checkout after [installing the package](../docs/cli.md). Use a new destination when you rerun a study.

## Try a small public download

```sh
hbn workspace download metadata_r11_1 data/hbn-demographics --table --dry-run
```

If the size and source terms suit your study, replace `--dry-run` with `--authorized --register`. Then find the input in Dataset builder or with `hbn workspace list`.

## Adapt the workflow to your study

### Assessments and questionnaires

Use the release’s dictionary to identify the score, respondent, and missing codes. Use **Recode values…** in Filters to write a clean column while retaining the original. [HBN phenotypic guide](https://fcon_1000.projects.nitrc.org/indi/cmi_healthy_brain_network/Phenotypic.html)

Try the [preparation example](prepare_measurements.json) from a separate workspace.

```sh
hbn --runtime-dir data/prepare-state workspace add example loris examples/synthetic_measurements.csv --kind table --version example --id-column SubjectID --authorized
hbn --runtime-dir data/prepare-state workspace export data/prepared-example --input example --prepare examples/prepare_measurements.json
```

### Imaging and recordings

- **Native MRI.** Use `hbn workspace list-release nitrc_mri_r11 --ids` after signing in. Preview one archive with `hbn workspace download nitrc_mri_r11 data/mri --participant PARTICIPANT_ID --dry-run`. [Provider access](../docs/data.md#access)
- **Processed regional MRI.** Run `python -m examples.export_surface_metrics data/surface-example --authorized` for a small FreeSurfer table with demographics and acquisition site. Use `--help` for cohort and transfer limits. [Reproducible Brain Charts downloads](https://reprobrainchart.github.io/docs/get_data)
- **EEG events.** With a small saved cohort, run `hbn workspace download eeg_bids_r11 data/events --cohort cohort.json --events-only --authorized --register`. Then use the event rows as the primary table if you want to attach data from the same release. [NEMAR release and task definitions](https://www.nemar.org/dataset/on005516)

For BIDS pipelines, choose **Copy with source layout** and use `bids_files.tsv` to locate recordings and their roots. [BIDS specification](https://bids-specification.readthedocs.io/en/stable/)

### Model evaluation

Choose **Model split…** in Export or pass `--model-split` to `workspace export`. All rows for a participant receive the same assignment. Use `participant_splits.tsv` to join those assignments into your analysis or reuse them in another export.
