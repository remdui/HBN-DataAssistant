# Developer guide

Run these commands from a Python 3.11 or newer virtual environment in the project folder.

```sh
python -m pip install -e ".[gui,analysis,formats,parquet]"
python -m unittest discover -s tests
hbn validate --self-test
```

On a headless machine, set `QT_QPA_PLATFORM=offscreen` for the GUI tests. Run `hbn --runtime-dir data/dev-state --data-dir data/dev-workspace gui` to use scratch settings and files.

## Find the code

| Area | Where to start |
| --- | --- |
| Public Python API | [api.py](../hbn_dataassistant/api.py) |
| Downloads, selection, and saved plans | [controllers/](../hbn_dataassistant/controllers/) |
| Table preparation, joins, and export formats | [research/](../hbn_dataassistant/research/) |
| Provider requests and file listings | [providers/](../hbn_dataassistant/providers/) |
| Participant evidence and offline queries | [participant_archive/](../hbn_dataassistant/participant_archive/) |
| User interfaces | [Desktop](../hbn_dataassistant/gui/) · [CLI](../hbn_dataassistant/cli/) · [R bridge](../integrations/R/hbn.R) |

Put shared study behavior in the controllers or research code so scripts and the desktop use the same rules. Put source definitions in the [catalog records](../hbn_dataassistant/resources/records/) and provider endpoints in [provider_settings.json](../hbn_dataassistant/resources/provider_settings.json).

When changing a workflow, exercise the normal entry point with a synthetic example. For a saved-plan change, check that a plan exported by the app still runs through the CLI. Keep examples small enough to run offline.

See [Maintainers](maintenance.md) for data and catalog changes.
