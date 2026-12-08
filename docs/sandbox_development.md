# Developer sandbox (Docker)

The sandbox is for **changing metatlas2's code** and testing it end to end off NERSC. To run
an analysis on your own data, see [portable_laptop.md](portable_laptop.md) instead.

It runs the **whole** targeted workflow on a small, fixed dataset. On each launch it builds a
fresh database (compounds → atlases → MS/MS refs), then runs project setup → RT alignment →
auto-identification → curation GUI → summary. The code it runs comes from your local clone,
while the Python environment comes from the image.

## Prerequisites

- Docker, set up as in [portable_laptop.md](portable_laptop.md#1-install-docker).
- A clone of the repository with `scripts/` on your `PATH`
  (see [portable_laptop.md](portable_laptop.md#2-get-metatlas2sh)).
  `METATLAS_DATA_DIR` is not needed: the sandbox uses `~/.metatlas2-sandbox/`.

The sandbox needs Docker; it does not run under Apptainer.

## Developer workflow

0. **Check that the sandbox data package is current.** The Zenodo package holds only the subset
   `.h5` files. Everything else the sandbox uses lives in the repo under `sandbox/inputs/`
   (compounds, atlases, MS/MS refs, config templates), so you change those in your branch like
   any other code. Publish a new package only when the h5 data must change: new runs, or atlas
   m/z or RT windows that the current subset doesn't cover. See
   [Updating the sandbox data package](#updating-the-sandbox-data-package).
1. **Create a branch before editing anything.** The sandbox refuses to start on `main` or a
   detached HEAD:
   ```bash
   cd ~/metatlas2
   git switch main && git pull
   git switch -c my-feature
   ```
2. **Launch:**
   ```bash
   metatlas2.sh --sandbox                 # latest image
   metatlas2.sh --sandbox --image sha-abc1234   # a specific image's Python environment
   ```
   This downloads the package (first time, or when `ZENODO_SANDBOX_DATA_DOI` changes) to
   `~/.metatlas2-sandbox/`, **wipes the sandbox DB, configs and outputs**, and opens JupyterLab
   at `http://localhost:8889/lab/tree/sandbox_workflow.ipynb`. With `--image TAG`, the notebooks
   run on a kernel named `metatlas2-TAG` that uses that image's environment.
3. **Run and iterate.** Run the notebook top to bottom. Part 1 builds the DB (it skips itself if
   the DB already exists), and Part 2 runs the workflow. Edit code in your clone on your machine,
   then use **Kernel → Restart Kernel** and re-run. Your clone is mounted read-only and comes first
   on `PYTHONPATH`, so edits take effect without rebuilding anything. To keep earlier results for
   comparison, change `rt_alignment_number` and/or `analysis_number` before re-running Part 2.
   Every run from this launch is kept until the next `--sandbox` launch.
4. **Curate and summarize.** Open the generated curation notebooks in
   `projects/targeted_outputs/jgi/<user>/<project>/RTA<N>/TGA<M>/`, run the GUI
   (`http://localhost:8050/`), then run the summary.
5. **Commit and open a PR from your machine** (not from inside the container):
   ```bash
   git add -p && git commit
   git push -u origin my-feature
   ```
   Then open a pull request into `main` on GitHub. CI runs the unit and system tests.

## What lives where

```
sandbox/
├── sandbox_workflow.ipynb          # copied to ~/.metatlas2-sandbox/ on each launch
├── inputs/                         # read directly from your clone by the notebook
│   ├── compounds.csv
│   ├── atlases/*.tsv
│   ├── msms_refs.tab
│   ├── modelseed.tsv               # copied into the sandbox DB folder on each launch
│   └── configs/                    # templates; ${...} placeholders are filled by the notebook
│       ├── atlases_config.yaml
│       ├── msms_refs_config.yaml
│       └── analysis_config.yaml    # atlas UIDs are filled in after add-atlases runs
├── prepare_sandbox_data_package.sh # (NERSC) build + publish the h5 package
└── subset_h5.py                    # shrinks h5 files to the atlas windows

~/.metatlas2-sandbox/               # METATLAS_DATA_DIR inside the sandbox
├── raw_data/jgi/20260101_JGI_XX_000000_SANDBOX_test_EXP000_HILICZ_TESTXXXX/*.h5   # from Zenodo
├── sandbox_workflow.ipynb
├── configs/                        # rendered configs (reset each launch)
├── databases/main_db/              # sandbox DB (reset each launch)
└── projects/targeted_outputs/      # outputs (reset each launch)
```

To force a fresh download of the package, delete `~/.metatlas2-sandbox/`.

## Updating the sandbox data package

On NERSC, from your branch:

```bash
export ZENODO_ACCESS_TOKEN=...      # Zenodo token with deposit access
sandbox/prepare_sandbox_data_package.sh                       # build + publish
sandbox/prepare_sandbox_data_package.sh /tmp/pkg --skip-zenodo-upload   # build only, to test
```

The script copies the runs listed at its top from the source production project, shrinks them
with `subset_h5.py` to the windows in `sandbox/inputs/atlases/*.tsv`, publishes a new Zenodo
version, and updates `ZENODO_SANDBOX_DATA_DOI` in `scripts/metatlas2.sh`. **Commit that change**
on your branch so others get the new package.

---


## Troubleshooting

### `the sandbox runs your local clone ..., which is on 'main'`
Create a feature branch first: `git switch -c <branch-name>`.

### My code changes have no effect
Restart the notebook kernel (**Kernel → Restart Kernel**) after editing. Changes to
`pyproject.toml` or the `Dockerfile` need a new image: they are not picked up from your clone.

### Notebook asks to select a kernel
The generated notebooks expect `metatlas2` (latest) or `metatlas2-<tag>`. Launch with the same
image you ran the workflow with (`metatlas2.sh --sandbox --image <tag>`).

### `port is already allocated`
Another JupyterLab from `metatlas2.sh jupyter` or `--sandbox` is still running. Stop it with Ctrl+C.
