# Bundled HBN participant archive

This SQLite publication contains participant identifiers, normalized file paths, file sizes where published, and evidence about availability. The source-specific attributions, licenses, and versions are in `hbn-participant-index.manifest.json`.

- The Healthy Brain Network MRI and EEG archive listing and public participant table come from the Child Mind Institute and FCP-INDI. The HBN portal identifies [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) and [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/) subsets. Use the recorded participant permissions and the [HBN source terms](https://fcon_1000.projects.nitrc.org/indi/cmi_healthy_brain_network/MRI_EEG.html) to determine which terms apply.
- Positive acquisition counts in public Metadata R11.1 support reported availability of T1, T2, functional MRI, diffusion MRI, field maps and magnetization-transfer acquisitions. The bundle records whether HBN reported an acquisition. Individual scan paths and quality are separate evidence.
- EEG release manifests are from Shirazi et al., Child Mind Institute Healthy Brain Network, via [NEMAR](https://www.nemar.org/). The manifest includes the DOI, citation credit, and license for each release. CC BY-SA and CC BY-NC-SA observations retain the corresponding terms.
- The [EEG Foundation Challenge](https://eeg2025.github.io/data/) supplies the public 100 Hz BDF ZIPs. The archive records whether a BDF was listed for a participant also present in the corresponding public NEMAR release. The source approvals retain CC BY-SA 4.0 attribution. The original ZIP is the download unit.

The archive is distributed as a separate data component. Each source retains its applicable license and attribution.
