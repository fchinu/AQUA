"""Stage registry and pipeline runner.

A stage is a self-contained step of the QA (download, preprocess, a physics
check, ...).  New stages register themselves with :func:`register_stage` and
become usable from the YAML configuration without touching this file.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path

from .config import Config, ConfigError
from .dataset import MANIFEST_NAME, Dataset
from .logger import get_logger

_REGISTRY: dict[str, type["Stage"]] = {}


def register_stage(name: str):
    """Class decorator making a stage available under ``name`` in the YAML."""

    def decorator(cls: type["Stage"]) -> type["Stage"]:
        if name in _REGISTRY:
            raise RuntimeError(f"Stage '{name}' is already registered by {_REGISTRY[name].__name__}")
        cls.name = name
        _REGISTRY[name] = cls
        return cls

    return decorator


def available_stages() -> list[str]:
    """Names of all registered stages."""
    return sorted(_REGISTRY)


@dataclass
class Context:
    """Campaign-wide settings shared by every stage."""

    label: str
    base_dir: Path
    run_list: list[int] | None
    max_runs: int | None
    dry_run: bool = False
    #: Take the results a previous run left on disk instead of producing them again.
    reuse: bool = False

    @property
    def manifest_path(self) -> Path:
        """Where the dataset manifest lives."""
        return self.base_dir / MANIFEST_NAME

    def select_runs(self, runs: list[str]) -> list[str]:
        """Apply the campaign run selection to a list of run numbers."""
        if self.run_list is not None:
            wanted = {str(run) for run in self.run_list}
            runs = [run for run in runs if run in wanted]
        if self.max_runs is not None:
            runs = runs[: self.max_runs]
        return runs


class Stage(ABC):
    """Base class for every AQUA stage."""

    name: str = "stage"

    def __init__(self, config: Config, ctx: Context):
        self.config = config
        self.ctx = ctx
        self.log = get_logger(self.name)

    @property
    def enabled(self) -> bool:
        """Whether the stage should run at all."""
        return bool(self.config.get("enabled", True))

    @property
    def output_dir(self) -> Path:
        """Directory this stage writes into."""
        return self.config.path("output", self.ctx.base_dir / self.name)

    def bind(self, pipeline: "Pipeline") -> None:
        """Hook called once every stage of the pipeline has been built.

        Stages that must cooperate use it to discover their peers -- the O2
        stages, for instance, share a single workflow execution.  Does nothing
        by default.
        """

    @abstractmethod
    def run(self, dataset: Dataset) -> Dataset:
        """Execute the stage and return the (possibly enriched) dataset."""


class Pipeline:
    """Builds and executes the sequence of stages described by the config."""

    def __init__(self, config: Config, ctx: Context, stages: list[Stage]):
        self.config = config
        self.ctx = ctx
        self.stages = stages
        self.log = get_logger("pipeline")

        for stage in stages:
            stage.bind(self)

    @classmethod
    def from_config(
        cls,
        config: Config,
        ctx: Context,
        only: list[str] | None = None,
        skip: list[str] | None = None,
    ) -> "Pipeline":
        """Instantiate the stages listed in the configuration."""
        stage_configs = config.section("stages")
        order = config.get("pipeline", stage_configs.keys())

        unknown = [name for name in order if name not in _REGISTRY]
        if unknown:
            raise ConfigError(
                f"Unknown stage(s) {unknown} in the configuration. "
                f"Available stages: {available_stages()}"
            )

        stages = []
        for name in order:
            if only and name not in only:
                continue
            if skip and name in skip:
                continue
            stages.append(_REGISTRY[name](stage_configs.section(name), ctx))

        return cls(config, ctx, stages)

    def run(self) -> Dataset:
        """Run every enabled stage in order, threading the dataset through."""
        dataset = self._initial_dataset()

        if not self.stages:
            self.log.warning("No stage selected, nothing to do.")
            return dataset

        for stage in self.stages:
            if not stage.enabled:
                self.log.info("Stage '%s' is disabled, skipping.", stage.name)
                continue

            self.log.info("=" * 60)
            self.log.info("Running stage '%s'", stage.name)
            self.log.info("=" * 60)

            try:
                dataset = stage.run(dataset)
            finally:
                # Even when a stage fails, keep what the previous ones produced:
                # re-running is expensive and the manifest is what makes it skippable.
                if not self.ctx.dry_run:
                    dataset.save(self.ctx.manifest_path)

        self.log.info("Pipeline finished. Manifest: %s", self.ctx.manifest_path)
        return dataset

    def _initial_dataset(self) -> Dataset:
        """Start from an existing manifest when one is available."""
        manifest = self.ctx.manifest_path
        if manifest.is_file():
            dataset = Dataset.load(manifest)
            self.log.info(
                "Loaded manifest %s (%d runs, %d files)",
                manifest, len(dataset.runs), len(dataset.files),
            )
            return dataset
        return Dataset()
