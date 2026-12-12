# HBN-DataAssistant notices

Remy Duijsens created HBN-DataAssistant as an independent research tool. The
[MIT License](LICENSE) covers the project’s software and original documentation.
See [image credits](docs/images/README.md) for the documentation illustrations and screenshots.

## Study and data credits

Thank you to the Healthy Brain Network participants, their families, and the
Child Mind Institute research team. Cite the [HBN study descriptor by Alexander
and colleagues](https://doi.org/10.1038/sdata.2017.181) and the specific dataset,
release, or processing method you use. Dataset citations are in the app’s
**Documentation** tab and in study exports.

The catalog draws on the [HBN scientific data portal](https://fcon_1000.projects.nitrc.org/indi/cmi_healthy_brain_network/),
FCP-INDI and NITRC, NEMAR and OpenNeuro, Reproducible Brain Charts, and HBN-POD2,
among other sources. The **Documentation** tab links each resource to its provider.

## Data rights

Data, provider documentation, and marks retain their respective rights and terms.
Check the source license, participant permissions, or data usage agreement
before using or sharing a dataset. HBN publishes separate terms for
[MRI and EEG](https://fcon_1000.projects.nitrc.org/indi/cmi_healthy_brain_network/MRI_EEG.html)
and [phenotypic data](https://fcon_1000.projects.nitrc.org/indi/cmi_healthy_brain_network/Phenotypic.html).
The bundled participant archive has its own
[attribution and source notices](hbn_dataassistant/resources/participant_archive/NOTICES.md).

## Software components

The desktop app uses Qt for Python (PySide6). Optional components include
keyring for credential storage and XlsxWriter, pandas, and pyreadstat/ReadStat
for table exports. Each dependency is distributed under its own license.
