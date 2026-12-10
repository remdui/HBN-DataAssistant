"""Support launching the installed application with python -m hbn_dataassistant."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
