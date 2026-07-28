"""ROOT helpers shared by the stages that draw their results.

PyROOT is imported lazily: discovering and downloading a production, and
``--dry-run`` in general, must work in an environment where ROOT is not
available.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

from .logger import get_logger

logger = get_logger("plotting")


class PlottingError(RuntimeError):
    """Raised when a figure cannot be produced."""


@lru_cache(maxsize=1)
def load_root() -> Any:
    """Import PyROOT in batch mode, with a clear message when it is missing."""
    try:
        import ROOT  # pylint: disable=import-outside-toplevel
    except ImportError as exc:
        raise PlottingError(
            "PyROOT is not available. Run inside the O2Physics environment, "
            "which ships ROOT, or set 'plot: false' on the drawing stages."
        ) from exc

    ROOT.gROOT.SetBatch(True)
    return ROOT


def apply_style() -> None:
    """The common look of the AQUA figures."""
    root = load_root()
    root.gStyle.SetOptStat(0)
    root.gStyle.SetOptTitle(0)
    root.gStyle.SetPadTickX(1)
    root.gStyle.SetPadTickY(1)
    root.gStyle.SetGridColor(root.kGray + 1)
    root.gStyle.SetGridStyle(3)


def color(hex_code: str) -> int:
    """The ROOT colour index of a ``#rrggbb`` string."""
    return load_root().TColor.GetColor(hex_code)


def shades(dark: str, light: str, count: int) -> list[str]:
    """``count`` colours interpolating from ``dark`` to ``light``.

    Lets a colour family encode a species while its shade encodes the run,
    whatever the number of runs in the campaign.
    """
    if count <= 1:
        return [dark]

    # Two runs get the dark and the middle shade: the palest one stays
    # readable only when there are enough runs to need it.
    steps = max(count - 1, 2)
    first, last = _rgb(dark), _rgb(light)
    return [
        "#{:02x}{:02x}{:02x}".format(  # pylint: disable=consider-using-f-string
            *(round(a + (b - a) * index / steps) for a, b in zip(first, last))
        )
        for index in range(count)
    ]


def _rgb(hex_code: str) -> tuple[int, int, int]:
    digits = hex_code.lstrip("#")
    return tuple(int(digits[i:i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


def open_file(path: Path) -> Any:
    """Open a ROOT file, failing with the path when it is unreadable."""
    root = load_root()
    try:
        tfile = root.TFile.Open(str(path))
    except OSError as exc:  # PyROOT raises rather than returning a null pointer
        raise PlottingError(f"Could not open {path}: {exc}") from exc

    if not tfile or tfile.IsZombie():
        raise PlottingError(f"Could not open {path}")
    return tfile


def find(container: Any, name: str) -> Any:
    """Look for an object in a TDirectory or a TList, whichever it is."""
    if container is None:
        return None
    found = container.FindObject(name)
    return found if found else None


def efficiency_graph(efficiency: Any, x_range: tuple[float, float]) -> Any:
    """Convert a 1D ``TEfficiency`` into a graph, within the plotting range."""
    root = load_root()
    total = efficiency.GetCopyTotalHisto()
    axis = total.GetXaxis()
    graph = root.TGraphAsymmErrors()

    point = 0
    for xbin in range(1, axis.GetNbins() + 1):
        x = axis.GetBinCenter(xbin)
        if not _in_range(x, x_range) or total.GetBinContent(xbin) <= 0:
            continue
        half_width = 0.5 * axis.GetBinWidth(xbin)
        graph.SetPoint(point, x, efficiency.GetEfficiency(xbin))
        graph.SetPointError(
            point, half_width, half_width,
            efficiency.GetEfficiencyErrorLow(xbin), efficiency.GetEfficiencyErrorUp(xbin),
        )
        point += 1

    return graph


def ratio_graph(efficiency: Any, reference: Any, x_range: tuple[float, float]) -> Any:
    """Bin-by-bin ``efficiency / reference``, assuming an identical binning.

    The reference itself is drawn as a flat line at one, without errors.
    """
    root = load_root()
    is_reference = efficiency is reference
    total = efficiency.GetCopyTotalHisto()
    total_reference = reference.GetCopyTotalHisto()
    axis = total.GetXaxis()
    graph = root.TGraphAsymmErrors()

    point = 0
    for xbin in range(1, axis.GetNbins() + 1):
        x = axis.GetBinCenter(xbin)
        if not _in_range(x, x_range):
            continue
        if total.GetBinContent(xbin) <= 0 or total_reference.GetBinContent(xbin) <= 0:
            continue

        value = efficiency.GetEfficiency(xbin)
        value_reference = reference.GetEfficiency(xbin)
        if value <= 0 or value_reference <= 0:
            continue

        half_width = 0.5 * axis.GetBinWidth(xbin)
        if is_reference:
            graph.SetPoint(point, x, 1.0)
            graph.SetPointError(point, half_width, half_width, 0.0, 0.0)
        else:
            ratio = value / value_reference
            error = ratio * _quadrature(
                _relative_error(efficiency, xbin, value),
                _relative_error(reference, xbin, value_reference),
            )
            graph.SetPoint(point, x, ratio)
            graph.SetPointError(point, half_width, half_width, error, error)
        point += 1

    return graph


def _in_range(value: float, x_range: tuple[float, float]) -> bool:
    return x_range[0] <= value <= x_range[1]


def _relative_error(efficiency: Any, xbin: int, value: float) -> float:
    """Symmetrised relative error of a ``TEfficiency`` bin."""
    low = efficiency.GetEfficiencyErrorLow(xbin)
    up = efficiency.GetEfficiencyErrorUp(xbin)
    return 0.5 * (low + up) / value


def _quadrature(*errors: float) -> float:
    return sum(error * error for error in errors) ** 0.5


def style_graph(graph: Any, colour: int, marker: int, marker_size: float = 1.0, line_width: int = 1) -> None:
    """Give a graph the AQUA marker style."""
    graph.SetMarkerStyle(marker)
    graph.SetMarkerColor(colour)
    graph.SetLineColor(colour)
    graph.SetMarkerSize(marker_size)
    graph.SetLineWidth(line_width)


def save(canvas: Any, path: Path, formats: list[str]) -> list[Path]:
    """Save a canvas under ``path`` with one file per requested extension."""
    path.parent.mkdir(parents=True, exist_ok=True)
    canvas.Update()

    written = []
    for extension in formats:
        target = path.with_suffix(f".{extension.lstrip('.')}")
        canvas.SaveAs(str(target))
        written.append(target)
    return written
