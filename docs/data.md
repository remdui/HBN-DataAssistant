# HBN data guide

The Healthy Brain Network is a Child Mind Institute study of child and adolescent development, mental health, and learning. Participants were recruited through community referrals. Check the study design when interpreting results for other populations. [HBN study descriptor](https://doi.org/10.1038/sdata.2017.181) · [Scientific data portal](https://fcon_1000.projects.nitrc.org/indi/cmi_healthy_brain_network/)

## Access

| Data | How to get it |
| --- | --- |
| Public tables, imaging, and derivatives | Find the resource in **Catalog** and review its access and terms before downloading. |
| Native archives that require NITRC | Sign in under **Settings → Provider access** and check your access to the project. |
| Full phenotypic assessments in LORIS | Apply through HBN, export the approved CSV from LORIS, then use **Dataset builder → Data → Import HBN files… → Approved LORIS table…**. |

See the [HBN access FAQ](https://fcon_1000.projects.nitrc.org/indi/cmi_healthy_brain_network/FAQ.html) and [phenotypic data and access instructions](https://fcon_1000.projects.nitrc.org/indi/cmi_healthy_brain_network/Phenotypic.html).

For CLI, Python, or R, install the `nitrc` extra to reuse a saved desktop session on the same machine. On a server, set `HBN_NITRC_USERNAME` and `HBN_NITRC_PASSWORD` through your job’s secret settings. A restricted operation names missing variables when it cannot reuse a session. Use `hbn access status --restore` to check a saved session. Public downloads and local analysis need no NITRC credentials.

## Check coverage

- **Observed** means the archive found a row, file, or provider listing. **Reported** means HBN recorded availability or completion in metadata. **Unknown** means coverage is unresolved.
- Open **Source coverage** in Participants to see the evidence used. Search **Participant field** by assessment name or column. Load a public table or import an approved file to filter on its values.
- Check the release, visit, respondent, and acquisition labels before linking rows across sources. A participant can have several records for the same measure.
- Download and export reviews show the expected size and free space. When the source gives no file size, the app shows that size as unknown.

## Keep the evidence with the export

`participants.csv` or its equivalent lists the selected cohort. `input_coverage.csv` counts the people and rows in each input. Table exports include `columns.csv` for field origins. Check `references.tsv` when source citations are available, and `provenance.json` for the selection and source versions. Recording exports include a file inventory. If you chose a primary table and attached other tables, check `join_coverage.tsv` before using the combined rows.

## Source guides

- [Assessments, data dictionaries, and LORIS](https://fcon_1000.projects.nitrc.org/indi/cmi_healthy_brain_network/Phenotypic.html)
- [HBN MRI and EEG access](https://fcon_1000.projects.nitrc.org/indi/cmi_healthy_brain_network/MRI_EEG.html)
- [HBN EEG releases and event definitions](https://neuromechanist.github.io/data/hbn/)
- [Reproducible Brain Charts MRI and FreeSurfer](https://reprobrainchart.github.io/docs/get_data)
- [HBN-POD2 diffusion MRI](https://github.com/nrdg/HBN-POD2)

Cite the HBN study and the specific distribution or processing method you used. Review the source terms before sharing data or exports. [Project notices](../NOTICE.md)
