# Desktop guide

Run `python main.py` from the project folder with Python 3.11 or newer. In **Settings**, choose a data folder on a drive with enough space for your study.

## Try a small study

This example uses three made-up participants. It runs without a provider account or data download.

1. Open **Dataset builder → Run saved study plan…** and select [examples/study.json](../examples/study.json).
2. Choose a parent folder and enter a new folder name. Check the disk estimate and use **Show Details** to see the inputs and filters. Choose **Run study plan**.
3. Open `measurements.csv` in the output folder. It contains one participant aged 8 or older with a recorded score.

![The desktop app reviewing a study plan for the included sample table](images/study-plan.png)

## Build your own study

1. **Find data.** Browse **Catalog** by data type or search for a measure. Use **Browse fields** to see documented or observed columns and **Documentation and citations** for the source, access steps, and papers.
2. **Choose participants.** In **Participants**, add availability or table filters and check the counts. Use **Export table** for a quick roster, or carry the cohort into Dataset builder.
3. **Get the inputs.** Choose **Set up download** for a resource, or download files for the cohort from **Dataset builder → Data**. Review access and disk space before downloading. For approved clinical tables, use **Import approved CSV…**.
4. **Review and export.** Load the inputs in **Filters** and apply your study criteria. In **Export**, choose the columns and table layout, use **Preview rows**, then save a folder or ZIP.

![The Catalog with a public HBN demographics table selected and its access and download details visible](images/catalog.png)

**Save study plan…** records the workflow so you can run it again. In **Data → Downloads and exports**, you can delete app-managed files. **Remove from study** leaves the files on disk.

## Choose an export layout

- **Separate tables** keeps repeated visits and respondents in their original tables.
- **Keep rows from one table** adds context to a table of trials, scans, or assessments. Choose which fields match, such as participant ID and session. The preview shows missing matches.
- **Copy with source layout** keeps BIDS paths and companion metadata together for imaging tools. Choose **List original files only** if your pipeline can read the existing files.

CSV and TSV are available by default. From the project folder, run `python -m pip install ".[gui,formats,parquet]"` to add Excel, SPSS, and Parquet.

See the [HBN data guide](data.md) for access and coverage, or open **Documentation** in the app.
