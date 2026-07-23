"""Single track reconstruction efficiency, from ``o2-analysis-qa-efficiency``.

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

from .. import plotting
from ..config import ConfigError
from ..dataset import Dataset
from ..pipeline import register_stage
from .o2_stage import O2Results, O2Stage

DIRECTORY = "qa-efficiency/EfficiencyMC"
HISTOGRAM = "ITS-TPC_vsPt_Prm_Trk"

#: Legend label of the curve obtained from every run at once.
ALL_RUNS = "all"


@dataclass(frozen=True)
class Species:
    """A particle species, as named by the workflow, and how to draw it."""

    name: str
    marker: str
    dark: str
    light: str


SPECIES = (
    Species("#pi^{+}", "kFullCircle", "#7a0c0c", "#f6a99f"),
    Species("#pi^{-}", "kOpenCircle", "#7a0c0c", "#f6a99f"),
    Species("K^{+}", "kFullSquare", "#123a6b", "#a9cdf0"),
    Species("K^{-}", "kOpenSquare", "#123a6b", "#a9cdf0"),
    Species("p", "kFullTriangleUp", "#0f5233", "#8fd6bd"),
    Species("#bar{p}", "kOpenTriangleUp", "#0f5233", "#8fd6bd"),
)


def _detach(obj: Any) -> Any:
    """Copy a ROOT object out of its file, so it survives ``TFile::Close()``."""
    clone = obj.Clone()
    if hasattr(clone, "SetDirectory"):
        clone.SetDirectory(0)
    return clone


@register_stage("single_track_efficiency")
class SingleTrackEfficiencyStage(O2Stage):
    """Tracking efficiency versus pt, compared run by run."""

    workflow = "o2-analysis-qa-efficiency"

    dependencies = (
        "o2-analysis-multcenttable",
        "o2-analysis-event-selection-service",
        "o2-analysis-propagationservice",
        "o2-analysis-trackselection",
    )

    def analyse(self, dataset: Dataset, results: O2Results) -> Dataset:
        series = self._series(results)
        if not series:
            self.log.warning("Nothing to draw (is 'o2.granularity' set to 'job' only?).")
            return dataset

        if not bool(self.config.get("plot", True)):
            self.log.info("Plotting disabled, %d series analysed.", len(series))
            return dataset

        for path in self._draw(series):
            self.log.info("Wrote %s", path)
        return dataset

    @staticmethod
    def _series(results: O2Results) -> dict[str, Path]:
        """What to draw, in legend order: the whole dataset first, then the runs.

        Drawing the full sample first makes it the default reference, which is
        the useful comparison: every run against the average of the campaign.
        """
        series = {ALL_RUNS: results.dataset} if results.dataset else {}
        series.update({run: results.runs[run] for run in sorted(results.runs)})
        return series

    # ------------------------------------------------------------------ settings

    @property
    def species(self) -> list[Species]:
        """The species to draw, in the order they appear in the legend."""
        wanted = self.config.get("species", None)
        if not wanted:
            return list(SPECIES)

        known = {species.name: species for species in SPECIES}
        unknown = [name for name in wanted if name not in known]
        if unknown:
            raise ConfigError(
                f"'{self.name}.species' contains unknown species {unknown}. "
                f"Known: {sorted(known)}"
            )
        return [known[name] for name in wanted]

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

    def _draw(self, series: dict[str, Path]) -> list[Path]:
        """Draw every series and its ratio to the reference one."""
        root = plotting.load_root()
        plotting.apply_style()

        species = self.species
        pt_range = self._range("pt_range", (0.1, 11.0))

        efficiencies = self._read(series, species)
        labels = [label for label in series if label in efficiencies]
        if not labels:
            self.log.warning("No efficiency found in %d file(s), nothing to draw.", len(series))
            return []

        reference = self._reference(labels)
        palette = {
            entry.name: plotting.shades(entry.dark, entry.light, len(labels)) for entry in species
        }

        keep: list[Any] = []  # ROOT objects die with their last Python reference
        with_ratio = len(labels) > 1
        canvas = root.TCanvas(self.name, "single track efficiency", 1600 if with_ratio else 800, 800)
        if with_ratio:
            canvas.Divide(2, 1)

        # cd(1) only exists once the canvas has been divided.
        pad = self._prepare_pad(canvas.cd(1) if with_ratio else canvas.cd(),
                                pt_range, (0.0, 1.0), "Efficiency")
        for index, label in enumerate(labels):
            for entry in species:
                efficiency = efficiencies[label].get(entry.name)
                if efficiency is None:
                    continue
                graph = plotting.efficiency_graph(efficiency, pt_range)
                plotting.style_graph(
                    graph, plotting.color(palette[entry.name][index]), getattr(root, entry.marker)
                )
                graph.Draw("P Z SAME")
                keep.append(graph)
        keep.extend(self._draw_legend(pad, labels, species, palette))

        if with_ratio:
            keep.extend(
                self._draw_ratio(canvas.cd(2), efficiencies, labels, species, palette, reference)
            )

        return plotting.save(
            canvas,
            self.output_dir / self.name,
            [str(fmt) for fmt in self.config.get("formats", ["png", "pdf"])],
        )

    def _read(self, series: dict[str, Path], species: list[Species]) -> dict[str, dict[str, Any]]:
        """Fetch the ``TEfficiency`` of every species, series by series."""
        directory = str(self.config.get("directory", DIRECTORY))
        histogram = str(self.config.get("histogram", HISTOGRAM))

        efficiencies: dict[str, dict[str, Any]] = {}
        for label, path in series.items():
            try:
                tfile = plotting.open_file(path)
            except plotting.PlottingError as exc:
                self.log.warning("%s: %s", label, exc)  # a bad run must not sink the campaign
                continue

            container = plotting.find(tfile, directory) or tfile.Get(directory)
            if not container:
                self.log.warning("%s: no '%s' in %s", label, directory, path)
                tfile.Close()
                continue

            found = {}
            for entry in species:
                node = plotting.find(container, entry.name)
                efficiency = plotting.find(node, histogram) if node else None
                if efficiency is None:
                    self.log.warning("%s: no '%s/%s' in %s", label, entry.name, histogram, path)
                    continue
                found[entry.name] = _detach(efficiency)

            if found:
                efficiencies[label] = found
            tfile.Close()

        return efficiencies

    def _draw_ratio(  # pylint: disable=too-many-arguments
        self,
        pad: Any,
        efficiencies: dict[str, dict[str, Any]],
        labels: list[str],
        species: list[Species],
        palette: dict[str, list[str]],
        reference: str,
    ) -> list[Any]:
        """The right panel: every series divided by the reference one."""
        root = plotting.load_root()
        pt_range = self._range("pt_range", (0.1, 11.0))
        title = "all runs" if reference == ALL_RUNS else f"run {reference}"
        pad = self._prepare_pad(pad, pt_range, self._range("ratio_range", (0.8, 1.7)),
                                f"Ratio to {title}")

        keep: list[Any] = []
        line = root.TLine(pt_range[0], 1.0, pt_range[1], 1.0)
        line.SetLineColor(root.kRed + 1)
        line.SetLineWidth(1)
        line.Draw("SAME")
        keep.append(line)

        for index, label in enumerate(labels):
            for entry in species:
                efficiency = efficiencies[label].get(entry.name)
                denominator = efficiencies[reference].get(entry.name)
                if efficiency is None or denominator is None:
                    continue
                graph = plotting.ratio_graph(efficiency, denominator, pt_range)
                plotting.style_graph(
                    graph, plotting.color(palette[entry.name][index]), getattr(root, entry.marker)
                )
                graph.Draw("P Z SAME")
                keep.append(graph)

        return keep

    @staticmethod
    def _prepare_pad(pad: Any, x_range: tuple[float, float],
                     y_range: tuple[float, float], y_title: str) -> Any:
        """A log-x, gridded pad with the pt axis already set up."""
        pad.SetLogx()
        pad.SetGridx()
        pad.SetGridy()
        pad.SetLeftMargin(0.12)
        pad.SetBottomMargin(0.12)

        frame = pad.DrawFrame(x_range[0], y_range[0], x_range[1], y_range[1])
        frame.GetXaxis().SetTitle("#it{p}_{T} (GeV/#it{c})")
        frame.GetYaxis().SetTitle(y_title)
        frame.GetXaxis().SetTitleSize(0.045)
        frame.GetYaxis().SetTitleSize(0.045)
        frame.GetXaxis().SetMoreLogLabels()
        frame.GetXaxis().SetNoExponent()
        return pad

    @staticmethod
    def _draw_legend(pad: Any, labels: list[str], species: list[Species],
                     palette: dict[str, list[str]]) -> list[Any]:
        """A grid of markers: one row per species, one column per series."""
        root = plotting.load_root()
        pad.cd()

        x0, y0 = 0.50, 0.18
        column = (0.93 - x0) / len(labels)  # spread the columns over the free width
        row = 0.04
        size = 0.030 if len(labels) <= 3 else 0.024

        keep: list[Any] = []
        for index, label in enumerate(labels):
            header = root.TLatex()
            header.SetNDC()
            header.SetTextFont(42)
            header.SetTextSize(size)
            header.SetTextAlign(21)
            header.DrawLatex(x0 + (index + 0.5) * column, y0 + len(species) * row, label)
            keep.append(header)

        for line, entry in enumerate(species):
            y = y0 + (len(species) - 1 - line) * row
            text = root.TLatex()
            text.SetNDC()
            text.SetTextFont(42)
            text.SetTextSize(0.032)
            text.SetTextAlign(12)
            text.DrawLatex(x0 - 0.05, y, entry.name)
            keep.append(text)

            for index in range(len(labels)):
                marker = root.TMarker(x0 + (index + 0.5) * column, y, getattr(root, entry.marker))
                marker.SetNDC()
                marker.SetMarkerColor(plotting.color(palette[entry.name][index]))
                marker.SetMarkerSize(1.1)
                marker.Draw()
                keep.append(marker)

        return keep
