"""Discovery and download of the AO2D files of an MC production.

The Grid layout assumed here is::

    <input>/<run>/<job>/AO2D.root          (unmerged, one file per job)
    <input>/<run>/AOD/<chunk>/AO2D.root    (merged output)

Files are always organised by run on disk.  With ``job_by_job: true`` each
job additionally gets its own sub-directory, so that later stages can be run
either on a whole run or on a single job.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from .. import alien
from ..config import ConfigError
from ..dataset import Dataset, GridFile
from ..pipeline import Stage, register_stage

FILE_LIST_NAME = "input_files.txt"


@register_stage("download")
class DownloadStage(Stage):
    """Query the Grid for the AO2D files of a production and copy them locally."""

    def run(self, dataset: Dataset) -> Dataset:
        dataset = self._discover()
        self._assign_local_paths(dataset)

        if self.ctx.dry_run:
            self.log.info("Dry run: %d file(s) would be downloaded.", len(dataset.files))
            for grid_file in dataset.files:
                self.log.info("  %s -> %s", grid_file.remote, grid_file.local)
            return dataset

        self._download(dataset)
        self._write_file_lists(dataset)
        return dataset

    # ------------------------------------------------------------------ discovery

    @property
    def input_directory(self) -> str:
        """The Grid path of the production, without trailing slash."""
        return str(self.config.get("input")).rstrip("/")

    def _discover(self) -> Dataset:
        """List the runs and their files on the Grid."""
        alien.check_token()

        merged = bool(self.config.get("merged", False))
        file_name = str(self.config.get("file_name", "AO2D.root"))
        input_directory = self.input_directory

        dataset = Dataset(input_directory=input_directory, merged=merged)

        runs = [entry for entry in alien.ls(input_directory + "/") if entry.isdigit()]
        if not runs:
            raise ConfigError(f"No run directory found under {input_directory}")
        runs.sort(key=int)

        selected = self.ctx.select_runs(runs)
        self.log.info("Found %d run(s), %d selected: %s", len(runs), len(selected), ", ".join(selected))

        skip = self.config.int_or_none("skip_files", 0) or 0
        limit = self.config.int_or_none("files_per_run", None)
        pattern = f"AOD/*/{file_name}" if merged else f"*/{file_name}"

        # One alien_find per run, queried in parallel: they are independent, and
        # on a production with many runs they otherwise dominate the time before
        # the first byte is downloaded.  Results stay in run order.
        #
        # Deliberately not 'n_workers': these are metadata queries that move no
        # payload, so throttling them to the number of concurrent transfers --
        # which bandwidth, not latency, dictates -- only makes the wait longer.
        workers = max(1, min(int(self.config.get("discovery_workers", 8)), len(selected)))
        with ThreadPoolExecutor(max_workers=workers) as executor:
            found = dict(
                zip(selected, executor.map(
                    lambda run: self._find_run(input_directory, run, pattern, merged), selected
                ))
            )

        for run in selected:
            remote_files = found[run]
            total = len(remote_files)
            remote_files = remote_files[skip:] if skip else remote_files
            if limit is not None:
                remote_files = remote_files[:limit]

            self.log.info("Run %s: %d file(s) on the Grid, %d selected", run, total, len(remote_files))
            if not remote_files:
                self.log.warning("Run %s: no file selected (skip=%d, files_per_run=%s)", run, skip, limit)

            for remote in remote_files:
                dataset.add(GridFile(remote=remote, run=run, job=self._job_id(remote, run)))

        if dataset.is_empty:
            raise ConfigError(f"No file found under {input_directory} for the requested runs.")

        return dataset

    def _find_run(self, input_directory: str, run: str, pattern: str, merged: bool) -> list[str]:
        """The files of a single run on the Grid, filtered and sorted."""
        remote_files = alien.find(f"{input_directory}/{run}", pattern)
        return sorted(f for f in remote_files if self._keep(f, run, merged))

    def _keep(self, remote: str, run: str, merged: bool) -> bool:
        """Reject merged output when unmerged files were requested, and vice versa."""
        parts = self._relative_parts(remote, run)
        if not parts:
            return False
        return (parts[0] == "AOD") == merged

    def _relative_parts(self, remote: str, run: str) -> list[str]:
        """Path components of ``remote`` below ``<input>/<run>/``, file name excluded."""
        prefix = f"{self.input_directory}/{run}/"
        if not remote.startswith(prefix):
            return []
        return remote[len(prefix):].split("/")[:-1]

    def _job_id(self, remote: str, run: str) -> str:
        """A per-run unique identifier built from the Grid sub-path of the file."""
        parts = self._relative_parts(remote, run)
        return "_".join(parts) if parts else "0"

    # ------------------------------------------------------------------ download

    def _assign_local_paths(self, dataset: Dataset) -> None:
        """Decide where every file goes on disk."""
        job_by_job = bool(self.config.get("job_by_job", True))
        file_name = Path(str(self.config.get("file_name", "AO2D.root")))

        for grid_file in dataset.files:
            run_dir = self.output_dir / grid_file.run
            if job_by_job:
                grid_file.local = run_dir / grid_file.job / file_name
            else:
                grid_file.local = run_dir / f"{file_name.stem}_{grid_file.job}{file_name.suffix}"

    def _download(self, dataset: Dataset) -> None:
        """Copy the missing files from the Grid, in parallel."""
        overwrite = bool(self.config.get("overwrite", False))
        timeout = int(self.config.get("timeout", 1800))
        retries = int(self.config.get("retries", 2))
        n_workers = max(1, int(self.config.get("n_workers", 8)))

        pending = [f for f in dataset.files if overwrite or not f.is_local]
        already = len(dataset.files) - len(pending)
        if already:
            self.log.info("%d file(s) already present, skipping.", already)
        if not pending:
            self.log.info("Nothing to download.")
            return

        self.log.info("Downloading %d file(s) with %d worker(s)...", len(pending), n_workers)
        self.output_dir.mkdir(parents=True, exist_ok=True)

        failures: list[tuple[GridFile, Exception]] = []
        with ThreadPoolExecutor(max_workers=n_workers) as executor:
            futures = {
                executor.submit(alien.copy, f.remote, f.local, timeout, retries): f
                for f in pending
            }
            for done, future in enumerate(as_completed(futures), start=1):
                grid_file = futures[future]
                try:
                    future.result()
                    self.log.info("[%d/%d] %s", done, len(pending), grid_file.local)
                except Exception as exc:  # pylint: disable=broad-except
                    failures.append((grid_file, exc))
                    self.log.error("[%d/%d] FAILED %s: %s", done, len(pending), grid_file.remote, exc)

        if failures:
            self.log.warning("%d/%d download(s) failed.", len(failures), len(pending))
            if bool(self.config.get("fail_on_error", False)):
                raise RuntimeError(f"{len(failures)} file(s) could not be downloaded")

    # ------------------------------------------------------------------ bookkeeping

    def _write_file_lists(self, dataset: Dataset) -> None:
        """Write the ``@input_files.txt`` lists consumed by the O2 workflows."""
        all_files: list[Path] = []

        for run in dataset.run_numbers:
            local_files = dataset.runs[run].local_files
            if not local_files:
                continue
            run_dir = self.output_dir / run
            run_dir.mkdir(parents=True, exist_ok=True)
            self._write_list(run_dir / FILE_LIST_NAME, local_files)
            all_files.extend(local_files)

        if all_files:
            self._write_list(self.output_dir / FILE_LIST_NAME, all_files)
        self.log.info("%d file(s) available under %s", len(all_files), self.output_dir)

    @staticmethod
    def _write_list(path: Path, files: list[Path]) -> None:
        with open(path, "w", encoding="utf-8") as handle:
            for file_path in files:
                handle.write(f"{file_path}\n")
