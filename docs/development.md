# Developer guide

The repository intentionally ships reviewed, prebuilt HBN knowledge. Researchers
can initialize the participant archive offline, without querying providers or
rebuilding the index. The generated inventories are also included. To obtain
only the current revision rather than all historical binary versions, use:

```sh
git clone --depth 1 https://github.com/remdui/HBN-DataAssistant.git
```

A shallow clone still includes all current resources. Use a full clone when
working with history, or run `git fetch --unshallow` when needed. Do not rewrite
shared history just to reduce the size of an ordinary update.

From the project folder, create a virtual environment with Python 3.11 or later.

```sh
python -m venv .venv
```

Activate it with `source .venv/bin/activate` on Linux or `.venv\Scripts\Activate.ps1` in PowerShell. You can also run the environment's Python directly at `.venv/bin/python` or `.venv\Scripts\python.exe`. Install the project and run the suite.

```sh
python -m pip install -e ".[gui,analysis,formats,parquet]"
python -m unittest discover -s tests
hbn validate --self-test
python scripts/check_distribution.py --source-only
```

The CI matrix exercises Linux, macOS and Windows with Python 3.11 and 3.12.
The full suite includes actual Qt window construction, showing the window,
navigation, filtering and export controls. It uses Qt's offscreen platform,
not a real desktop session. The Python and CLI smoke test runs the public
API and installed command on the same synthetic example in isolated
temporary workspaces. Run it locally after installing the extras:

```sh
python scripts/smoke_interfaces.py
```

On each operating system, the Python 3.12 job also installs R and exercises
the real reticulate bridge and example. With R and its `reticulate` and
`jsonlite` packages installed, and the intended Python environment activated:

```sh
Rscript scripts/smoke_r.R
```

On a headless machine, set `QT_QPA_PLATFORM=offscreen` for the GUI tests. On Linux, see the [test workflow](../.github/workflows/tests.yml) for the Qt system packages installed on Ubuntu. Run `hbn --runtime-dir data/dev-state --data-dir data/dev-workspace gui` to use scratch settings and files.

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

See the [maintainer guide](maintenance.md) for data and catalog changes and the [release guide](releasing.md) for versioning and packaging.
