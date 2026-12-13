# Maintainer guide

Use a separate runtime and data folder when checking upstream changes. Developer commands use `hbn --developer-mode`. The desktop equivalent is `hbn gui --developer-mode`.

## Update the catalog

1. Find the entry in [records/](../hbn_dataassistant/resources/records/). Keep its ID if the same resource moves. Add new releases and their sources in [catalog.json](../hbn_dataassistant/resources/catalog.json).
2. Edit [provider_settings.json](../hbn_dataassistant/resources/provider_settings.json) for storage or ownership changes. Change a [provider adapter](../hbn_dataassistant/providers/) if the service changes how it lists or serves files.
3. Check source, version, access, and citations. Run `hbn validate --self-test`. Update the [in-app topics](../hbn_dataassistant/resources/guide/topics.json) when research instructions change.

| Refresh | Command |
| --- | --- |
| Public field lists and release dictionary | `python -m scripts.build_catalog_fields` (requires `openpyxl`) |
| Pinned NEMAR citations | `python -m scripts.refresh_nemar_citations` |
| Public file Last-Modified dates | `python -m scripts.refresh_resource_dates` |
| Reviewed public file sizes and headers | `python -m scripts.bundle_file_evidence` |
| Sizes for a pinned DataLad repository | `python -m scripts.bundle_repository_sizes RESOURCE_ID --include-git-blobs --scratch /path/to/data` |

Keep the provider file date, HBN release announcement, and inspection date separate.

## Review participant evidence

```sh
hbn --developer-mode archive update --target metadata_r11_1 --refresh
hbn --developer-mode archive rebuild
hbn archive status
```

`update` checks missing or failed sources by default. Use `--refresh` to recheck a source and `--signed-in` where native listings require NITRC. `rebuild` uses the evidence already collected. These commands do not ship the local archive.

For sizes and headers, run `hbn --developer-mode archive audit RESOURCE_ID --max-mib 24 --authorized`. Use `--full-collection` to walk a listed collection. The audit reads ZIP directories and samples table headers through HTTP ranges when a whole file exceeds the budget. Increase both transfer limits and add `--full-contents` to scan all supported headers in an archive. Temporary downloads are discarded as each file finishes.

For the public EEG Challenge ZIPs, `python -m scripts.audit_zip_headers --data-dir /path/to/data --authorized` groups HTTP range requests for the remaining table headers. It checks each downloaded table against its ZIP checksum before recording the fields.

Use `hbn --developer-mode archive members RESOURCE_ID` to read a complete local member list. For files in a collection, pass the file key printed by the audit. For native releases use `archive inspect RELEASE_ID --release --max-mib 64 --authorized`.

The repository size manifests use Git object sizes, relative links, and annex keys. Use `--filtered` to fetch larger Git objects on demand. Check the revision and file counts before bundling. Use the same `--data-dir` for the file audit and `scripts.bundle_file_evidence`. The shipped summaries contain byte counts, formats, and field names. Keep local member maps containing participant paths out of Git unless approved through the public release review.

## Ship a reviewed archive

```sh
hbn --developer-mode archive stage-release candidate
hbn --developer-mode archive bundle candidate reviewed-release --approvals approvals.json
```

Review the candidate’s approval template against the source terms. Approve only observations you can redistribute. Keep approved public evidence with its manifest and notices under [participant_archive/](../hbn_dataassistant/resources/participant_archive/). Keep restricted data and local evidence out of Git.

After inspecting the public EEG Challenge ZIPs, use `python -m scripts.bundle_eeg_archives OUTPUT --data-dir /path/to/data --reviewer NAME`. It extends the existing reviewed bundle with recording availability confirmed against the corresponding public NEMAR release.

For a catalog change that leaves approved sources intact, `archive rebase-release OLD_CATALOG_DIRECTORY RELEASE_DIR` checks whether the reviewed bundle can carry forward. Increase `knowledge_generation` in [archive_release.json](../hbn_dataassistant/resources/archive_release.json) only when users need a rebuild. A software version bump alone leaves the active archive in place.

Validate with an empty runtime before releasing. Check that the bundled archive opens offline with `hbn archive initialize` and that a saved cohort or study can still be read. Review [the notices](../NOTICE.md) and follow the [software release guide](releasing.md) to check the packaged archive and build the release.
