# HBN-DataAssistant

HBN-DataAssistant helps you put together a dataset for a study using the [Healthy Brain Network](https://fcon_1000.projects.nitrc.org/indi/cmi_healthy_brain_network/Data.html). You can look for participants with the data you need, download selected files, and combine them with tables you already have permission to use.

## Open the app

Open a terminal in the project folder and run this command with Python 3.11 or newer.

```sh
python main.py
```

The desktop app runs on Windows and Linux. The launcher can install the required packages on first use.

Open **About** for the software version, copyright, license and acknowledgments.

1. Open **Catalog** and choose a group such as **MRI**, **EEG and eye tracking**, or **Phenotypic assessments**. Select a resource to see its measurements, provider, and access conditions. Use **Browse fields** to search its published or observed columns.
2. Select **Set up download** to get a whole published collection. For a curated study, start with **Find participants** on a resource, or use **Participants → Add filter**. Combine required measurements and fields from HBN tables, then choose what to download for the matching cohort.
3. Use **Keep selected rows** to work with a small subset. In **Filters**, load your inputs and search for any column to add a condition. In **Export**, search for the columns you need and save the result to a new folder.

Open **Documentation** for HBN study design, assessment and imaging guides, access steps, release notes, and papers. It works offline. Every Catalog entry has a **Documentation and citations** button that leads to the relevant source pages and published references. The [examples](examples/README.md) include a desktop walkthrough and a scripted synthetic study.

The download picker shows the full catalog, including resources that need an account. For native MRI or EEG archives, the app offers NITRC sign-in when required. For LORIS tables, it offers the provider and an approved CSV import. The public demographics table is under **Phenotypic assessments → Demographics**.

Use **Settings → Dataset visibility** to hide LORIS datasets without an imported table or NITRC datasets before access is confirmed. Both groups are shown on a fresh install.

Open **Dataset builder → Data → Downloads and exports** to delete a download or export created by the desktop app. **Remove from study** leaves the files on disk.

## License and credits

HBN-DataAssistant is copyright © 2026 Remy Duijsens and is released under the [MIT License](LICENSE). HBN data and the bundled participant archive are governed by their source terms. See the [project notices](NOTICE.md) for attribution and links.

## Provider access

Open **Settings → Provider access** to sign in to NITRC, register an account, or request project access. The app remembers the NITRC session in the OS credential store when available. The command line and Python can use that same session. For clinical data, request LORIS access through HBN, export the approved CSV in LORIS, and choose **Import approved CSV…**.

**Dataset builder → Access details…** lists restricted resources and clinical inputs to obtain. Cohort, download, and export reviews show which counts came from a provider’s release table and which came from matching participant IDs. Select a NITRC release and choose **Check selected release listing** to count IDs from its public archive listing when available. A release total does not establish how many additional files a study would gain.

## Use it in a script

- **Command line.** The [command-line guide](docs/cli.md) covers discovery, filters, exports, saved plans, and maintenance.
- **Python.** Install from this folder with `python -m pip install .`. The [Python API guide](docs/python-api.md) starts with a study workflow and covers the developer API.
- **R.** The [R setup guide](integrations/R/README.md) shows how to use the Python package from R and open the exported CSV.

For native MRI and EEG, install with `python -m pip install ".[nitrc]"` to use a saved desktop session from a command-line or Python environment on the same machine. On a server or in an automated job, provide `HBN_NITRC_USERNAME` and `HBN_NITRC_PASSWORD` through your job’s secret settings. The app uses those credentials when it needs a NITRC session and keeps that session in memory. Restricted commands name any missing variables when there is no saved session. Public downloads and local analysis need no NITRC credentials. See the [one-participant MRI example](examples/README.md#native-mri-from-the-command-line-or-python).

## Before you use the export

The export includes participant IDs, your selected tables, and `provenance.json`. Check **Input coverage** before exporting. The same counts are written to `input_coverage.csv` using the rows in your export. `references.tsv` links the data sources and their publications to the input versions you used. Use **Edit table setup** to change the identifier column or missing-value codes for a registered table. The release dictionaries are in **Catalog → Phenotypic assessments → Assessment access**.

Field lists identify their evidence and version. Public headers show the original column names. A prepared study shows the fields available to filters and export. Approved local tables and downloaded derivatives add their observed field lists as you use them.

The download review uses provider sizes and earlier inspections. In **Participants**, you can preview inspected fields before loading a public table’s values for offline filtering. HBN’s public demographics table also reports session and task completion. Use the archive’s file evidence to check which recordings are actually available. [HBN MRI and EEG guide](https://fcon_1000.projects.nitrc.org/indi/cmi_healthy_brain_network/MRI_EEG.html)

Keep separate tables to preserve every assessment or visit. Choose **Keep only assessment rows that pass the table filters** to restrict rows in filtered tables. When you need a single analysis table, merge by participant or explicitly choose matching fields such as visit and informant. `columns.csv` traces the exported columns to their inputs and documented fields.

Recording inputs create a `file_inventory.csv` with source paths, session and acquisition labels, and paths to any copies. For recognized BIDS inputs, `bids_files.tsv` identifies the selected recordings and their roots. Copies that preserve the original layout carry shared BIDS metadata for downstream tools. [Export workflow examples](examples/README.md#exports-for-different-studies)

In **Dataset builder → Export**, choose CSV, TSV, Excel (`.xlsx`), SPSS (`.sav`), or Parquet. Install `python -m pip install ".[gui,formats,parquet]"` to add the optional writers to the desktop app. Parquet keeps source text codes as text and stores prepared numbers as numeric values. Excel splits tables that exceed its worksheet limits and uses a shared `export_row` key to link them. SPSS exports include `spss_variables.tsv` to map SPSS variable names back to the original headers. See **Documentation → Open the export in your software** for import guides.

Use **Keep rows from one table** to attach demographics, visit scores, or quality ratings to each row in a task or scan table. **Preview rows** shows the result and its match counts before you save it. You can load the same result directly as a [Python DataFrame](docs/python-api.md#work-with-a-dataframe) or an [R data frame](integrations/R/README.md#work-with-a-data-frame).

Save a folder or a ZIP. The root `participants` table lists each selected ID. Link it to the assessment tables or the per-file inventory by `participant_id`. Choose **Copy with source layout** for BIDS and FreeSurfer tools, or **Copy into participant folders** for case review. Both retain original acquisition names and paths, including repeats. Extract ZIPs before pointing an imaging pipeline at their contents.

Catalog and Documentation show separate dates for HBN release events, pinned NEMAR versions, reported file modifications and local checks where available. Assessment entries also show the protocol period, respondent and Release 11 sharing status from HBN’s April 2026 inventory.

Use **Save study plan** to keep the selected participants, input paths, and fingerprints for the tables and recording inventory. The inventory check uses filenames, sizes, and modification times. **Run saved study plan** in Dataset builder lets you review the inputs and disk space, then export to a new folder. From the command line, run `hbn workspace run study.json --authorized`.

For machine learning, choose **Model split…** in Export. The app keeps each person's visits and recordings together, can hold out a recorded group such as a scanner site, and includes the assignments and coverage in the dataset. [Model evaluation example](examples/README.md#prepare-a-cohort-for-model-evaluation)

Participant availability depends on what has been indexed. An unknown entry means there is no evidence in the loaded index. Obtain restricted clinical tables through your approved access and keep them on approved storage.

The availability picker shows counts for observed files or rows and acquisitions reported in HBN’s public metadata. Turn off **Include availability reported by HBN** if you need to require observed evidence. If a measurement has no indexed evidence, use **Add filter → Resource availability** to check an exact public file listing.

Open **Participants → Add filter → Participant field** to search available tables and published assessment dictionaries. Try **IQ** or `WISC_FSIQ`. WISC, WASI, WAIS and KBIT scores are separate measures. For a restricted assessment, use **View access and import** to register an approved LORIS CSV. The imported columns can then be filtered locally.

Public field values are available offline once you load their table. Open **Source coverage** to see how participant availability was established for each source.

When importing an approved table, choose its text encoding and delimiter if the header does not display as expected. In **Dataset builder → Filters**, use **Recode values…** to make a new column from exact codes in a release-specific dictionary. Saved study plans keep the preparation steps with the input version. [Preparation example](examples/README.md#prepare-a-coded-assessment)

See [Contributing](CONTRIBUTING.md) to report a moved file, add a release, or change the code.

## The offline participant archive

The software includes a reviewed public SQLite archive with participant IDs, file locations, and known file sizes. The desktop app prepares it on first launch, so you can browse it offline. **More filters → Observed in participant archive** narrows the Catalog to resources with participant evidence. For an eligible resource outside the archive, **Check participant availability** reads its published file listing when you search, without downloading the recordings. **Source coverage** shows what the offline archive has verified. [Archive attribution and source terms](hbn_dataassistant/resources/participant_archive/NOTICES.md)

- **Find participants first.** A data availability filter can specify a modality or a particular recording or measurement. A participant bundle establishes availability of the bundle. A scan filter uses evidence of the scan itself. Use **Participant field** to filter on any field in a supported HBN table. The editor offers observed codes for fields with a short list of values and shows the observed range for numbers and ISO dates. **Load table from HBN** stores the selected public table for offline queries.
- **Export a participant table.** In **Participants**, use **Export table** to save the current results or everyone in the archive as CSV or TSV. Add fields from public tables, dataset membership, observed measurements, or measurements reported by HBN. Observed and reported measurements have separate columns. A `1` means the archive has that kind of evidence. A blank, or an optional `0`, means evidence is unavailable. Repeated public values that disagree are left blank. The same export is available through `hbn archive export --help` and `app.archive.export_participants(...)`.
- **Work with HBN data you already have.** Use **Import HBN files** for an existing HBN download or an approved LORIS export. Compatible downloads made in the app join the study automatically. Under **Filters**, **Find more data** carries the current selection into a new download review.

See [archive maintenance](CONTRIBUTING.md#maintain-the-participant-archive) for commands to rebuild the archive, preview exact filenames, and inspect an authorized archive without keeping the downloaded copy.

## Review space before downloading

Download and export reviews show the estimated bytes and free space at the chosen destination. Sizes the provider cannot establish are shown as unknown. Use `hbn workspace estimate study.json` for a study-wide estimate. Add `--probe-sizes` to check a bounded number of missing sizes from provider headers.

For JSON study plans, set `"temporary": true` on a download consumed by an explicit study input. The app removes those bytes after reading the source, or after export if the dataset includes file copies. Inventories keep the relative filenames, source versions, and sizes. The local path is blank for files removed after inspection. Ordinary downloads keep their receipts and remain reusable. [Temporary study inputs](examples/README.md#temporary-study-downloads)
