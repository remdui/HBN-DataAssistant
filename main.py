"""Development entry point: dependency check → validation → chosen interface."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def main() -> int:
    """Launch the development checkout after checking its Python dependencies."""
    if sys.version_info < (3, 11):
        print("Python 3.11 or newer is required.", file=sys.stderr)
        return 1
    from hbn_dataassistant.cli import build_parser, run
    from hbn_dataassistant.bootstrap import ensure, BootstrapError

    args = build_parser().parse_args()
    try:
        child = ensure(
            Path(__file__).resolve().parent,
            gui=args.command in (None, "gui"),
            no_install=args.no_install,
            argv=sys.argv[1:],
        )
        if child is not None:
            return child
    except (BootstrapError, subprocess.SubprocessError, OSError, ValueError) as exc:
        print(f"Startup dependency check failed: {exc}", file=sys.stderr)
        return 1
    return run(args)


if __name__ == "__main__":
    raise SystemExit(main())
