"""Run the existing capability manual validator against this checkout."""

from pathlib import Path
import sys


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from core.infra.capability_manual_cli import main

    raise SystemExit(main(["validate", *sys.argv[1:]]))
