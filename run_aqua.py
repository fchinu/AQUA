#!/usr/bin/env python3
"""Entry point of AQUA, usable without installing the package.

    ./AQUA/run_aqua.py AQUA/configs/example.yml
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from aqua.cli import main  # noqa: E402  pylint: disable=wrong-import-position

if __name__ == "__main__":
    sys.exit(main())
