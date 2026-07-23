"""AQUA - A QUality Assurance framework for ALICE MC productions."""

__version__ = "0.1.0"

from .config import Config, ConfigError
from .dataset import Dataset, GridFile, RunSample
from .pipeline import Context, Pipeline, Stage, available_stages, register_stage

__all__ = [
    "Config",
    "ConfigError",
    "Context",
    "Dataset",
    "GridFile",
    "Pipeline",
    "RunSample",
    "Stage",
    "available_stages",
    "register_stage",
]
