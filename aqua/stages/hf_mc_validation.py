"""HF task MC validation, from ``o2-analysis-hf-task-mc-validation``.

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


@register_stage("hf_mc_validation")
class SingleTrackEfficiencyStage(O2Stage):
    """HF task MC validation, from ``o2-analysis-hf-task-mc-validation``."""

    workflow = "o2-analysis-hf-task-mc-validation"

    dependencies = (
        "o2-analysis-multcenttable",
        "o2-analysis-event-selection-service",
        "o2-analysis-propagationservice",
        "o2-analysis-trackselection",
        "o2-analysis-track-to-collision-associator"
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


    # gloabal variables

    plot = [True, False, True, True, True, True, True]

    # pylint: disable=too-many-locals,too-many-statements, too-many-branches, no-member

        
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
        input_type = self.config.get("input_type", "_beauty")
        coll_ass_tof = self.config.get("coll_ass_tof", False)


        species = self.species
        pt_range = self._range("pt_range", (0.1, 11.0))

        # events
        self.log.info("Drawing %d series: %s", len(series), list(series))
        self.log.info("series: %s", series[ALL_RUNS])
        infile = plotting.open_file(series[ALL_RUNS])
        h_events = self._get(infile, 
            "eventselection-run3/luminosity/hCounterTVX")
        h_events.SetDirectory(0)
        n_events = h_events.GetEntries()  # reco collisions

        # generated distributions
        h_pt_gen_prompt_vshad = self._get(infile, 
            f"hf-task-mc-validation-gen{input_type}/PromptCharmMesons/hPromptMesonsPtDistr")
        h_pt_gen_nonprompt_vshad = self._get(infile, 
            f"hf-task-mc-validation-gen{input_type}/NonPromptCharmMesons/hNonPromptMesonsPtDistr")
        h_y_gen_prompt_vshad = self._get(infile, 
            f"hf-task-mc-validation-gen{input_type}/PromptCharmMesons/hPromptMesonsYDistr")
        h_y_gen_nonprompt_vshad = self._get(infile, 
            f"hf-task-mc-validation-gen{input_type}/NonPromptCharmMesons/hNonPromptMesonsYDistr")
        h_declen_gen_prompt_vshad = self._get(infile, 
            f"hf-task-mc-validation-gen{input_type}/PromptCharmMesons/hPromptMesonsDecLenDistr")
        h_declen_gen_nonprompt_vshad = self._get(infile, 
            f"hf-task-mc-validation-gen{input_type}/NonPromptCharmMesons/hNonPromptMesonsDecLenDistr")
        h_pt_gen_prompt_vshad.SetDirectory(0)
        h_pt_gen_nonprompt_vshad.SetDirectory(0)
        h_y_gen_prompt_vshad.SetDirectory(0)
        h_y_gen_nonprompt_vshad.SetDirectory(0)
        h_declen_gen_prompt_vshad.SetDirectory(0)
        h_declen_gen_nonprompt_vshad.SetDirectory(0)

        h_abundances_prompt = h_pt_gen_prompt_vshad.ProjectionX(
            "h_abundances_prompt")
        h_abundances_nonprompt = h_pt_gen_nonprompt_vshad.ProjectionX(
            "h_abundances_nonprompt")
        h_abundances_prompt.Scale(1./n_events)
        h_abundances_nonprompt.Scale(1./n_events)

        self._draw_abundances(outpath, h_abundances_prompt, h_abundances_nonprompt)

        # efficiencies
        h_pt_reco_prompt, h_pt_reco_nonprompt = [], []
        h_pt_gen_prompt, h_pt_gen_nonprompt = [], []
        h_y_gen_prompt, h_y_gen_nonprompt = [], []
        h_declen_gen_prompt, h_declen_gen_nonprompt = [], []
        h_eff_prompt, h_eff_nonprompt, h_eff_ratio = [], [], []

        pt_bins = np.array([0., 1., 2., 3., 4., 5., 6., 7., 8., 9., 10., 15., 20., 25., 30., 40., 50.])

        leg = root.TLegend(0.6, 0.3, 0.9, 0.4)
        leg.SetTextSize(0.045)
        leg.SetFillStyle(0)
        leg.SetBorderSize(0)

        part_names = ["Dplus", "Dstar", "D0",
                    "Ds", "Lc2pKpi", "Xic2pKpi", "Jpsi2ee"]
        part_labels = ["D^{#plus}", "D*^{#plus}", "D^{0}",
                    "D_{s}^{#plus}", "#Lambda_{c}^{#plus}",
                    "#Xi_{c}^{#plus}", "J/#Psi"]

        for ipart, (part_name, part_label) in enumerate(zip(part_names, part_labels)):

            h_pt_gen_prompt.append(h_pt_gen_prompt_vshad.ProjectionY(
                f"h_pt_gen_prompt{part_name}", ipart+1, ipart+1))
            h_pt_gen_nonprompt.append(h_pt_gen_nonprompt_vshad.ProjectionY(
                f"h_pt_gen_nonprompt{part_name}", ipart+1, ipart+1))
            h_pt_gen_prompt[ipart].Sumw2()
            h_pt_gen_nonprompt[ipart].Sumw2()

            h_y_gen_prompt.append(h_y_gen_prompt_vshad.ProjectionY(
                f"h_y_gen_prompt{part_name}", ipart+1, ipart+1))
            h_y_gen_nonprompt.append(h_y_gen_nonprompt_vshad.ProjectionY(
                f"h_y_gen_nonprompt{part_name}", ipart+1, ipart+1))
            h_y_gen_prompt[ipart].Sumw2()
            h_y_gen_nonprompt[ipart].Sumw2()

            h_declen_gen_prompt.append(h_declen_gen_prompt_vshad.ProjectionY(
                f"h_declenen_gen_prompt{part_name}", ipart+1, ipart+1))
            h_declen_gen_nonprompt.append(h_declen_gen_nonprompt_vshad.ProjectionY(
                f"h_declenen_gen_nonprompt{part_name}", ipart+1, ipart+1))
            h_declen_gen_prompt[ipart].Sumw2()
            h_declen_gen_nonprompt[ipart].Sumw2()

            self._set_prompt_style(h_pt_gen_prompt[ipart], h_y_gen_prompt[ipart], h_declen_gen_prompt[ipart])
            self._set_nonprompt_style(h_pt_gen_nonprompt[ipart], h_y_gen_nonprompt[ipart], h_declen_gen_nonprompt[ipart])


            if ipart == 0:
                leg.AddEntry(h_pt_gen_prompt[ipart], "prompt", "p")
                leg.AddEntry(h_pt_gen_nonprompt[ipart], "non-prompt", "p")

            canv_pt = root.TCanvas(f"canv_pt{part_name}", "", 500, 500)
            canv_pt.Divide(3, 2)
            canv_pt.cd().DrawFrame(0.,
                                1.,
                                pt_bins[-1],
                                max(h_pt_gen_prompt[ipart].GetMaximum(
                                ), h_pt_gen_nonprompt[ipart].GetMaximum()) * 5,
                                f";{part_label} #it{{p}}_{{T}} (GeV/#it{{c}});"
                                "entries")
            canv_pt.cd().SetLogy()
            h_pt_gen_prompt[ipart].Draw("same")
            h_pt_gen_nonprompt[ipart].Draw("same")
            leg.Draw()
            canv_pt.Modified()
            canv_pt.Update()
            canv_pt.SaveAs(str(outpath / f"{part_name}_ptgen_distr.pdf"))

            canv_y = root.TCanvas(f"canv_y{part_name}", "", 500, 500)
            canv_y.Divide(3, 2)
            canv_y.cd().DrawFrame(-1.5,
                                1.,
                                1.5,
                                max(h_y_gen_prompt[ipart].GetMaximum(
                                ), h_y_gen_nonprompt[ipart].GetMaximum()) * 5,
                                f";{part_label} #it{{y}};"
                                "entries")
            canv_y.cd().SetLogy()
            h_y_gen_prompt[ipart].Draw("same")
            h_y_gen_nonprompt[ipart].Draw("same")
            leg.Draw()
            canv_y.Modified()
            canv_y.Update()
            canv_y.SaveAs(str(outpath / f"{part_name}_ygen_distr.pdf"))

            canv_declen = root.TCanvas(f"canv_declen{part_name}", "", 500, 500)
            canv_declen.Divide(3, 2)
            if h_declen_gen_prompt[ipart].GetMaximum() > h_declen_gen_nonprompt[ipart].GetMaximum():
                max_height = h_declen_gen_prompt[ipart].GetMaximum() * 5
            else:
                max_height = h_declen_gen_nonprompt[ipart].GetMaximum() * 5
            frame = canv_declen.cd().DrawFrame(0., 1., 1.e4, max_height,
                                            f";{part_label} decay length (#mum);"
                                            "entries")
            frame.GetXaxis().SetNdivisions(505)
            canv_declen.cd().SetLogy()
            h_declen_gen_prompt[ipart].Draw("same")
            h_declen_gen_nonprompt[ipart].Draw("same")
            leg.Draw()
            canv_declen.Modified()
            canv_declen.Update()
            canv_declen.SaveAs(str(outpath / f"{part_name}_declengen_distr.pdf"))

            h_pt_gen_prompt[ipart] = h_pt_gen_prompt[ipart].Rebin(
                len(pt_bins)-1,
                h_pt_gen_prompt[ipart].GetName(),
                pt_bins
            )
            h_pt_gen_nonprompt[ipart] = h_pt_gen_nonprompt[ipart].Rebin(
                len(pt_bins)-1,
                h_pt_gen_nonprompt[ipart].GetName(),
                pt_bins
            )

            # h_pt_reco_prompt.append(infile.Get(
            #     f"hf-task-mc-validation-rec{input_type}/histPtRecoPrompt{part_name}"))
            # h_pt_reco_nonprompt.append(infile.Get(
            #     f"hf-task-mc-validation-rec{input_type}/histPtRecoNonPrompt{part_name}"))
            # h_pt_reco_prompt[ipart].SetDirectory(0)
            # h_pt_reco_nonprompt[ipart].SetDirectory(0)
            # h_pt_reco_prompt[ipart].SetName(f"h_pt_reco_prompt{part_name}")
            # h_pt_reco_nonprompt[ipart].SetName(
            #     f"h_pt_reco_nonprompt{part_name}")
            # h_pt_reco_prompt[ipart].Sumw2(0)
            # h_pt_reco_nonprompt[ipart].Sumw2(0)
            # h_pt_reco_prompt[ipart] = h_pt_reco_prompt[ipart].Rebin(
            #     len(pt_bins)-1,
            #     h_pt_reco_prompt[ipart].GetName(),
            #     pt_bins
            # )
            # h_pt_reco_nonprompt[ipart] = h_pt_reco_nonprompt[ipart].Rebin(
            #     len(pt_bins)-1,
            #     h_pt_reco_nonprompt[ipart].GetName(),
            #     pt_bins
            # )

            # h_eff_prompt.append(
            #     h_pt_reco_prompt[ipart].Clone(f"h_eff_prompt{part_name}"))
            # h_eff_nonprompt.append(
            #     h_pt_reco_nonprompt[ipart].Clone(f"h_eff_nonprompt{part_name}"))
            # h_eff_prompt[ipart].Divide(h_pt_reco_prompt[ipart],
            #                            h_pt_gen_prompt[ipart], 1., 1., "B")
            # h_eff_nonprompt[ipart].Divide(h_pt_reco_nonprompt[ipart],
            #                               h_pt_gen_nonprompt[ipart], 1., 1., "B")
            # h_eff_prompt[ipart].SetLineColor(ROOT.kRed+1)
            # h_eff_nonprompt[ipart].SetLineColor(ROOT.kAzure+4)
            # h_eff_prompt[ipart].SetLineWidth(2)
            # h_eff_nonprompt[ipart].SetLineWidth(2)
            # h_eff_prompt[ipart].SetMarkerColor(ROOT.kRed+1)
            # h_eff_nonprompt[ipart].SetMarkerColor(ROOT.kAzure+4)
            # h_eff_prompt[ipart].SetMarkerStyle(ROOT.kFullCircle)
            # h_eff_nonprompt[ipart].SetMarkerStyle(ROOT.kFullSquare)
            # h_eff_ratio.append(
            #     h_eff_nonprompt[ipart].Clone(f"h_eff_ratio{part_name}"))
            # h_eff_ratio[ipart].Divide(h_eff_prompt[ipart])
            # h_eff_ratio[ipart].SetTitle(
            #     ";#it{p}_{T} (GeV/#it{c});non-prompt / prompt")

            # if plot[ipart]:
            #     canv = ROOT.TCanvas(f"c{part_name}", "", 500, 500)
            #     canv.Divide(3, 2)
            #     canv.cd().DrawFrame(0.,
            #                         max(min(h_eff_prompt[ipart].GetMinimum(
            #                         ), h_eff_nonprompt[ipart].GetMinimum()), 1.e-3) * 0.5,
            #                         pt_bins[-1],
            #                         2.,
            #                         ";#it{p}_{T} (GeV/#it{c});"
            #                         f"{part_label} efficiency #times acceptance")
            #     canv.cd().SetLogy()
            #     h_eff_prompt[ipart].Draw("same")
            #     h_eff_nonprompt[ipart].Draw("same")
            #     leg.Draw()
            #     canv.Modified()
            #     canv.Update()
            #     canv.SaveAs(os.path.join(outpath, f"{part_name}_efficiency.pdf"))

            #     canv_ratio = ROOT.TCanvas(f"cratio{part_name}", "", 500, 500)
            #     canv_ratio.Divide(3, 2)
            #     canv_ratio.cd().DrawFrame(0., 0.5, pt_bins[-1], 1.5,
            #                               ";#it{p}_{T} (GeV/#it{c});"
            #                               f"{part_label} non-prompt / prompt")
            #     h_eff_ratio[ipart].Draw("same")
            #     canv_ratio.Modified()
            #     canv_ratio.Update()
            #     canv_ratio.SaveAs(os.path.join(
            #         outpath, f"{part_name}_efficiency_ratio.pdf"))


        # keep: list[Any] = []  # ROOT objects die with their last Python reference
        # with_ratio = len(labels) > 1
        # canvas = root.TCanvas(self.name, "single track efficiency", 1600 if with_ratio else 800, 800)
        # if with_ratio:
        #     canvas.Divide(2, 1)

        # # cd(1) only exists once the canvas has been divided.
        # pad = self._prepare_pad(canvas.cd(1) if with_ratio else canvas.cd(),
        #                         pt_range, (0.0, 1.0), "Efficiency")
        # for index, label in enumerate(labels):
        #     for entry in species:
        #         efficiency = efficiencies[label].get(entry.name)
        #         if efficiency is None:
        #             continue
        #         graph = plotting.efficiency_graph(efficiency, pt_range)
        #         plotting.style_graph(
        #             graph, plotting.color(palette[entry.name][index]), getattr(root, entry.marker)
        #         )
        #         graph.Draw("P Z SAME")
        #         keep.append(graph)
        # keep.extend(self._draw_legend(pad, labels, species, palette))

        # if with_ratio:
        #     keep.extend(
        #         self._draw_ratio(canvas.cd(2), efficiencies, labels, species, palette, reference)
        #     )

        # return plotting.save(
        #     canvas,
        #     Path(self.output_dir) / self.name,
        #     [str(fmt) for fmt in self.config.get("formats", ["png", "pdf"])],
        # )

        h_ass, h_nonass, h_assgood, h_assgood_amb, \
            h_eff_ass, h_eff_assgood, h_eff_assgood_wamb = (
                [] for _ in range(7))
        h_ass_eta, h_nonass_eta, h_assgood_eta, h_assgood_amb_eta, \
            h_eff_ass_eta, h_eff_assgood_eta, h_eff_assgood_wamb_eta = (
                [] for _ in range(7))
        h_zvtx_goodass = []

        h_coll_asso = self._get(infile, 
            f"hf-task-mc-validation-rec{input_type}/TrackToCollChecks/histOriginAssociatedTracks")
        h_coll_not_asso = self._get(infile, 
            f"hf-task-mc-validation-rec{input_type}/TrackToCollChecks/histOriginNonAssociatedTracks")
        h_coll_assogood = self._get(infile, 
            f"hf-task-mc-validation-rec{input_type}/TrackToCollChecks/histOriginGoodAssociatedTracks")
        h_coll_assogood_ambiguous = self._get(infile, 
            f"hf-task-mc-validation-rec{input_type}/TrackToCollChecks/histOriginGoodAssociatedTracksAmbiguous")

        canv_coll_association = root.TCanvas(
            "canv_coll_association", "", 500, 500)
        canv_coll_association.DrawFrame(
            0., 1.e-5, 10., 1.,
            ";#it{p}_{T} (GeV/#it{c}); tracks w/o collision / tracks w/ collision")

        canv_coll_association_good = root.TCanvas(
            "canv_coll_association_good", "", 500, 500)
        canv_coll_association_good.DrawFrame(
            0., 0., 10., 1.2,
            ";#it{p}_{T} (GeV/#it{c}); tracks w/ correct collision / tracks w/ collision")

        canv_coll_association_eta = root.TCanvas(
            "canv_coll_association_eta", "", 500, 500)
        canv_coll_association_eta.DrawFrame(
            -1., 1.e-5, 1., 1.,
            ";#it{#eta}; tracks w/o collision / tracks w/ collision")

        canv_coll_association_good_eta = root.TCanvas(
            "canv_coll_association_good_eta", "", 500, 500)
        canv_coll_association_good_eta.DrawFrame(
            -1., 0., 1., 1.2,
            ";#it{#eta}; tracks w/ correct collision / tracks w/ collision")

        canv_zvtx = root.TCanvas("canv_zvtx", "canv_zvtx", 600, 600)
        canv_zvtx.SetLogy()

        leg_orig = root.TLegend(0.2, 0.7, 0.4, 0.95)
        leg_orig.SetTextSize(0.045)
        leg_orig.SetFillStyle(0)
        leg_orig.SetBorderSize(0)

        leg_orig_wofake = root.TLegend(0.2, 0.3, 0.4, 0.5)
        leg_orig_wofake.SetTextSize(0.045)
        leg_orig_wofake.SetFillStyle(0)
        leg_orig_wofake.SetBorderSize(0)

        lat = root.TLatex()
        lat.SetTextSize(0.04)
        lat.SetTextFont(42)
        lat.SetTextColor(root.kBlack)
        lat.SetNDC()

        delta_zvtx_max = 10.

        colors = [root.kGray+1, root.kGreen+2, root.kRed+1, root.kAzure+4]
        origin_labels = ["fake", "light", "charm", "beauty"]
        for iorigin, origin_label in enumerate(origin_labels):
            bin_zvtx_min = h_coll_assogood.GetAxis(
                3).FindBin(-delta_zvtx_max*0.999)
            bin_zvtx_max = h_coll_assogood.GetAxis(
                3).FindBin(delta_zvtx_max*0.999)
            h_coll_asso.GetAxis(0).SetRange(iorigin+1, iorigin+1)
            h_coll_not_asso.GetAxis(0).SetRange(iorigin+1, iorigin+1)
            h_coll_assogood.GetAxis(0).SetRange(iorigin+1, iorigin+1)
            h_coll_assogood_ambiguous.GetAxis(0).SetRange(iorigin+1, iorigin+1)
            if coll_ass_tof:
                h_coll_asso.GetAxis(5).SetRange(2, 2)
                h_coll_not_asso.GetAxis(5).SetRange(2, 2)
                h_coll_assogood.GetAxis(5).SetRange(2, 2)
                h_coll_assogood_ambiguous.GetAxis(5).SetRange(2, 2)
            h_coll_assogood.GetAxis(3).SetRange(bin_zvtx_min, bin_zvtx_max)
            h_ass.append(h_coll_asso.Projection(1))
            h_nonass.append(h_coll_not_asso.Projection(1))
            h_assgood.append(h_coll_assogood.Projection(1))
            h_assgood_amb.append(h_coll_assogood_ambiguous.Projection(1))

            h_nonass[iorigin].Sumw2()
            h_ass[iorigin].Sumw2()
            h_assgood[iorigin].Sumw2()
            h_assgood_amb[iorigin].Sumw2()

            h_assgood_amb[iorigin].Add(h_assgood[iorigin])
            h_nonass[iorigin].SetName(f"h_nonass_{origin_label}")
            h_ass[iorigin].SetName(f"h_ass_{origin_label}")
            h_assgood[iorigin].SetName(f"h_assgood_{origin_label}")
            h_assgood_amb[iorigin].SetName(f"h_assgood_amb_{origin_label}")

            for h in {h_nonass[iorigin], h_ass[iorigin], h_assgood[iorigin], h_assgood_amb[iorigin]}:
                plotting.style_graph(h, colors[iorigin], root.kFullCircle, 1, 2)
            h_assgood_amb[iorigin].SetMarkerStyle(root.kOpenCircle)
            h_eff_ass.append(h_nonass[iorigin].Clone(
                f"h_eff_ass_{origin_label}"))
            h_eff_ass[iorigin].Divide(
                h_nonass[iorigin], h_ass[iorigin], 1., 1.)
            h_eff_assgood.append(h_assgood[iorigin].Clone(
                f"h_eff_assgood_{origin_label}"))
            h_eff_assgood[iorigin].Divide(
                h_assgood[iorigin], h_ass[iorigin], 1., 1., "B")
            h_eff_assgood_wamb.append(h_assgood_amb[iorigin].Clone(
                f"h_eff_assgood_wamb_{origin_label}"))
            h_eff_assgood_wamb[iorigin].Divide(
                h_assgood_amb[iorigin], h_ass[iorigin], 1., 1., "B")

            canv_coll_association.cd().SetLogy()
            h_eff_ass[iorigin].Draw("esame")
            leg_orig.AddEntry(h_eff_ass[iorigin], origin_label, "pl")

            canv_coll_association_good.cd()
            h_eff_assgood[iorigin].Draw("esame")
            h_eff_assgood_wamb[iorigin].Draw("esame")
            if iorigin != 0:
                leg_orig_wofake.AddEntry(h_eff_ass[iorigin], origin_label, "pl")

            h_ass_eta.append(h_coll_asso.Projection(2))
            h_nonass_eta.append(h_coll_not_asso.Projection(2))
            h_assgood_eta.append(h_coll_assogood.Projection(2))
            h_assgood_amb_eta.append(h_coll_assogood_ambiguous.Projection(2))
            h_nonass_eta[iorigin].Sumw2()
            h_ass_eta[iorigin].Sumw2()
            h_assgood_eta[iorigin].Sumw2()
            h_assgood_amb_eta[iorigin].Sumw2()
            h_assgood_amb_eta[iorigin].Add(h_assgood_eta[iorigin])
            h_nonass_eta[iorigin].SetName(f"h_nonass_eta_{origin_label}")
            h_ass_eta[iorigin].SetName(f"h_ass_eta_{origin_label}")
            h_assgood_eta[iorigin].SetName(f"h_assgood_eta_{origin_label}")
            h_assgood_amb_eta[iorigin].SetName(
                f"h_assgood_amb_eta_{origin_label}")

            for h in {h_nonass_eta[iorigin], h_ass_eta[iorigin], h_assgood_eta[iorigin], h_assgood_amb_eta[iorigin]}:
                plotting.style_graph(h, colors[iorigin], root.kFullCircle, 1, 2)
            h_assgood_amb_eta[iorigin].SetMarkerStyle(root.kOpenCircle)
            h_eff_ass_eta.append(h_nonass_eta[iorigin].Clone(
                f"h_eff_ass_eta_{origin_label}"))
            h_eff_ass_eta[iorigin].Divide(
                h_nonass_eta[iorigin], h_ass_eta[iorigin], 1., 1.)
            h_eff_assgood_eta.append(h_assgood_eta[iorigin].Clone(
                f"h_eff_assgood_eta_{origin_label}"))
            h_eff_assgood_eta[iorigin].Divide(
                h_assgood_eta[iorigin], h_ass_eta[iorigin], 1., 1., "B")
            h_eff_assgood_wamb_eta.append(h_assgood_amb_eta[iorigin].Clone(
                f"h_eff_assgood_eta_{origin_label}"))
            h_eff_assgood_wamb_eta[iorigin].Divide(
                h_assgood_amb_eta[iorigin], h_ass_eta[iorigin], 1., 1., "B")

            canv_coll_association_eta.cd().SetLogy()
            h_eff_ass_eta[iorigin].Draw("esame")

            canv_coll_association_good_eta.cd()
            h_eff_assgood_eta[iorigin].Draw("esame")
            h_eff_assgood_wamb_eta[iorigin].Draw("esame")

            h_zvtx_goodass.append(h_coll_assogood.Projection(3))

            canv_zvtx.cd()
            h_zvtx_goodass[iorigin].SetNameTitle(
                f"h_zvtx_goodass_{origin_label}",
                ";#it{Z}_{vtx}^{ reco} - #it{Z}_{vtx}^{ gen} (cm);entries"
            )
            h_zvtx_goodass[iorigin].SetLineWidth(2)
            h_zvtx_goodass[iorigin].SetLineColor(colors[iorigin])
            h_zvtx_goodass[iorigin].SetNdivisions(505)
            if iorigin > 0:
                drawopt = "hist"
                if iorigin > 1:
                    drawopt = "histsame"
                h_zvtx_goodass[iorigin].Draw(drawopt)

        canv_coll_association.cd()
        leg_orig.Draw()
        canv_coll_association.SaveAs(str(outpath / "collision_association_efficiency.pdf"))

        canv_coll_association_good.cd()
        leg_orig_wofake.Draw()
        lat.DrawLatex(0.2, 0.25, "Full markers: only main collision")
        lat.DrawLatex(0.2, 0.2, "Open markers: all compatible collisions")
        canv_coll_association_good.SaveAs(str(outpath / "collision_good_association_efficiency.pdf"))

        canv_coll_association_eta.cd()
        leg_orig.Draw()
        canv_coll_association_eta.SaveAs(str(outpath / "collision_association_efficiency_vseta.pdf"))

        canv_coll_association_good_eta.cd()
        leg_orig_wofake.Draw()
        lat.DrawLatex(0.2, 0.25, "Full markers: only main collision")
        lat.DrawLatex(0.2, 0.2, "Open markers: all compatible collisions")
        canv_coll_association_good_eta.SaveAs(str(outpath / "collision_good_association_efficiency_vseta.pdf"))

        canv_zvtx.cd()
        leg_orig_wofake.SetY1(0.7)
        leg_orig_wofake.SetY2(0.9)
        leg_orig_wofake.Draw()
        canv_zvtx.SaveAs(str(outpath / "Zvtx_residual_matchedcoll.pdf"))

        # ambiguous tracks
        canv_fracanv_amb = root.TCanvas("canv_fracanv_amb", "", 800, 800)
        canv_fracanv_amb.DrawFrame(
            0., 0., 10., 1., ";#it{p}_{T} (GeV/#it{c});fraction of ambiguous tracks")
        h_tr_per_origin, h_ambtr_per_origin, h_fracanv_amb_per_origin = [], [], []
        h_tr = self._get(infile, f"hf-task-mc-validation-rec{input_type}/histTracks")
        h_ambtr = self._get(infile, f"hf-task-mc-validation-rec{input_type}/TrackToCollChecks/histAmbiguousTracks")
        for iorigin, origin_label in enumerate(origin_labels[1:]):
            h_tr_per_origin.append(h_tr.ProjectionY(
                f"h_tr_per_origin_{origin_label}", iorigin+2, iorigin+2))
            h_ambtr_per_origin.append(h_ambtr.ProjectionY(
                f"h_ambtr_per_origin_{origin_label}", iorigin+2, iorigin+2))
            h_tr_per_origin[iorigin].Sumw2()
            h_ambtr_per_origin[iorigin].Sumw2()
            h_fracanv_amb_per_origin.append(
                h_ambtr_per_origin[iorigin].Clone(f"h_fracanv_amb_per_origin_{origin_label}"))
            h_fracanv_amb_per_origin[iorigin].Divide(
                h_ambtr_per_origin[iorigin], h_tr_per_origin[iorigin], 1., 1., "B")
            h_fracanv_amb_per_origin[iorigin].SetLineColor(colors[iorigin+1])
            h_fracanv_amb_per_origin[iorigin].SetMarkerColor(colors[iorigin+1])
            h_fracanv_amb_per_origin[iorigin].SetMarkerStyle(root.kFullCircle)
            h_fracanv_amb_per_origin[iorigin].SetLineWidth(2)
            canv_fracanv_amb.cd()
            h_fracanv_amb_per_origin[iorigin].Draw("same")
        canv_fracanv_amb.cd()
        leg_orig_wofake.Draw()
        canv_fracanv_amb.SaveAs(str(outpath / "fraction_ambiguous_tracks.pdf"))

        # fake PV
        h_ntracks = self._get(infile, f"hf-task-mc-validation-rec{input_type}/histNtracks")
        h_ntracks.SetName("h_ntracks")
        h_ntracks.SetLineColor(root.kBlack)
        h_ntracks.SetMarkerColor(root.kBlack)
        h_ntracks.SetMarkerStyle(root.kFullCircle)
        h_ntracks.SetLineWidth(2)

        h_frac_good_contr = self._get(infile, 
            f"hf-task-mc-validation-rec{input_type}/TrackToCollChecks/histFracGoodContributors")
        h_frac_good_contr.SetName("h_frac_good_contr")
        h_frac_good_contr.SetLineColor(root.kBlack)
        h_frac_good_contr.SetLineWidth(2)

        # h_collisions = root.TH1F("h_collisions", ";;counts", 2, 0.5, 2.5)
        # h_collisions.GetXaxis().SetBinLabel(1, "generated collisions")
        # h_collisions.GetXaxis().SetBinLabel(2, "reconstructed collisions")
        # h_collisions.SetBinContent(1, infile.Get(
        #     f"hf-task-mc-validation-gen{input_type}/hCountAverageC").GetEntries())
        # h_collisions.SetBinContent(2, infile.Get(
        #     "hf-track-index-skim-creator-tag-sel-collisions/hCollisions").GetBinContent(2))
        # h_collisions.SetLineColor(root.kBlack)
        # h_collisions.SetLineWidth(2)

        # canv_collisions = root.TCanvas("canv_collisions", "", 800, 800)
        # canv_collisions.SetTopMargin(0.05)
        # canv_collisions.SetBottomMargin(0.1)
        # h_collisions.Draw()
        # canv_collisions.SaveAs(os.path.join(
        #     outpath, "collision_counter.pdf"))

        h_coll_samebc = self._get(infile, 
            f"hf-task-mc-validation-rec{input_type}/TrackToCollChecks/histCollisionsSameBC")

        h_ncontr = h_coll_samebc.Projection(0)
        h_ncontr.Add(h_coll_samebc.Projection(1))
        h_ncontr.SetName("h_ncontr")

        h_corr_ncontr = h_coll_samebc.Projection(1, 0)
        h_corr_ncontr.SetName("h_corr_ncontr")
        h_coll_samebc.GetAxis(4).SetRange(2, 100)
        h_corr_ncontr_withb1 = h_coll_samebc.Projection(1, 0)
        h_corr_ncontr_withb1.SetName("h_corr_ncontr_withb1")
        h_coll_samebc.GetAxis(4).SetRange(-1, -1)
        h_coll_samebc.GetAxis(5).SetRange(2, 100)
        h_corr_ncontr_withb2 = h_coll_samebc.Projection(1, 0)
        h_corr_ncontr_withb2.SetName("h_corr_ncontr_withb2")
        h_coll_samebc.GetAxis(5).SetRange(-1, -1)

        h_corr_nbeauty = h_coll_samebc.Projection(5, 4)
        h_corr_nbeauty.SetName("h_corr_nbeauty")

        h_corr_ncontr_nbeauty = h_coll_samebc.Projection(4, 0)
        h_corr_ncontr_nbeauty.Add(h_coll_samebc.Projection(5, 1))
        h_corr_ncontr_nbeauty.GetXaxis().SetRangeUser(0., 100.)
        h_corr_ncontr_nbeauty.GetXaxis().SetTitle("number of contributors")
        h_corr_ncontr_nbeauty.GetYaxis().SetTitle(
            "number of contributors from beauty")

        h_corr_radius = h_coll_samebc.Projection(3, 2)
        h_corr_radius.SetName("h_corr_radius")

        h_corr_ncontr_radius = h_coll_samebc.Projection(0, 2)
        h_corr_ncontr_radius.SetName("h_corr_ncontr_radius")
        h_corr_ncontr_radius.Add(h_coll_samebc.Projection(1, 3))
        h_corr_ncontr_radius.GetYaxis().SetTitle("number of contributors")
        h_corr_ncontr_radius.GetXaxis().SetTitle("#it{R}_{xy} (cm)")

        h_coll_samebc.GetAxis(4).SetRange(1, 1)
        h_coll_samebc.GetAxis(5).SetRange(1, 1)

        h_corr_ncontr_radius_nobeauty = h_coll_samebc.Projection(0, 2)
        h_corr_ncontr_radius_nobeauty.SetName(
            "h_corr_ncontr_radius_nobeauty")
        h_corr_ncontr_radius_nobeauty.Add(h_coll_samebc.Projection(1, 3))
        h_corr_ncontr_radius_nobeauty.GetYaxis().SetTitle("number of contributors")
        h_corr_ncontr_radius_nobeauty.GetXaxis().SetTitle("#it{R}_{xy} (cm)")

        h_coll_samebc.GetAxis(4).SetRange(-1, -1)
        h_coll_samebc.GetAxis(5).SetRange(-1, -1)

        h_corr_nbeauty_radius = h_coll_samebc.Projection(4, 2)
        h_corr_nbeauty_radius.SetName("h_corr_nbeauty_radius")
        h_corr_nbeauty_radius.Add(h_coll_samebc.Projection(5, 3))

        canv_frac_good_contr = root.TCanvas("canv_frac_good_contr", "", 800, 800)
        canv_frac_good_contr.SetLogy()
        h_frac_good_contr.Draw("colz")
        canv_frac_good_contr.SaveAs(str(outpath / "fraction_good_contributors.pdf"))

        canv_corr_ncontr = root.TCanvas("canv_corr_ncontr", "", 1200, 400)
        canv_corr_ncontr.Divide(3, 1)
        canv_corr_ncontr.cd(1).SetRightMargin(0.12)
        canv_corr_ncontr.cd(1).SetLogz()
        h_corr_ncontr.Draw("colz")
        canv_corr_ncontr.cd(2).SetRightMargin(0.12)
        canv_corr_ncontr.cd(2).SetLogz()
        h_corr_ncontr_withb1.Draw("colz")
        canv_corr_ncontr.cd(3).SetRightMargin(0.12)
        canv_corr_ncontr.cd(3).SetLogz()
        h_corr_ncontr_withb2.Draw("colz")
        canv_corr_ncontr.SaveAs(str(outpath / "correlation_number_contributors_collisions_samebc.pdf"))

        canv_corr_nbeauty = root.TCanvas("canv_corr_nbeauty", "", 800, 800)
        canv_corr_nbeauty.SetRightMargin(0.12)
        h_corr_nbeauty.Draw("colz")
        canv_corr_nbeauty.SaveAs(str(outpath / "correlation_number_beauty_collisions_samebc.pdf"))

        canv_corr_ncontr_nbeauty = root.TCanvas(
            "canv_corr_ncontr_nbeauty", "", 800, 800)
        canv_corr_ncontr_nbeauty.SetRightMargin(0.12)
        h_corr_ncontr_nbeauty.Draw("colz")
        canv_corr_ncontr_nbeauty.SaveAs(str(outpath / "correlation_number_contributors_number_beauty_collisions_samebc.pdf"))

        canv_corr_radius = root.TCanvas("canv_corr_radius", "", 800, 800)
        canv_corr_radius.SetRightMargin(0.12)
        h_corr_radius.Draw("colz")
        canv_corr_radius.SaveAs(str(outpath / "correlation_radius_collisions_samebc.pdf"))

        canv_corr_ncontr_radius = root.TCanvas(
            "canv_corr_ncontr_radius", "", 800, 800)
        canv_corr_ncontr_radius.SetRightMargin(0.12)
        h_corr_ncontr_radius.Draw("colz")
        canv_corr_ncontr_radius.SaveAs(str(outpath / "correlation_number_contributors_radius_collisions_samebc.pdf"))

        canv_corr_ncontr_radius_nobeauty = root.TCanvas(
            "canv_corr_ncontr_radius_nobeauty", "", 800, 800)
        canv_corr_ncontr_radius_nobeauty.SetRightMargin(0.12)
        h_corr_ncontr_radius_nobeauty.Draw("colz")
        canv_corr_ncontr_radius_nobeauty.SaveAs(str(outpath / "correlation_number_contributors_radius_collisions_samebcanv_nobeauty.pdf"))

        canv_corr_nbeauty_radius = root.TCanvas(
            "canv_corr_nbeauty_radius", "", 800, 800)
        canv_corr_nbeauty_radius.SetRightMargin(0.12)
        h_corr_nbeauty_radius.Draw("colz")
        canv_corr_nbeauty_radius.SaveAs(str(outpath / "correlation_number_beauty_radius_collisions_samebc.pdf"))

        output = root.TFile(str(outpath / "QA_output.root"), "recreate")
        dir_distr = output.mkdir("gen-distr")
        dir_distr.cd()
        h_abundances_prompt.Write()
        h_abundances_nonprompt.Write()
        for hist in {
            *h_pt_gen_prompt, *h_pt_gen_nonprompt, *h_pt_reco_prompt,*h_pt_reco_nonprompt,
            *h_y_gen_prompt, *h_y_gen_nonprompt, *h_declen_gen_prompt, *h_declen_gen_nonprompt
        }:
            hist.Write()

        output.cd()
        dir_eff = output.mkdir("efficiencies")
        dir_eff.cd()
        for hist in {*h_eff_prompt, *h_eff_nonprompt, *h_eff_ratio}:
            hist.Write()

        output.cd()
        dir_pv = output.mkdir("pv")
        dir_pv.cd()
        # h_collisions.Write()
        for h in {
            h_ntracks,
            h_ncontr,
            h_corr_ncontr,
            h_corr_nbeauty,
            h_corr_ncontr_withb1,
            h_corr_ncontr_withb2,
            h_corr_ncontr_nbeauty,
            h_corr_radius,
            h_corr_ncontr_radius,
            h_corr_ncontr_radius_nobeauty,
            h_corr_nbeauty_radius,
            h_frac_good_contr,
        }:
            h.Write()
        output.cd()
        dir_pvass = output.mkdir("pv-association")
        dir_pvass.cd()
        for hist in {
            *h_ass, *h_nonass, *h_assgood, *h_eff_ass, *h_eff_assgood, *h_fracanv_amb_per_origin,
            *h_ass_eta, *h_nonass_eta, *h_assgood_eta, *h_eff_ass_eta, *h_eff_assgood_eta
        }:
            hist.Write()
        output.Close()
        infile.Close()

        return [outpath / "QA_output.root"]


    def _draw_abundances(self, outpath, h_abundances_prompt, h_abundances_nonprompt) -> list[Path]:
        root = plotting.load_root()
        plotting.apply_style()

        decay_labels = ["D^{#plus}#rightarrowK^{#minus}#pi^{#plus}#pi^{#plus}",
                        "D*^{#plus}#rightarrowD^{0}#pi^{#plus}",
                        "D^{0}#rightarrowK^{#minus}#pi^{#plus}",
                        "D_{s}^{#plus}#rightarrowK^{#minus}K^{#plus}#pi^{#plus}",
                        "#Lambda_{c}^{#plus}#rightarrowpK^{#minus}#pi^{#plus}",
                        "#Xi_{c}^{#plus}#rightarrowpK^{#minus}#pi^{#plus}",
                        "J/#Psi#rightarrowe^{#plus}e^{#minus}"]

        canv_abundances = root.TCanvas("canv_abundances", "", 600, 600)
        leg_abundances = root.TLegend(0.5, 0.7, 0.8, 0.9)
        leg_abundances.SetTextSize(0.045)
        leg_abundances.SetFillStyle(0)
        leg_abundances.SetBorderSize(0)
        leg_abundances.AddEntry(h_abundances_prompt, "prompt", "l")
        leg_abundances.AddEntry(h_abundances_nonprompt, "non-prompt", "l")
        canv_abundances.SetLogy()
        canv_abundances.SetRightMargin(0.1)
        h_abundances_prompt.GetYaxis().SetRangeUser(1.e-5, 1.e2)

        for ipart, part_label in enumerate(decay_labels):
            h_abundances_prompt.GetXaxis().SetBinLabel(ipart+1, part_label)
        h_abundances_prompt.GetYaxis().SetDecimals()
        h_abundances_prompt.GetXaxis().SetLabelSize(0.05)
        h_abundances_prompt.GetYaxis().SetTitle("Generated particles per collision")
        h_abundances_prompt.SetLineColor(root.kRed+1)
        h_abundances_prompt.SetLineWidth(2)
        h_abundances_nonprompt.GetYaxis().SetTitle("Generated particles per collision")
        h_abundances_nonprompt.SetLineColor(root.kAzure+4)
        h_abundances_nonprompt.SetLineWidth(2)
        h_abundances_prompt.Draw("hist")
        h_abundances_nonprompt.Draw("histsame")
        leg_abundances.Draw()
        canv_abundances.Modified()
        canv_abundances.Update()
        canv_abundances.SaveAs(str(outpath / "particle_abundances.pdf"))

    def _set_prompt_style(self, *hists: list[Any]) -> None:
        root = plotting.load_root()
        for hist in hists:
            hist.SetLineColor(root.kRed + 1)
            hist.SetLineWidth(2)
            hist.SetMarkerColor(root.kRed + 1)
            hist.SetMarkerStyle(root.kFullCircle)

    def _set_nonprompt_style(self, *hists: list[Any]) -> None:
        root = plotting.load_root()
        for hist in hists:
            hist.SetLineColor(root.kAzure + 4)
            hist.SetLineWidth(2)
            hist.SetMarkerColor(root.kAzure + 4)
            hist.SetMarkerStyle(root.kFullSquare)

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
