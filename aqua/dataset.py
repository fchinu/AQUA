"""Data model describing the MC sample under scrutiny.

A :class:`Dataset` is the object that travels through the pipeline: every
stage receives it, may enrich it, and passes it on.  It is serialised to a
manifest so that stages can be re-run independently without querying the
Grid again.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

MANIFEST_NAME = "aqua_manifest.yml"


@dataclass
class GridFile:
    """A single AO2D file, on the Grid and (once downloaded) on disk."""

    remote: str
    run: str
    job: str
    local: Path | None = None

    @property
    def is_local(self) -> bool:
        """True if the file has been downloaded and is not empty."""
        return self.local is not None and self.local.is_file() and self.local.stat().st_size > 0

    def to_dict(self) -> dict:
        """Serialise to plain types."""
        return {"remote": self.remote, "job": self.job, "local": str(self.local) if self.local else None}

    @classmethod
    def from_dict(cls, run: str, data: dict) -> "GridFile":
        """Rebuild from :meth:`to_dict` output."""
        local = data.get("local")
        return cls(remote=data["remote"], run=run, job=data["job"], local=Path(local) if local else None)


@dataclass
class RunSample:
    """All the files belonging to a single run."""

    run: str
    files: list[GridFile] = field(default_factory=list)
    #: Results produced for this run, by the name of the stage that made them.
    results: dict[str, str] = field(default_factory=dict)

    @property
    def jobs(self) -> list[str]:
        """Job identifiers present in this run, in order."""
        return [f.job for f in self.files]

    @property
    def local_files(self) -> list[Path]:
        """Paths of the files that are available locally."""
        return [f.local for f in self.files if f.is_local]


@dataclass
class Dataset:
    """The full set of runs selected for this QA campaign."""

    input_directory: str = ""
    merged: bool = False
    runs: dict[str, RunSample] = field(default_factory=dict)
    #: Results covering the whole campaign, by the name of the stage that made them.
    results: dict[str, str] = field(default_factory=dict)

    def sample(self, run: str) -> RunSample:
        """The entry of a run, created empty if it does not exist yet."""
        return self.runs.setdefault(run, RunSample(run))

    def add(self, grid_file: GridFile) -> None:
        """Register a file, creating its run entry if needed."""
        self.sample(grid_file.run).files.append(grid_file)

    @property
    def run_numbers(self) -> list[str]:
        """Sorted list of run numbers."""
        return sorted(self.runs, key=lambda run: int(run) if run.isdigit() else run)

    @property
    def files(self) -> list[GridFile]:
        """Every file of every run."""
        return [f for run in self.run_numbers for f in self.runs[run].files]

    @property
    def is_empty(self) -> bool:
        """True if no file is registered."""
        return not any(sample.files for sample in self.runs.values())

    def to_dict(self) -> dict:
        """Serialise to plain types."""
        data: dict = {
            "input_directory": self.input_directory,
            "merged": self.merged,
        }
        if self.results:
            data["results"] = dict(self.results)
        data["runs"] = {run: self._run_to_dict(run) for run in self.run_numbers}
        return data

    def _run_to_dict(self, run: str) -> dict:
        sample = self.runs[run]
        data: dict = {"files": [f.to_dict() for f in sample.files]}
        if sample.results:
            data["results"] = dict(sample.results)
        return data

    def save(self, path: Path) -> None:
        """Write the manifest to ``path``."""
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            yaml.safe_dump(self.to_dict(), handle, default_flow_style=False, sort_keys=False)

    @classmethod
    def load(cls, path: Path) -> "Dataset":
        """Read a manifest written by :meth:`save`."""
        with open(path, "r", encoding="utf-8") as handle:
            data = yaml.safe_load(handle) or {}

        dataset = cls(
            input_directory=data.get("input_directory", ""),
            merged=bool(data.get("merged", False)),
            results=dict(data.get("results") or {}),
        )
        for run, run_data in (data.get("runs") or {}).items():
            run = str(run)
            for file_data in run_data.get("files", []):
                dataset.add(GridFile.from_dict(run, file_data))
            dataset.sample(run).results.update(run_data.get("results") or {})
        return dataset
