# Contributing

If a link is broken or a release is missing, include the resource name, the release or version, and a link to the source you checked. Use made-up data in examples and bug reports.

## Update a resource

Find the existing entry in [the catalog records](hbn_dataassistant/resources/records/). Keep its ID when the same resource moves. For a new release, use a similar entry as a starting point and add the release to [catalog.json](hbn_dataassistant/resources/catalog.json). Include the source and access conditions.

A NEMAR archive move may need an edit to the linked manifest record. A new S3 bucket or DataLad owner belongs in [provider_settings.json](hbn_dataassistant/resources/provider_settings.json). If the provider changes what its service returns, look in [providers](hbn_dataassistant/providers/).

Check your edits from the project folder.

```sh
python main.py validate
```

To check a collection's file list, run `python main.py catalog check --target RESOURCE_ID --inventory` with its catalog ID. Review the result before applying an update. Rebuild the participant index when you want the new coverage to show up in cohort searches.

## Change the code

The [study controller](hbn_dataassistant/controllers/study.py) is where shared study actions belong. Keep display and input handling in the desktop or command-line code. Use `hbn_dataassistant.api` for examples that people can run in their own scripts.

```sh
python -m pip install -e ".[gui]"
python -m unittest discover -s tests -v
```

Set `QT_QPA_PLATFORM=offscreen` if you run the desktop tests without a display.

## Maintain the public index

Run `hbn-index collect` to collect public inventory and metadata. Review the coverage and source permissions in `runtime/participant-index/` before using `hbn-index bundle --approvals PATH` with a completed review file. Collection can take time for large sources.
