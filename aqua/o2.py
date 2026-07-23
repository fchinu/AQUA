"""Execution of O2Physics (DPL) workflows.

Most QA checks are different analyses of the *same* AO2D files, so AQUA never
runs one workflow per check: the stages only declare the workflows they need
and all of them are piped into a single DPL topology, which reads the input
once and fills a shared ``AnalysisResults.root``.

The data model of a production is often older than the one the workflows
expect.  Instead of asking the user to list the right converters, the topology
is retried with the converter the DPL error message asks for, until it runs.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .logger import get_logger

logger = get_logger("o2")

RESULTS_NAME = "AnalysisResults.root"
FILE_LIST_NAME = "input_files.txt"

# Dumped by the topology in its working directory: the options every device
# really ran with, hence the list of the devices that were in it.
DPL_CONFIG_NAME = "dpl-config.json"

#: What merges the per-run results into a campaign-wide one.
MERGE_TOOL = "hadd"

# Marker printed by the AOD reader when the production predates a table version.
_MISSING_TREE = "Couldn't get TTree \"DF_"

# Table version found in the AO2D -> workflow converting it to the current one.
CONVERTERS = {
    "bc_001": "o2-analysis-bc-converter",
    "run2bcinfo_001": "o2-analysis-run2bcinfos-converter",
    "collision_001": "o2-analysis-collision-converter",
    "fdd_001": "o2-analysis-fdd-converter",
    "hmpid_001": "o2-analysis-hmpid-converter",
    "mccalolabel_001": "o2-analysis-calo-label-converter",
    "mccollision_001": "o2-analysis-mccollision-converter",
    "mcparticle_001": "o2-analysis-mc-converter",
    "mfttrack_001": "o2-analysis-mft-tracks-converter",
    "trackextra_001": "o2-analysis-tracks-extra-converter",
    "trackextra_002": "o2-analysis-tracks-extra-v002-converter",
    "v0_001": "o2-analysis-weak-decay-indices",
    "v0_v002": "o2-analysis-v0converter",
    "zdc_001": "o2-analysis-zdc-converter",
}


class O2Error(RuntimeError):
    """Raised when a DPL topology cannot be built or fails for good."""


@dataclass(frozen=True)
class Workflow:
    """A single O2Physics executable and the options it is invoked with."""

    executable: str
    suffix: str = ""
    configuration: str | None = None
    options: tuple[str, ...] = ()

    @property
    def key(self) -> tuple[str, str]:
        """Identity of the workflow inside a topology.

        The suffix is part of it: the same executable may legitimately appear
        twice, e.g. once per event selection.
        """
        return (self.executable, self.suffix)

    @property
    def label(self) -> str:
        """Human readable name, used in the logs."""
        return f"{self.executable}{self.suffix}"

    @property
    def command(self) -> str:
        """The command running this single workflow."""
        parts = [self.executable, "-b"]
        if self.suffix:
            parts += ["--workflow-suffix", self.suffix]
        if self.configuration:
            parts += ["--configuration", f"json://{self.configuration}"]
        parts += list(self.options)
        return " ".join(parts)


def merge(workflows: list[Workflow]) -> list[Workflow]:
    """Drop the workflows requested more than once, keeping the first order."""
    seen: set[tuple[str, str]] = set()
    merged = []
    for workflow in workflows:
        if workflow.key in seen:
            continue
        seen.add(workflow.key)
        merged.append(workflow)
    return merged


def check_environment(workflows: list[Workflow]) -> None:
    """Fail early and clearly if some workflow is not in the PATH."""
    missing = sorted({w.executable for w in workflows if shutil.which(w.executable) is None})
    if missing:
        raise O2Error(
            f"Workflow(s) {missing} not found in PATH. Enter the O2Physics "
            "environment before running AQUA (e.g. 'alienv enter O2Physics/latest')."
        )


def build_command(
    workflows: list[Workflow],
    aod: str,
    shm_segment_size: int | None,
    options: tuple[str, ...] = (),
) -> str:
    """Pipe every workflow into a single topology reading ``aod``.

    ``options`` are arguments of the topology as a whole rather than of one
    workflow (``--pipeline``, ...).  The last executable of the pipe is the one
    that actually runs the merged topology, so they belong at the very end.
    """
    if not workflows:
        raise O2Error("Cannot build an empty DPL topology.")

    command = " | ".join(w.command for w in workflows)
    command += f" --aod-file {aod}"
    if shm_segment_size:
        command += f" --shm-segment-size {shm_segment_size}"
    if options:
        command += " " + " ".join(options)
    return command


def run_workflows(
    workflows: list[Workflow],
    aod: str,
    output_dir: Path,
    converters: list[Workflow] | None = None,
    shm_segment_size: int | None = None,
    options: tuple[str, ...] = (),
    timeout: int | None = None,
    log_name: str = "o2.log",
) -> tuple[Path, list[Workflow]]:
    """Run the topology in ``output_dir``, adding converters on demand.

    ``converters`` seeds the list of converters to prepend (those already known
    to be needed for this production).  Returns the path of the produced
    ``AnalysisResults.root`` together with the converters that were needed, so
    that the caller can reuse them for the next input.
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    log_path = output_dir / log_name
    needed = list(converters or [])

    # One extra attempt per known converter is more than any sane production needs.
    for _ in range(len(CONVERTERS) + 1):
        command = build_command(needed + workflows, aod, shm_segment_size, options)
        logger.debug("exec: %s", command)

        try:
            with open(log_path, "w", encoding="utf-8") as log_file:
                completed = subprocess.run(  # pylint: disable=subprocess-run-check
                    command, shell=True, stdout=log_file, stderr=log_file,
                    cwd=output_dir, timeout=timeout,
                )
        except subprocess.TimeoutExpired as exc:
            raise O2Error(f"Topology timed out after {timeout}s, see {log_path}") from exc

        if completed.returncode == 0:
            results = output_dir / RESULTS_NAME
            if not results.is_file():
                raise O2Error(f"Topology succeeded but produced no {RESULTS_NAME} in {output_dir}")
            return results, needed

        converter = _missing_converter(log_path.read_text(encoding="utf-8", errors="replace"))
        if converter is None:
            raise O2Error(f"Topology failed (exit {completed.returncode}), see {log_path}")

        converter = Workflow(converter, configuration=_shared_configuration(workflows))
        if converter.key in {c.key for c in needed}:
            raise O2Error(
                f"Topology still fails with {converter.executable} in it, see {log_path}"
            )

        needed = _supersede(needed, converter)
        needed.append(converter)
        logger.warning("Missing table in %s, retrying with %s", aod, converter.executable)

    raise O2Error(f"Gave up adding converters for {aod}, see {log_path}")


def _missing_converter(log_text: str) -> str | None:
    """The converter the DPL log is asking for, if that is why it failed."""
    if _MISSING_TREE not in log_text:
        return None

    tree = log_text.split(_MISSING_TREE, 1)[1].split('"')[0].split("/")[-1]
    version = tree.split("O2", 1)[-1]
    converter = CONVERTERS.get(version)
    if converter is None:
        logger.error("No converter known for table '%s'.", tree)
    return converter


def _supersede(converters: list[Workflow], new: Workflow) -> list[Workflow]:
    """Drop the converter the new one replaces (a v002 supersedes its v001)."""
    if "002" not in new.executable:
        return converters
    older = new.executable.replace("002", "001")
    return [c for c in converters if c.executable != older]


def unconsumed_sections(configuration: str | Path, output_dir: Path) -> list[str]:
    """Sections of ``configuration`` that no device of the topology read.

    DPL matches a section of the JSON to the name of a *device*, and a
    ``--workflow-suffix`` is part of that name (``qa-efficiency_el_mu``).  A
    section named after a device the topology does not contain is dropped
    without a word, and the device it was meant for silently runs on the
    defaults of the workflow -- a QA that looks like it ran but answers a
    different question.  Comparing the file against the ``dpl-config.json``
    the topology dumped is what turns that into a warning.
    """
    try:
        with open(configuration, encoding="utf-8") as handle:
            wanted = json.load(handle)
        with open(output_dir / DPL_CONFIG_NAME, encoding="utf-8") as handle:
            used = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        logger.debug("Cannot check %s against %s: %s", configuration, DPL_CONFIG_NAME, exc)
        return []

    if not isinstance(wanted, dict) or not isinstance(used, dict):
        return []
    return sorted(set(wanted) - set(used))


def _shared_configuration(workflows: list[Workflow]) -> str | None:
    """The configuration file to give to an auto-added converter."""
    for workflow in workflows:
        if workflow.configuration:
            return workflow.configuration
    return None


def merge_results(sources: list[Path], target: Path, log_name: str = "merge.log") -> Path:
    """Merge ``AnalysisResults.root`` files into ``target``.

    This is how the numbers of a whole campaign are obtained, rather than by
    handing every run to a single topology: a DPL topology initialises its
    run-dependent state (magnetic field, propagator, CTP configuration) for the
    first run it meets and does not rebuild it correctly on a run change, which
    silently drops reconstructed tracks -- the MC denominators are unaffected,
    so the efficiency comes out too low.  Merging afterwards is exact.
    """
    if not sources:
        raise O2Error("Nothing to merge.")
    if shutil.which(MERGE_TOOL) is None:
        raise O2Error(
            f"'{MERGE_TOOL}' not found in PATH. Enter the O2Physics environment "
            "before running AQUA (e.g. 'alienv enter O2Physics/latest')."
        )

    target.parent.mkdir(parents=True, exist_ok=True)
    log_path = target.parent / log_name
    command = [MERGE_TOOL, "-f", str(target), *(str(source) for source in sources)]
    logger.debug("exec: %s", " ".join(command))

    with open(log_path, "w", encoding="utf-8") as log_file:
        completed = subprocess.run(  # pylint: disable=subprocess-run-check
            command, stdout=log_file, stderr=log_file,
        )

    if completed.returncode != 0:
        raise O2Error(f"{MERGE_TOOL} failed (exit {completed.returncode}), see {log_path}")
    return target


def write_file_list(path: Path, files: list[Path]) -> Path:
    """Write the ``@list.txt`` accepted by ``--aod-file``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        for file_path in files:
            handle.write(f"{file_path}\n")
    return path
