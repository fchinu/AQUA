"""Base class and shared runner for the stages built on an O2Physics workflow.

An :class:`O2Stage` does not run anything on its own: it *declares* the
workflows it needs.  All the declarations of a pipeline are collected by a
single :class:`O2Batch`, merged into one DPL topology and executed once, so
that asking for ten checks still reads the AO2D files once.  Each stage then
analyses the shared ``AnalysisResults.root`` in :meth:`O2Stage.analyse`.

A topology is never given more than one run: DPL keeps run-dependent state
(magnetic field, propagator, CTP configuration) that it does not rebuild
correctly on a run change, so a multi-run topology loses reconstructed tracks
while keeping every MC particle -- an efficiency biased low, with no error.
Campaign-wide numbers are the per-run results merged afterwards.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from threading import Lock
from typing import TYPE_CHECKING, Any

from .. import o2
from ..config import Config, ConfigError
from ..dataset import Dataset
from ..logger import get_logger
from ..pipeline import Context, Stage

if TYPE_CHECKING:
    from ..pipeline import Pipeline

#: The levels the topology can be run at, from the coarsest to the finest.
GRANULARITIES = ("dataset", "run", "job")

DATASET_DIR = "dataset"


@dataclass
class O2Results:
    """The ``AnalysisResults.root`` produced by the shared topology, per level."""

    #: Every run of the campaign, merged into one file.
    dataset: Path | None = None
    #: One file per run.
    runs: dict[str, Path] = field(default_factory=dict)
    #: One file per job, by run then by job.
    jobs: dict[str, dict[str, Path]] = field(default_factory=dict)

    @property
    def files(self) -> list[Path]:
        """Every results file, from the coarsest level to the finest."""
        return (
            ([self.dataset] if self.dataset else [])
            + list(self.runs.values())
            + [path for jobs in self.jobs.values() for path in jobs.values()]
        )

    @property
    def is_empty(self) -> bool:
        """True when the topology produced nothing."""
        return not self.files


@dataclass
class _Task:
    """One invocation of the topology: a set of AO2Ds and where results go.

    Only ``run`` and ``job`` levels exist: no topology is ever given more than
    one run, whatever the granularity asked for.
    """

    level: str
    aod: str
    directory: Path
    run: str | None = None
    job: str | None = None

    @property
    def label(self) -> str:
        """Name of this input in the logs."""
        return f"run {self.run}" if self.job is None else f"run {self.run}, job {self.job}"


class O2Batch:
    """The single DPL topology shared by every O2 stage of a pipeline.

    Configured by the top-level ``o2:`` section, since it belongs to no stage
    in particular.  :meth:`execute` runs at most once, whichever stage asks
    first; the others get the same results.
    """

    def __init__(self, config: Config, ctx: Context, stages: list["O2Stage"]):
        self.config = config
        self.ctx = ctx
        self.stages = stages
        self.log = get_logger("o2")
        self._results: O2Results | None = None
        self._converters: list[o2.Workflow] = []
        self._checked = False
        self._lock = Lock()

    # ------------------------------------------------------------------ settings

    @property
    def output_dir(self) -> Path:
        """Where the shared results are written."""
        return self.config.path("output", self.ctx.base_dir / "o2")

    @property
    def configuration(self) -> str | None:
        """The JSON configuration passed to every workflow, if any."""
        if not self.config.get("configuration", None):
            return None
        self.log.info("configuration: %s", self.config.path("configuration"))
        return str(self.config.path("configuration"))

    @property
    def granularity(self) -> list[str]:
        """The levels the results are produced at, coarsest first.

        A single level or a list of them: ``[dataset, run]`` gives both the
        whole campaign and every run separately.  Note that ``dataset`` is
        still *run* run by run and merged afterwards, see :meth:`_plan`.
        """
        value = self.config.get("granularity", "run")
        levels = [str(level) for level in value] if isinstance(value, (list, tuple)) else [str(value)]

        unknown = [level for level in levels if level not in GRANULARITIES]
        if unknown or not levels:
            raise ConfigError(
                f"'o2.granularity' must be one or more of {list(GRANULARITIES)}, got {value!r}"
            )
        return [level for level in GRANULARITIES if level in levels]

    @property
    def options(self) -> tuple[str, ...]:
        """Arguments of the merged topology, as opposed to those of a workflow.

        Meant for the DPL options that only make sense once the pipe is built,
        ``--pipeline <device>:<n>`` above all.  Note that ``<device>`` is the
        name of the *task* (``qa-efficiency``), not of the executable, and that
        a ``--workflow-suffix`` is part of it (``qa-efficiency_el_mu``).
        """
        return tuple(_as_list(self.config.get("options", [])))

    @property
    def workflows(self) -> list[o2.Workflow]:
        """The merged topology requested by the enabled stages."""
        declared: list[o2.Workflow] = []
        for stage in self.stages:
            if stage.enabled:
                declared.extend(stage.workflows())
        return o2.merge(declared)

    # ------------------------------------------------------------------ execution

    def execute(self, dataset: Dataset) -> O2Results:
        """Run the shared topology, once per campaign."""
        if self._results is None:
            self._results = self._execute(dataset)
        return self._results

    def _execute(self, dataset: Dataset) -> O2Results:
        workflows = self.workflows
        if not workflows:
            self.log.warning("No O2 workflow requested, nothing to run.")
            return O2Results()

        self.log.info(
            "Topology of %d workflow(s) requested by %s:",
            len(workflows),
            ", ".join(s.name for s in self.stages if s.enabled)
        )
        for workflow in workflows:
            self.log.info("  %s", workflow)

        tasks = self._plan(dataset)
        if not tasks:
            self.log.warning("No local file to analyse, has the download stage run?")
            return O2Results()

        if self.ctx.dry_run:
            for task in tasks:
                self.log.info("Dry run: would run on %s in %s", task.label, task.directory)
                self.log.info(
                    "  %s",
                    o2.build_command(workflows, task.aod, self.shm_segment_size, self.options),
                )
            if "dataset" in self.granularity:
                self.log.info(
                    "Dry run: would merge the per-run results into %s",
                    self.output_dir / DATASET_DIR / o2.RESULTS_NAME,
                )
            return O2Results()

        if any(self._reusable(task) is None for task in tasks):
            o2.check_environment(workflows)  # nothing to run, nothing to check
        return self._merge_dataset(self._run_tasks(tasks, workflows))

    def _plan(self, dataset: Dataset) -> list[_Task]:
        """Decide which topologies to run and on which files.

        The whole dataset is never handed to a single topology, even when it is
        the only level asked for: a DPL topology does not rebuild its
        run-dependent state correctly on a run change, and quietly loses
        reconstructed tracks from every run but the first.  ``dataset`` is
        therefore planned as the per-run topologies, merged by
        :meth:`_merge_dataset` once they are done.
        """
        levels = self.granularity
        tasks: list[_Task] = []
        runs = []

        for run in self.ctx.select_runs(dataset.run_numbers):
            if dataset.runs[run].local_files:
                runs.append(run)
            else:
                self.log.warning("Run %s: no local file, skipping.", run)

        for run in runs:
            sample = dataset.runs[run]
            run_dir = self.output_dir / run

            if "run" in levels or "dataset" in levels:
                file_list = o2.write_file_list(run_dir / o2.FILE_LIST_NAME, sample.local_files)
                tasks.append(_Task(level="run", run=run, aod=f"@{file_list}", directory=run_dir))

            if "job" in levels:
                for grid_file in sample.files:
                    if grid_file.is_local:
                        tasks.append(_Task(
                            level="job", run=run, job=grid_file.job,
                            aod=str(grid_file.local), directory=run_dir / grid_file.job,
                        ))

        return tasks

    def _run_tasks(self, tasks: list[_Task], workflows: list[o2.Workflow]) -> O2Results:
        """Run every topology, in parallel if asked to, and collect the results."""
        n_workers = max(1, int(self.config.get("n_workers", 1)))
        results = O2Results()
        failures: list[tuple[_Task, Exception]] = []

        pending = []
        for task in tasks:
            existing = self._reusable(task)
            if existing is None:
                pending.append(task)
            else:
                self.log.info("Reusing %s for %s", existing, task.label)
                self._collect(results, task, existing)

        if not pending:
            return results

        self.log.info("Running %d topology/topologies with %d worker(s)...", len(pending), n_workers)

        with ThreadPoolExecutor(max_workers=n_workers) as executor:
            futures = {executor.submit(self._run_task, task, workflows): task for task in pending}
            for done, future in enumerate(as_completed(futures), start=1):
                task = futures[future]
                try:
                    produced = future.result()
                except Exception as exc:  # pylint: disable=broad-except
                    failures.append((task, exc))
                    self.log.error("[%d/%d] FAILED %s: %s", done, len(pending), task.label, exc)
                    continue

                self.log.info("[%d/%d] %s -> %s", done, len(pending), task.label, produced)
                self._collect(results, task, produced)

        if failures:
            self.log.warning("%d/%d topology/topologies failed.", len(failures), len(pending))
            if bool(self.config.get("fail_on_error", False)):
                raise o2.O2Error(f"{len(failures)} O2 topology/topologies failed")

        return results

    def _reusable(self, task: _Task) -> Path | None:
        """The results of a previous run of this task, when reusing them.

        What makes ``--reuse`` worth it: the topologies are what a campaign
        spends its time on, so redrawing a figure must not re-run them.
        """
        if not self.ctx.reuse:
            return None
        existing = task.directory / o2.RESULTS_NAME
        return existing if existing.is_file() else None

    @staticmethod
    def _collect(results: O2Results, task: _Task, produced: Path) -> None:
        """File the results of one topology under the level it was run at."""
        if task.level == "run":
            results.runs[task.run] = produced
        else:
            results.jobs.setdefault(task.run, {})[task.job] = produced

    def _merge_dataset(self, results: O2Results) -> O2Results:
        """Build the campaign-wide results out of the per-run ones."""
        levels = self.granularity
        if "dataset" not in levels:
            return results

        if not results.runs:
            self.log.warning("No per-run result to merge, the dataset level stays empty.")
        else:
            target = self.output_dir / DATASET_DIR / o2.RESULTS_NAME
            if self.ctx.reuse and target.is_file():
                self.log.info("Reusing %s", target)
                results.dataset = target
            else:
                self.log.info("Merging %d run(s) into %s", len(results.runs), target)
                results.dataset = o2.merge_results(
                    [results.runs[run] for run in sorted(results.runs)], target
                )

        if "run" not in levels:
            # The per-run files were a means to the campaign-wide one: only the
            # levels that were asked for are published to the stages.
            results.runs = {}

        return results

    def _run_task(self, task: _Task, workflows: list[o2.Workflow]) -> Path:
        """Run one topology, sharing the converters discovered by the others."""
        with self._lock:
            converters = list(self._converters)

        results, needed = o2.run_workflows(
            workflows, task.aod, task.directory,
            converters=converters,
            shm_segment_size=self.shm_segment_size,
            options=self.options,
            timeout=self.config.int_or_none("timeout", None),
        )

        with self._lock:
            known = {c.key for c in self._converters}
            self._converters.extend(c for c in needed if c.key not in known)
            first = not self._checked
            self._checked = True

        if first:  # every topology has the same devices, one check is enough
            self._check_configurations(task.directory)

        return results

    def _check_configurations(self, directory: Path) -> None:
        """Warn about the configuration sections the topology never read.

        Silently ignoring them is the DPL behaviour, and it is the one mistake
        that costs a whole campaign: the workflow runs on its defaults, which
        for ``qa-efficiency`` means analysing data instead of MC.
        """
        for configuration in sorted({w.configuration for w in self.workflows if w.configuration}):
            unconsumed = o2.unconsumed_sections(configuration, directory)
            if unconsumed:
                self.log.warning(
                    "%s: no device named %s in the topology, so these section(s) are "
                    "ignored and the workflows they configure run on their defaults. "
                    "A section must be named '<task><suffix>', check 'suffixes'.",
                    configuration, ", ".join(f"'{name}'" for name in unconsumed),
                )

    @property
    def shm_segment_size(self) -> int | None:
        """Size of the shared memory segment given to the topology."""
        return self.config.int_or_none("shm_segment_size", 30000000000)


class O2Stage(Stage):
    """Base class for the stages analysing the output of an O2Physics workflow.

    Subclasses set :attr:`workflow` (and optionally :attr:`dependencies`) and
    implement :meth:`analyse`.  They never run the workflow themselves: the
    pipeline merges the declarations of every O2 stage into one topology.
    """

    #: Executable(s) this check is based on, overridable with ``workflow:``.
    workflow: str | tuple[str, ...] = ()
    #: Helper workflows the check needs, overridable with ``dependencies:``.
    dependencies: tuple[str, ...] = ()

    def __init__(self, config: Config, ctx: Context):
        super().__init__(config, ctx)
        self.batch: O2Batch | None = None

    def bind(self, pipeline: "Pipeline") -> None:
        """Share a single :class:`O2Batch` with the other O2 stages."""
        peers = [stage for stage in pipeline.stages if isinstance(stage, O2Stage)]
        if peers[0] is not self:  # the first O2 stage builds the batch for everybody
            return

        batch = O2Batch(pipeline.config.section("o2", {}), self.ctx, peers)
        for peer in peers:
            peer.batch = batch

    # ------------------------------------------------------------------ declaration

    @property
    def configuration(self) -> str | None:
        """The JSON configuration of this stage, defaulting to the shared one."""
        if self.config.get("configuration", None):
            self.log.info("configuration: %s", self.config.path("configuration"))
            return str(self.config.path("configuration"))
        return self.batch.configuration if self.batch else None

    def workflows(self) -> list[o2.Workflow]:
        """The workflows this stage contributes to the shared topology."""
        executables = _as_list(self.config.get("workflow", self.workflow))
        if not executables:
            raise ConfigError(f"Stage '{self.name}' declares no O2 workflow.")

        configuration = self.configuration
        options = tuple(_as_list(self.config.get("options", [])))
        suffixes = _as_list(self.config.get("suffixes", [""])) or [""]
        dependencies = _as_list(self.config.get("dependencies", self.dependencies))

        return [
            o2.Workflow(executable, configuration=configuration) for executable in dependencies
        ] + [
            o2.Workflow(executable, suffix=suffix, configuration=configuration, options=options)
            for executable in executables
            for suffix in suffixes
        ]

    # ------------------------------------------------------------------ execution

    def run(self, dataset: Dataset) -> Dataset:
        if self.batch is None:
            raise RuntimeError(f"Stage '{self.name}' was never bound to a pipeline.")

        results = self.batch.execute(dataset)
        if results.dataset:
            dataset.results["o2"] = str(results.dataset)
        for run, path in results.runs.items():
            dataset.sample(run).results["o2"] = str(path)

        return self.analyse(dataset, results)

    def analyse(self, dataset: Dataset, results: O2Results) -> Dataset:
        """Post-process the shared results. Does nothing by default."""
        for path in results.files:
            self.log.info("%s", path)
        return dataset


def _as_list(value: Any) -> list[str]:
    """Accept a scalar, a list or nothing where a list of names is expected."""
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [str(item) for item in value]
    return [str(value)]
