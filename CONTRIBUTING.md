# Contributing

If a link is broken or a release is missing, include the resource name, the release or version, and a link to the source you checked. Use made-up data in examples and bug reports.

## Update a resource

Find the existing entry in [the catalog records](hbn_dataassistant/resources/records/). Keep its ID when the same resource moves. For a new release, use a similar entry as a starting point and add the release to [catalog.json](hbn_dataassistant/resources/catalog.json). Include the source and access conditions.

A NEMAR archive move may need an edit to the linked manifest record. A new S3 bucket or DataLad owner belongs in [provider_settings.json](hbn_dataassistant/resources/provider_settings.json). If the provider changes what its service returns, look in [providers](hbn_dataassistant/providers/).

Check your edits from the project folder.

```sh
python main.py validate
```

The [documentation articles](hbn_dataassistant/resources/guide/topics.json) reuse the catalog’s source keys and resource IDs. Add verified data or methods papers to [publications.json](hbn_dataassistant/resources/guide/publications.json). Associate instrument papers with the relevant records and cite the HBN study descriptor for general study context.

Run `python -m scripts.refresh_nemar_citations` for publication dates and DOIs for pinned versions. Run `python -m scripts.refresh_resource_dates` to refresh the **Last-Modified** evidence for public files from headers. These dates describe the file served by the provider. HBN cutoff and announcement dates come from the release notes in the catalog.

To check a collection's file list for the participant archive, run `hbn --developer-mode archive update --target RESOURCE_ID --refresh`.

## Change the code

The [study controller](hbn_dataassistant/controllers/study.py) is where shared study actions belong. Keep display and input handling in the desktop or command-line code. The [Python API guide](docs/python-api.md) explains the public interface and the [command-line guide](docs/cli.md) lists the corresponding commands.

```sh
python -m pip install -e ".[gui]"
python -m unittest discover -s tests -v
```

Set `QT_QPA_PLATFORM=offscreen` if you run the desktop tests without a display.

## Maintain the participant archive

The archive uses the data folder from Settings. The repository holds the readers, commands, and reviewed public release. Locally collected evidence stays in the data folder. Published sources, restricted listings and approved clinical exports can have different access terms.

Launch `hbn gui --developer-mode` for the Catalog Updates tab and the Participants **Archive maintenance** dialog. Both use the same developer operations as `Application(developer_mode=True).maintenance` and the command-line tools. Researchers receive the bundled archive when they install an application release.

```sh
hbn --developer-mode archive update
hbn --developer-mode archive update --target metadata_r11_1 --target eeg_bids_r11 --refresh
hbn --developer-mode archive rebuild
hbn archive status
```

`update` checks sources that have no saved evidence or had a previous failure. Use `--refresh` for a new check of known sources. Add `--signed-in` for native NITRC releases that need your account. `rebuild` uses local evidence and works offline. Large S3 prefixes can take time. Cancelled or interrupted collection leaves successfully saved source observations available to the next rebuild.

```sh
hbn archive select --age 10 18 --modality MRI --modality EEG --save cohorts/example.json
hbn archive plan cohorts/example.json metadata_r11_1 rbc_freesurfer --features-only rbc_freesurfer --include-files
hbn archive download cohorts/example.json data/study-downloads metadata_r11_1 rbc_freesurfer --features-only rbc_freesurfer --authorized
```

Add table conditions with `--filter INPUT COLUMN OP VALUE` and require files or rows from a resource with `--require-resource RESOURCE_ID`. To check the contents of native archives, run `hbn --developer-mode archive inspect RELEASE_ID --release --max-mib 512 --authorized`. Rerun to continue with uninspected archives. The report counts archives that still need checking, including those without a known size. To inspect specific archives, pass participant IDs in place of `--release`. Each raw copy is deleted after inspection.

Use the file audit when the catalog is missing sizes or field names.

```sh
hbn --developer-mode archive audit metadata_r11_1 pheno_dictionary_r11 --max-mib 24 --authorized
hbn --developer-mode archive audit --public-files --per-file-mib 16 --max-mib 96 --authorized
```

The audit checks published sizes first. It transfers one file at a time into the configured data folder, stops at the byte limit, and discards each raw copy. It can read CSV and TSV headers inside ZIP or tar archives without extracting them. Add `--cohort COHORT.json` for files in a collection and `--refresh` to recheck inspected files. The audit reports files it skipped and failures from individual sources. Files in an ordinary study download stay where you saved them.

Some sources provide only an archive listing, report completion without file paths, or need an approved export. A failed or unsupported source is listed in `archive status`. Use an approved local export for clinical fields. Repository annex files may require DataLad and git-annex for transfer.

### Ship a new archive release

After an audit, run `python -m scripts.bundle_file_evidence` to prepare the public file evidence for review. The bundle contains size observations and field names, without table rows, archive member paths, or results for restricted files. Run `python -m scripts.check_nemar_documents` to verify the exact README and changelog names in the catalog’s pinned NEMAR manifests.

Refresh the public field lists with `python -m pip install 'openpyxl>=3.1,<4'` and `python -m scripts.build_catalog_fields`. The script reads public CSV and TSV headers and extracts variable names and declared types from the official Release 11 dictionary. Review reported provider errors and instrument names before committing `hbn_dataassistant/resources/catalog_fields.json`.

The assessment records link their `assessment_protocol` facts to a row in HBN’s April 2026 shared assessment workbook. Check matching names against the respondent and edition. The workbook’s sharing flag describes Release 11. Keep collection dates separate from release dates and add a new evidence field when a later workbook changes the release or layout.

To refresh the FreeSurfer reference, download a small, pinned public FreeSurfer sample and load its tables in Dataset builder. Pass the resulting `catalog-fields/rbc_freesurfer.json` from the workspace settings directory with `--freesurfer-observations`. Keep the evidence labeled as a sample because available regional measures can vary by output.

After collecting sources with `archive update`, run `hbn --developer-mode archive stage-release CANDIDATE_DIR`. Add repeated `--target RESOURCE_ID` options when reviewing a subset. Review the generated source list and make a separate approvals file for the exact observations you can redistribute. Then run `hbn --developer-mode archive bundle CANDIDATE_DIR RELEASE_DIR --approvals APPROVALS.json` and place the checked release files under [the bundled archive](hbn_dataassistant/resources/participant_archive/). Keep the source notices and manifest with the SQLite archive.

For catalog edits unrelated to approved sources, `hbn --developer-mode archive rebase-release OLD_CATALOG_DIRECTORY RELEASE_DIR` verifies that the reviewed records and their access rules still match. Use the resulting bundle to ship the same evidence with the updated catalog.

Increase `knowledge_generation` in [archive_release.json](hbn_dataassistant/resources/archive_release.json) when a release requires installations to rebuild their archive. On the next start the app verifies the packaged SQLite snapshot and rebuilds cached local evidence before switching to the new generation. A version bump alone leaves the active archive in place. The archive retains immutable snapshots so saved cohorts still have their original file evidence.
