"""AQUA stages.

Importing this package registers every stage, so that the pipeline can
build them from their name in the YAML configuration.  Add a new module
here and import it below to make a new check available.
"""
from . import download  # noqa: F401  pylint: disable=unused-import
from . import single_track_efficiency  # noqa: F401  pylint: disable=unused-import
from . import hf_mc_validation  # noqa: F401  pylint: disable=unused-import
from . import tpcpid  # noqa: F401  pylint: disable=unused-import

__all__ = ["download", "single_track_efficiency", "hf_mc_validation", "tpcpid"]
