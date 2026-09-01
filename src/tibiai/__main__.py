"""Allow `python -m tibiai` as an alias for the `tibiai` console script."""

from tibiai.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
