# AQUA — A QUality Assurance framework for ALICE MC productions

AQUA runs a configurable sequence of *stages* over an MC production. Everything is
driven by a single YAML file; stages are plugins, so new checks can be added
without touching the runner.

Currently implemented:

- **`download`** — discovery and retrieval of the AO2D files of a production,
  organised run by run and, if requested, job by job.
- **`single_track_efficiency`** — tracking efficiency from
  `o2-analysis-qa-efficiency`, drawn per species with a ratio of every run to
  the full sample.

## Usage

The AliEn client must be available, so run inside the O2Physics environment:

```bash
o2load                                  # alias for: alienv enter O2Physics/latest
alien-token-init                        # if you have no valid token
./AQUA/run_aqua.py AQUA/configs/example.yml
```

Useful flags:

```bash
./AQUA/run_aqua.py config.yml --dry-run          # list what would be done, download nothing
./AQUA/run_aqua.py config.yml --only download    # run a subset of the stages
./AQUA/run_aqua.py config.yml --skip download    # reuse what is already on disk
./AQUA/run_aqua.py config.yml --runs 544013 544032   # override the run selection
./AQUA/run_aqua.py config.yml --reuse            # redraw only: keep the results already on disk
./AQUA/run_aqua.py config.yml -v                 # debug output (shows every alien command)
```

Re-running is safe: files already present are skipped unless `overwrite: true`.

`--reuse` is what to use after a campaign has run once and only the figures need
changing: every topology whose `AnalysisResults.root` is already there is skipped,
merged file included, and the stages go straight to drawing. Add `--skip download`
to leave the Grid alone as well.

## Configuration

See [configs/example.yml](configs/example.yml) for a documented template.

The three top-level blocks are:

| Key | Meaning |
| --- | --- |
| `label`, `base_dir`, `output_directory` | campaign name, root for relative paths, where results go |
| `runs` | run selection (`list`, `max`) applied by **every** stage |
| `stages` | one block per stage, executed in the order they appear |

Every stage accepts `enabled` (default `true`) and `output` (default
`<output_directory>/<stage name>`). Add a top-level `pipeline: [a, b]` list if you
need an execution order different from the file order.

### Output layout

With `job_by_job: true` (default):

```
<output_directory>/
├── aqua.log
├── aqua_manifest.yml              # runs → jobs → remote/local paths
└── download/
    ├── input_files.txt            # all files, for `--aod-file @input_files.txt`
    ├── 569945/
    │   ├── input_files.txt        # all files of this run
    │   ├── 002/AO2D.root
    │   └── 003/AO2D.root
    └── 569946/...
```

With `job_by_job: false` the per-job directories collapse into
`569945/AO2D_002.root`, keeping one directory per run.

`merged: false` takes the per-job output (`<run>/<job>/AO2D.root`); `merged: true`
takes the merged output (`<run>/AOD/<chunk>/AO2D.root`). The job identifier is
derived from the Grid sub-path, so it stays unique in both cases.

## Stages based on an O2Physics workflow

Most checks are different analyses of the *same* AO2D files, so AQUA never runs
one workflow per check. An `O2Stage` only **declares** the workflows it needs;
the pipeline merges the declarations of every enabled O2 stage into a single DPL
topology and runs it once:

```
single_track_efficiency  →  o2-analysis-qa-efficiency (×2 suffixes)
                            + trackselection, multcenttable, ...       ┐
my_other_check           →  o2-analysis-something                      ├→ one topology
                            + trackselection  (requested twice, piped once)  ┘
```

Duplicates are dropped on `(executable, --workflow-suffix)`, so the same task can
still appear twice on purpose — that is what `suffixes: ["", "_withBkgEvents"]`
does. `--only` / `--skip` narrow the topology to the selected stages.

The topology is configured by the top-level **`o2:`** block, not by the stages,
since they share it:

| Key | Meaning |
| --- | --- |
| `configuration` | JSON given to every workflow as `--configuration json://…` |
| `granularity` | one or more of `dataset`, `run`, `job` — see below |
| `n_workers` | how many topologies run in parallel |
| `options` | arguments of the topology as a whole, appended after `--aod-file` |
| `shm_segment_size`, `timeout`, `fail_on_error`, `output` | as in `download` |

`options` is where the DPL flags that only make sense once the pipe is built go,
`--pipeline` first of all — `options: [--pipeline, "qa-efficiency:10"]` runs ten
parallel copies of that device. It names the **task**, not the executable
(`qa-efficiency`, not `o2-analysis-qa-efficiency`), and a `--workflow-suffix`
is part of the name, so `suffixes` multiply the devices to list:
`"qa-efficiency:10,qa-efficiency_el_mu:10"`. Per-workflow flags stay in the
stage's own `options`.

**`granularity` picks the levels results are produced at**, and accepts several
at once. `[dataset, run]` gives the whole campaign *and* every run separately,
which is what lets a check compare each run to the full sample:

| Level | Input | Result |
| --- | --- | --- |
| `dataset` | the per-run results, merged | `o2/dataset/AnalysisResults.root` |
| `run` | all the files of one run | `o2/<run>/AnalysisResults.root` |
| `job` | one AO2D at a time | `o2/<run>/<job>/AnalysisResults.root` |

**No topology is ever given more than one run**, `dataset` included: it is run
run by run and `hadd`-ed afterwards. A DPL topology keeps run-dependent state —
magnetic field, propagator, CTP configuration — that it does not rebuild
correctly when the run changes, so a multi-run topology stops propagating
tracks while still counting every MC particle. Measured on LHC26f11, ten runs
in one topology gave a tracking efficiency of 0.563 against 0.649 run by run,
with identical denominators and no error in the log. Asking for `dataset`
alone still produces the per-run files, but only the merged one is handed to
the stages.

Each stage may override `configuration`, and set `workflow`, `dependencies`,
`suffixes` and `options` if the defaults of the class do not fit.

**Converters are automatic.** When the production predates a table version, the
DPL error is parsed, the matching converter is prepended and the topology is
retried; once found, the converter is reused for the remaining runs.

```
<output_directory>/o2/
├── dataset/                    # granularity: dataset — the whole campaign
│   ├── merge.log               # full hadd output
│   └── AnalysisResults.root    # the per-run files, merged
├── 569945/                     # granularity: run
│   ├── input_files.txt         # what --aod-file @… was pointed at
│   ├── o2.log                  # full DPL output of this topology
│   ├── AnalysisResults.root    # shared by every O2 stage
│   └── 002/AnalysisResults.root    # granularity: job
└── 569946/...
```

The results are recorded in the manifest — under `runs.<run>.results` for a run
and at the top level for the whole dataset — so a later stage (a comparison, a
set of plots) can find them without re-running anything.

### Adding a new O2-based check

```python
from ..pipeline import register_stage
from .o2_stage import O2Stage


@register_stage("my_check")
class MyCheck(O2Stage):
    """One line on what this check verifies."""

    workflow = "o2-analysis-my-task"
    dependencies = ("o2-analysis-trackselection",)

    def analyse(self, dataset, results):        # optional
        self.log.info("Whole sample: %s", results.dataset)
        for run, path in results.runs.items():
            self.log.info("Run %s: %s", run, path)
        return dataset
```

`analyse` is called once the shared topology has run, with an `O2Results`
holding `.dataset` (the whole campaign), `.runs` and `.jobs` — whichever levels
`granularity` asked for. Do the histogram reading and the plots there; the
`aqua.plotting` helpers give you lazily-imported PyROOT, the shared figure
style, `TEfficiency` → graph conversion and ratio graphs.

### The manifest

`aqua_manifest.yml` records which runs, jobs and files belong to the campaign, and
where they live locally. It is rewritten after each stage and re-read on start-up,
so later stages can run on their own (`--only <stage>`) without querying the Grid
again.

## Adding a new check

1. Create `aqua/stages/my_check.py`:

   ```python
   from ..dataset import Dataset
   from ..pipeline import Stage, register_stage


   @register_stage("my_check")
   class MyCheck(Stage):
       """One-line description of what this check verifies."""

       def run(self, dataset: Dataset) -> Dataset:
           threshold = self.config.get("threshold", 0.9)     # from the YAML
           self.output_dir.mkdir(parents=True, exist_ok=True)

           for run in dataset.run_numbers:
               for path in dataset.runs[run].local_files:
                   self.log.info("Checking %s", path)
           return dataset
   ```

2. Import it in `aqua/stages/__init__.py`.
3. Add a `my_check:` block under `stages:` in the configuration.

The base class gives you `self.config` (this stage's YAML section, with dotted
lookup and path resolution), `self.output_dir`, `self.log`, and `self.ctx` for
campaign-wide settings such as the run selection and `dry_run`.

## Layout

```
AQUA/
├── run_aqua.py             entry point
├── configs/example.yml     documented configuration template
└── aqua/
    ├── cli.py              argument parsing
    ├── config.py           YAML loading, validation, path resolution
    ├── dataset.py          Dataset / RunSample / GridFile + manifest I/O
    ├── alien.py            alien_ls / alien_find / alien_cp wrappers with retries
    ├── o2.py               DPL topology building, execution, converter recovery
    ├── plotting.py         lazy PyROOT, figure style, efficiency/ratio graphs
    ├── pipeline.py         Stage base class, registry, pipeline runner
    ├── logger.py           logging setup
    └── stages/
        ├── download.py                 the download stage
        ├── o2_stage.py                 O2Stage base class + the shared topology
        └── single_track_efficiency.py  o2-analysis-qa-efficiency
```
