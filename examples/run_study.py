"""Filter the sample HBN table and save the selected measurements."""

from pathlib import Path

from hbn_dataassistant.api import Application, Filter, Input


def main():
    """Run the example using files next to this script."""
    examples = Path(__file__).resolve().parent
    study = Application().study
    table = Input(
        name="demo",
        record_id="loris",
        path=str(examples / "synthetic_measurements.csv"),
        kind="table",
        version="example",
        id_column="SubjectID",
        missing_codes=("-999",),
    )
    data = study.prepare(inputs=[table])
    selection = study.select(
        data, filters=[Filter("demo", "Age", ">=", 8), Filter("demo", "Score", "present")]
    )
    folder = study.save(
        selection, examples.parent / "data/python-example", merge=True, copy_files=False
    )
    print(f"Saved {len(selection.participant_ids)} participant to {folder}")


if __name__ == "__main__":
    main()
