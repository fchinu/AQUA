"""Task TPC PID, from ``o2-analysis-pid-tpc-qa-mc``.

The workflow fills, for every particle species, the numerator and denominator
of the tracking efficiency as a function of pt.  The stage then draws all the
runs of the campaign on top of each other, together with the ratio of each run
to a reference one -- which is what shows whether the runs of a production are
consistent with each other.

The colour family of a marker identifies the species, its shade the run, and
its shape the charge sign.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any
import numpy as np

from .. import plotting
from ..config import ConfigError
from ..dataset import Dataset
from ..pipeline import register_stage
from .o2_stage import O2Results, O2Stage

#: Legend label of the curve obtained from every run at once.
ALL_RUNS = "all"

@register_stage("tpc_pid")
class TPCPIDStage(O2Stage):
    """Task TPC PID, from ``o2-analysis-pid-tpc-qa-mc``."""

    workflow = "o2-analysis-pid-tpc-qa-mc"

    dependencies = (
        "o2-analysis-multcenttable",
        "o2-analysis-event-selection-service",
        "o2-analysis-propagationservice",
        "o2-analysis-pid-tpc-service"
    )

    def analyse(self, dataset: Dataset, results: O2Results) -> Dataset:
        series = {ALL_RUNS: results.dataset} if results.dataset else {}
        if not series:
            self.log.warning("Nothing to draw (is 'o2.granularity' set to 'job' only?).")
            return dataset

        if not bool(self.config.get("plot", True)):
            self.log.info("Plotting disabled, %d series analysed.", len(series))
            return dataset

        for path in self._draw(series):
            self.log.info("Wrote %s", path)
        return dataset

    # ------------------------------------------------------------------ settings

    def _range(self, key: str, default: tuple[float, float]) -> tuple[float, float]:
        """A ``[min, max]`` pair from the configuration."""
        value = self.config.get(key, list(default))
        if not isinstance(value, (list, tuple)) or len(value) != 2:
            raise ConfigError(f"'{self.name}.{key}' must be a [min, max] pair, got {value!r}")
        return float(value[0]), float(value[1])

    def _reference(self, labels: list[str]) -> str:
        """The series every other one is divided by.

        Defaults to the first one drawn: the whole dataset when it was
        analysed, the first run otherwise.
        """
        reference = self.config.get("reference", None)
        if reference is None:
            return labels[0]
        if str(reference) not in labels:
            raise ConfigError(
                f"'{self.name}.reference' is '{reference}', which is not among {labels}"
            )
        return str(reference)

    # ------------------------------------------------------------------ drawing

        
    @staticmethod
    def _get(tfile: Any, name: str) -> Any:
        """Fetch an object, failing by name rather than segfaulting on a null pointer."""
        obj = tfile.Get(name)
        if not obj:
            raise plotting.PlottingError(f"'{name}' not found in {tfile.GetName()}")
        return obj

    def _draw(self, series: dict[str, Path]) -> list[Path]:
        """Draw every series and its ratio to the reference one."""
        root = plotting.load_root()
        plotting.apply_style()

        outpath = Path(self.output_dir) / self.name
        outpath.mkdir(parents=True, exist_ok=True)  # SaveAs only warns on a missing directory

        # events
        infile = plotting.open_file(series[ALL_RUNS])
        species = ["Pi", "Ka", "Pr"]
        suffixes = ["_pion", "_kaon", "_proton"]
        axes = [[(0, 1), (0, 100)], [(0, 1.5), (0, 200)], [(0, 2), (0, 500)]]


        c_pid = root.TCanvas("c_pid", "", 1000, 500)
        c_pid_prm = root.TCanvas("c_pid_prm", "", 1000, 500)
        c_pid.Divide(3, 1)
        c_pid_prm.Divide(3, 1)
        h_species = {}
        h_species_prm = {}
        for species_name, suffix, ax in zip(species, suffixes, axes):
            h_species[species_name] = self._get(infile, f"pid-tpc-qa-mc{suffix}/signalMC/{species_name}")
            h_species_prm[species_name] = self._get(infile, f"pid-tpc-qa-mc{suffix}/signalMCprm/{species_name}")
            h_species[species_name].SetDirectory(0)
            h_species[species_name].SetTitle(f"{species_name} (all)")
            h_species_prm[species_name].SetDirectory(0)
            h_species_prm[species_name].SetTitle(f"{species_name} (primaries)")
            
        for i, (species_name, ax) in enumerate(zip(species, axes)):
            h_pad = c_pid.cd(i+1)
            # h_pad.SetLogy()
            # h_pad.SetLogx()
            x_min, x_max = ax[0]
            y_min, y_max = ax[1]
            h_pad.DrawFrame(x_min, y_min, x_max, y_max, species_name + " (all);#it{p} (GeV/#it{c});TPC d#it{E}/d#it{x} (a.u.)")
            h_species[species_name].Draw("colz same")
            h_pad = c_pid_prm.cd(i+1)
            # h_pad.SetLogy()
            # h_pad.SetLogx()
            h_pad.DrawFrame(x_min, y_min, x_max, y_max, species_name + " (primaries);#it{p} (GeV/#it{c});TPC d#it{E}/d#it{x} (a.u.)")
            h_species_prm[species_name].Draw("colz same")

        c_pid.SaveAs(str(outpath / "TPC_PID.pdf"))
        c_pid.SaveAs(str(outpath / "TPC_PID.png"))
        c_pid_prm.SaveAs(str(outpath / "TPC_PID_prm.pdf"))
        c_pid_prm.SaveAs(str(outpath / "TPC_PID_prm.png"))
        output = root.TFile(str(outpath / "QA_output.root"), "recreate")

        output.cd()
        c_pid.Write()
        c_pid_prm.Write()
        return [outpath / "QA_output.root"]

