# Desktop guide

Run `python main.py` from the extracted source folder with Python 3.11 or later. See the [README](../README.md#start-with-the-desktop-app) for download and setup. In **Settings**, choose a **Research data folder** on a drive with enough space for your study. If Qt reports a missing library on Linux, see [Qt’s Linux requirements](https://doc.qt.io/qt-6/linux-requirements.html).

The default catalog follows the installed package, even when the checkout is moved.
Existing custom catalog and research data paths are kept. If a custom catalog is no
longer available, use `python main.py --developer-mode settings set --catalog-dir
PATH` with the correct catalog directory (use `hbn_dataassistant/resources` from
the source checkout to restore the bundled catalog). Moving research data is a
separate operation: update the research data folder and re-register inputs whose
absolute paths have changed.

## Try a small study

This example uses three made-up participants. It runs without a provider account or data download.

1. Open **Dataset builder → Run saved study plan…** and select [examples/study.json](../examples/study.json).
2. Choose a parent folder and enter a new folder name. Check the disk estimate and expand **Show Details…** to see the inputs and selection settings. Choose **Run study plan**.
3. Open `measurements.csv` in the output folder. It contains one participant aged 8 or older with a recorded score.

![The desktop app reviewing a study plan for the included sample table](images/study-plan.png)

## Build your own study

1. **Find data.** Browse **Catalog** by data type or search for a measure. Use **Browse fields** to see documented or observed columns and **Documentation and citations** for the source, access steps, and papers.
2. **Choose participants.** In **Participants**, add availability or table filters and run the search. Use **Export table…** for a quick roster, or choose **Choose HBN data…** to carry the selection into Dataset builder.
3. **Get the inputs.** Open **Set up download…** from a Catalog resource or **Download HBN data…** from Dataset builder. Review files, access, and disk space before downloading. For approved clinical tables, choose **Data → Import HBN files… → Approved LORIS table…**.
4. **Review and export.** Load the selected inputs in **Filters** and apply your study criteria. In **Export**, choose the columns and table layout, use **Preview rows…**, then save a folder or ZIP.

![The Catalog with a public HBN demographics table selected and its access and download details visible](images/catalog.png)

In **Filters**, choose **Find more data…** to search for additional downloads for the current participants. The download form uses your study selection, and you can adjust the scope for that download.

**Save study plan…** records the workflow so you can run it again. In **Data → Downloads and exports**, you can delete app-managed files. **Remove from study** leaves the files on disk.

## Choose files and participants

The download form asks what files you want and whose files to include. For FreeSurfer, choose measurement tables, participant folders, or template-space surfaces. **All participant outputs** includes all of these. Raw MRI is a separate Catalog resource.

Use **Everyone with these files**, **Choose participant IDs**, or **Find participants by criteria…**. To reuse a group later, choose **Save selection…** in Participants. The saved group is also called a cohort.

Some providers link to other datasets from a repository. **Files listed in this repository** covers its own files. Related datasets are available through their own sources.

## Follow a download

**Downloads** shows the current filename, overall progress, and a time estimate when file sizes and transfer speed are known. Hover over a filename in the file list to see its full relative path. Keep browsing and use **Add download…** or a Catalog resource to queue more data. Jobs run in order. **Remove from queue** drops a waiting job before it writes anything.

The download review shows the bytes still needed and the free space on the selected drive. **At least** means some file lengths are unknown. Catalog sizes describe the published files. ZIP contents can also show unpacked size, which matters if you plan to extract them.

Close the Downloads window to keep working while transfers run. **Stop download** ends the active transfer. **Retry** verifies and reuses completed files. For a finished study plan, choose **Open export folder**. Finished jobs stay in the list for this session, and files on disk are listed under **Data → Downloads and exports**.

## Review one participant

Double-click a result in **Participants** or select it and choose **Open participant…**. You can also search by an exact ID for a participant with local data.

- **Measurements** shows source tables and individual observations. Use the observation picker to compare visits, respondents, or scans. Double-click a value to read it in full.
- **Local files** lists linked recordings and packages. Open the containing folder or choose **View archive contents…** to see a local archive’s file list without extracting it.
- **HBN sources** separates published evidence from local data. Select a source to see its access and review a download for this participant.

Select a listed public archive and choose **Review this archive…** to download just that file. Keep the download folder and its receipt to reuse the file in another review.

**Export case ZIP…** saves the participant’s tables, availability evidence, file references, and any archive contents you reviewed. Choose **Use in Dataset builder** when you need copies of the recordings with your export.

[Case view with a synthetic assessment](images/participant-case.png)

## Choose an export layout

- **Separate tables** keeps repeated visits and respondents in their original tables.
- **Keep rows from one table** adds context to a table of trials, scans, or assessments. Choose which fields match, such as participant ID and session. The preview shows missing matches.
- **Copy with source layout** keeps BIDS paths and companion metadata together for imaging tools. Choose **List original files only** if your pipeline can read the existing files.

CSV and TSV are available by default. To add Excel, SPSS, Parquet, and RDS, run `python -m pip install ".[gui,formats,parquet,rds]"` from the source folder in the environment you use for the desktop app. If the launcher created `.venv`, use that environment’s Python. See [setting up a virtual environment](development.md).

See the [HBN data guide](data.md) for access and coverage, or open **Documentation** in the app.
