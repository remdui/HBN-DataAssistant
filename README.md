# HBN-DataAssistant

![Illustration of a brain scan, EEG trace, and data table](docs/images/hbn-banner.webp)

HBN-DataAssistant makes it easier to work with [Healthy Brain Network](https://fcon_1000.projects.nitrc.org/indi/cmi_healthy_brain_network/) data. Browse assessments, MRI, and EEG by release, find participants with the data you need, and build analysis-ready datasets through a desktop app, command line, or Python API.

## Start with the desktop app

1. Download and extract **Source code (zip)** from [GitHub Releases](https://github.com/remdui/HBN-DataAssistant/releases), or choose **Code → Download ZIP** on the repository page for the latest development version.
2. With Python 3.11 or later installed, open a terminal in the extracted folder and run the launcher.

   ```sh
   python main.py
   ```

   Use `python3` if that is your Python command. On first run, the launcher can download dependencies into a virtual environment. Automated headless desktop tests run on Windows, macOS and Linux.
3. Open **Catalog** to browse available data, or try the [sample study](docs/desktop.md#try-a-small-study) to filter a synthetic table and export the matching participant.

After setup, the catalog, bundled availability index, and sample study work offline. Downloading additional data requires an internet connection and may require provider approval. See the [HBN data guide](docs/data.md).

## Choose how to work

| I want to… | Start here |
| --- | --- |
| Browse data, select participants, and build a dataset | [Desktop guide](docs/desktop.md) |
| Install the Python package or run a study from a terminal | [Command-line guide](docs/cli.md) |
| Use HBN data in a Python script or notebook | [Python API](docs/python-api.md) |
| Work with HBN data in R | [R guide](integrations/R/README.md) |
| Adapt examples for assessments, MRI, or EEG | [Examples](examples/README.md) |

## Project and data licenses

HBN-DataAssistant is independent of the Child Mind Institute. The software and original documentation use the [MIT License](LICENSE). The bundled participant index and provider data follow their source terms. See [Notices](NOTICE.md) for attribution and citation information and [CITATION.cff](CITATION.cff) for citing the software.

## Contribute

See [Contributing](CONTRIBUTING.md) to report a problem or propose a change, the [developer guide](docs/development.md) to run tests, and the [changelog](CHANGELOG.md) for release highlights.
