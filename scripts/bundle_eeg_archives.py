"""Publish reviewed participant membership for the public 100 Hz EEG ZIPs."""

import argparse
from pathlib import Path

from hbn_dataassistant.api import Application
from hbn_dataassistant.participant_archive.bundled_eeg import publish


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--reviewer", required=True, help="Name or role of the reviewer")
    parser.add_argument("--data-dir", type=Path, help="Data folder holding the audited ZIP directories")
    parser.add_argument("--runtime-dir", type=Path)
    args = parser.parse_args()
    app = Application(runtime_dir=args.runtime_dir, data_dir=args.data_dir)
    for row in publish(app, args.destination, args.reviewer):
        print(f"{row['record_id']}: {row['linked_files']:,} participants, "
              f"{row['unmatched_participants']:,} IDs outside the reviewed release")


if __name__ == "__main__":
    main()
