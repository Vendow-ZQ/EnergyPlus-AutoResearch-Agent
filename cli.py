"""Keep the original command-line entry point available."""

from .ui.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
