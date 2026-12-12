"""Export observed public-file sizes and schema facts for contributor review."""

import argparse
from pathlib import Path

from hbn_dataassistant.api import Application
from hbn_dataassistant.core.files import atomic_json
from hbn_dataassistant.core.identity import TOKEN
from hbn_dataassistant.participant_archive.audit.store import BUNDLED_AUDIT, file_key
from hbn_dataassistant.research.download_plan import direct_file_plan, is_public_file


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime-dir", type=Path)
    parser.add_argument("--data-dir", type=Path, help="Local data folder used for the inspection")
    parser.add_argument("--output", type=Path, default=BUNDLED_AUDIT)
    args = parser.parse_args()
    app = Application(runtime_dir=args.runtime_dir, data_dir=args.data_dir)
    evidence = {}
    for record in app.catalog.search():
        if not is_public_file(record):
            continue
        if observed := app.file_audit.direct_observation(record):
            if any(
                TOKEN.search(field.upper())
                for fields in observed.get("fields", {}).values() for field in fields
            ):
                raise ValueError(f"{record['id']} needs a fresh inspection before bundling its fields")
            file, = direct_file_plan(app.catalog, record["id"]).files
            evidence[record["id"]] = {file_key(file): observed}
    atomic_json(args.output, dict(sorted(evidence.items())))
    print(f"Wrote evidence for {len(evidence)} direct public files. Review it before publishing.")


if __name__ == "__main__":
    main()
