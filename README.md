# HBN-DataAssistant

![Illustration of a brain scan, EEG trace, and data table](docs/images/hbn-banner.webp)

Build research datasets from the [Healthy Brain Network](https://fcon_1000.projects.nitrc.org/indi/cmi_healthy_brain_network/). Find assessments, MRI, and EEG, select participants, and export the tables and recordings you need for analysis.

## Get started

Download or clone this repository and open a terminal in its folder. With Python 3.11 or newer on Windows or Linux, run the launcher.

```sh
python main.py
```

Use `python3` if that is your Python command. The launcher can install the desktop dependencies on first use.

Open **Catalog** to browse data or try the [five-minute desktop example](docs/desktop.md#try-a-small-study) with a sample table. The catalog and bundled participant archive work offline.

## Choose how to work

| I want to… | Start here |
| --- | --- |
| Browse data, select participants, and build a dataset | [Desktop guide](docs/desktop.md) |
| Check access, data availability, and citations | [HBN data guide](docs/data.md) |
| Run a study from the terminal | [Command-line guide](docs/cli.md) |
| Use HBN data in a Python script or notebook | [Python API](docs/python-api.md) |
| Work with HBN data frames in R | [R guide](integrations/R/README.md) |
| Try a sample study | [Examples](examples/README.md) |

## Contribute

See [Contributing](CONTRIBUTING.md) to report an issue, the [developer guide](docs/development.md) to change the app, and the [maintainer guide](docs/maintenance.md) to update sources and ship the archive.

HBN-DataAssistant is independent of the Child Mind Institute. Copyright © 2026 Remy Duijsens. The software is [MIT licensed](LICENSE). See [Notices](NOTICE.md) for the data terms, credits, and citations.
