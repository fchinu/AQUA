"""Logging helpers shared by all AQUA components."""
from __future__ import annotations

import logging
import sys
from pathlib import Path

_FORMAT = "%(asctime)s | %(levelname)-7s | %(name)-18s | %(message)s"
_DATEFMT = "%H:%M:%S"

_configured = False


def configure(level: str = "INFO", logfile: Path | None = None) -> None:
    """Set up the root ``aqua`` logger. Safe to call more than once."""
    global _configured  # pylint: disable=global-statement

    root = logging.getLogger("aqua")
    if _configured:
        root.setLevel(level.upper())
        return

    root.setLevel(level.upper())
    root.propagate = False

    formatter = logging.Formatter(_FORMAT, datefmt=_DATEFMT)

    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(formatter)
    root.addHandler(console)

    if logfile is not None:
        logfile.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(logfile, mode="w", encoding="utf-8")
        file_handler.setFormatter(formatter)
        root.addHandler(file_handler)

    _configured = True


def get_logger(name: str) -> logging.Logger:
    """Return a logger living under the ``aqua`` namespace."""
    return logging.getLogger(f"aqua.{name}")
