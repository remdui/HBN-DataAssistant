# Contributing

If a link is broken or a release is missing, include the resource name, the release or version, and a link to the source you checked. Use made-up data in examples and bug reports.

## Update a resource

Find the existing entry in [the catalog records](hbn_dataassistant/resources/records/). Keep its ID when the same resource moves. For a new release, use a similar entry as a starting point and add the release to [catalog.json](hbn_dataassistant/resources/catalog.json). Include the source and access conditions.

A NEMAR archive move may need an edit to the linked manifest record. A new S3 bucket or DataLad owner belongs in [provider_settings.json](hbn_dataassistant/resources/provider_settings.json). If the provider changes what its service returns, look in [providers](hbn_dataassistant/providers/).

Check your edits from the project folder.

```sh
python main.py validate
```

To check a collection's file list for the participant archive, run `hbn archive update --target RESOURCE_ID --refresh`.

## Change the code

The [study controller](hbn_dataassistant/controllers/study.py) is where shared study actions belong. Keep display and input handling in the desktop or command-line code. Use `hbn_dataassistant.api` for examples that people can run in their own scripts.

```sh
python -m pip install -e ".[gui]"
python -m unittest discover -s tests -v
```

Set `QT_QPA_PLATFORM=offscreen` if you run the desktop tests without a display.

## Maintain the participant archive

The archive uses the data folder from Settings. The repository holds the readers and commands. Generated participant evidence remains in the local data folder. Published sources, restricted listings and approved clinical exports can have different access terms.

```sh
hbn archive update
hbn archive update --target metadata_r11_1 --target eeg_bids_r11 --refresh
hbn archive rebuild
hbn archive status
```

`update` checks sources that have no saved evidence or had a previous failure. Use `--refresh` for a new check of known sources. Add `--signed-in` for native NITRC releases that need your account. `rebuild` uses local evidence and works offline. Large S3 prefixes can take time. Cancelled or interrupted collection leaves successfully saved source observations available to the next rebuild.

```sh
hbn archive select --age 10 18 --modality MRI --modality EEG --save cohorts/example.json
hbn archive plan cohorts/example.json metadata_r11_1 rbc_freesurfer --features-only rbc_freesurfer --include-files
hbn archive download cohorts/example.json data/study-downloads metadata_r11_1 rbc_freesurfer --features-only rbc_freesurfer --authorized
```

Add table conditions to the search with `--filter INPUT COLUMN OP VALUE` using registered approved inputs. Native archives can be inspected with `hbn archive inspect RELEASE_ID PARTICIPANT_ID --max-mib 64 --authorized`. Inspection reads the archive member names, keeps the evidence and deletes the temporary archive. An unknown size stops that inspection. Ordinary study downloads stay in the location you choose.

Some sources provide only an archive listing, report completion without file paths, or need an approved export. A failed or unsupported source is listed in `archive status`. Use an approved local export for clinical fields. Repository annex files may require DataLad and git-annex for transfer.
