"""Compatibility entry point for the original source-checkout command."""

from pathlib import Path
import sys


def main() -> int:
    """Make the checkout package available when this script is run directly."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from hbn_dataassistant.index_maintenance import main as maintain_index

    return maintain_index()


if __name__ == "__main__":
    raise SystemExit(main())
