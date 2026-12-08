# Running metatlas2 off NERSC (portable mode)

Off NERSC, `metatlas2.sh` runs the same targeted workflow in **portable mode**: it runs the
metatlas2 container with Docker (laptops, workstations) or Apptainer (Dori and other HPC
systems), and works only on data in one folder that you choose.

## Which guide do I need?

| You want to… | Guide |
|---|---|
| Run a targeted analysis on your laptop or workstation | **[portable_laptop.md](portable_laptop.md)** (Docker) |
| Run a targeted analysis on Dori or another HPC cluster | **[portable_hpc.md](portable_hpc.md)** (Apptainer) |
| Change the code and test it end to end on a small dataset | **[sandbox_development.md](sandbox_development.md)** (Docker) |

Those guides are step-by-step. This page is the reference they share.

---

## What you provide

Only three things:

1. **A container runtime**: Docker on a laptop, Apptainer on an HPC system.
2. **Your raw data as `.h5` files** (not `.raw`; see [Raw data](#raw-data)).
3. **An analysis config** that selects atlases by UID (see [The analysis config](#the-analysis-config)).

Everything else is downloaded automatically on the first run:

| What | Size | Where it goes |
|---|---|---|
| The metatlas2 image (`ghcr.io/biorack/metatlas2:latest`) | ~2.5 GB | Docker's image store, or `$METATLAS_DATA_DIR/.apptainer/` |
| The main database (compounds, atlases, MS/MS refs), from Zenodo | ~140 MB | `$METATLAS_DATA_DIR/databases/main_db/` |
| The ModelSEED table, used by the summary | ~13 MB | `$METATLAS_DATA_DIR/databases/modelseed_db/` |

Each run checks for a newer image and database and downloads it if there is one.

---

## The data folder (`METATLAS_DATA_DIR`)

All metatlas2 data lives under one folder, named by the `METATLAS_DATA_DIR` environment
variable. The container can see only this folder.

```
$METATLAS_DATA_DIR/
├── raw_data/<owner>/<project_name>/*.h5   # your raw data (you copy it here)
├── configs/                               # every config/CSV you pass to metatlas2.sh (you create these)
├── databases/                             # downloaded automatically
├── projects/targeted_outputs/<owner>/<user>/<project_name>/   # results
├── exports/                               # get-atlases fetch / get-db-table output by default
└── logs/
```

---

## Raw data

Raw data must be `.h5` files produced by the NERSC conversion pipeline. `.raw` → `.h5`
conversion runs only on NERSC. Copy the project folder from NERSC, for example:

```bash
# from your laptop or Dori; <owner> is jgi or egsb
mkdir -p "${METATLAS_DATA_DIR}/raw_data/<owner>"
rsync -av --include='*/' --include='*.h5' --exclude='*' \
    <nersc_user>@dtn01.nersc.gov:/global/cfs/cdirs/metatlas/raw_data/<owner>/<project_name> \
    "${METATLAS_DATA_DIR}/raw_data/<owner>/"
```

(Globus between the NERSC DTN endpoint and your machine works too, and is faster for large projects.)

The folder must be `$METATLAS_DATA_DIR/raw_data/<owner>/<project_name>/`:
- `<owner>` must match `GENERAL.owner` in your config: `jgi` or `egsb`. It also selects the
  file-name rules used to tell QC, ISTD, blank and sample runs apart, so the `.h5` file names
  must follow the JGI/EGSB naming convention (see
  [LCMS file categorization](run_targeted_analysis.md#lcms-file-categorization)).
- `<project_name>` must match `--project` exactly and have at least 5 underscore-separated
  fields, e.g. `20260101_JGI_XX_000000_MYPROJECT_HILICZ_TESTXXXX`.

---

## The analysis config

Start from an example in the repository:

```bash
mkdir -p "${METATLAS_DATA_DIR}/configs"
cp <repo>/configs/example_configs/analyses/jgi_default_hilicz_config.yaml \
   "${METATLAS_DATA_DIR}/configs/my_analysis.yaml"
```

Then edit it:
- `GENERAL.owner`: `jgi` or `egsb`, matching your `raw_data/<owner>/` folder.
- Every `ATLAS` block: `uid: <atlas uid>`, not `tags:` (see [Atlases](#atlases-use-uids-not-tags)).
- `upload_to_gdrive: false`, unless you set up [Google Drive upload](#google-drive-upload-optional).
- `GENERAL.max_workers`: the number of parallel workers for data extraction (default 2).
  Set it to the number of CPUs you can use.

All the settings are described in [run_targeted_analysis.md](run_targeted_analysis.md#config-file-analysisyaml).

### Config files are passed by name

Files you pass to `metatlas2.sh` must be in `$METATLAS_DATA_DIR/configs/`. Pass only the file
name, or a path relative to that folder such as `myproject/config.yaml`:

```bash
metatlas2.sh run --config my_analysis.yaml ...            # reads $METATLAS_DATA_DIR/configs/my_analysis.yaml
```

This applies to `run --config`, `add-atlases`/`add-msms-refs`/`standards-annotation --config_path`
and `add-compounds --input_csv`. An absolute path, or a path containing `..`, is rejected
with a message telling you where to move the file.

Paths written *inside* a file (such as the atlas tables listed in an `add-atlases` config, or
`GENERAL.msms_refs_path`) and `--output_path` values are used as they are: give them as
absolute paths inside `$METATLAS_DATA_DIR`.

---

## Atlases: use UIDs, not tags

The centralized atlas Google Sheet is available only on NERSC, so a config that uses
`ATLAS.tags` stops with an error. Select every atlas with `ATLAS.uid` instead:

- **An atlas already in the main database** (this includes the JGI production atlases): find
  its UID with
  ```bash
  metatlas2.sh get-atlases query --chromatography HILICZ --polarity POS
  ```
- **Your own atlas**: add it to your copy of the database, then use the UID it prints
  (see [add_atlases_to_db.md](add_atlases_to_db.md)):
  ```bash
  metatlas2.sh add-atlases --config_path my_atlases.yaml --custom
  ```

If a config names a UID that isn't in your database, the run stops with an error that names it.

---

## Main database updates

When a new version of the main database is published, the next `metatlas2.sh` command
downloads it.

> **A new version replaces your copy, including any atlases you added with `add-atlases`.**
> To keep your copy, add `--skip-db-update` to every command (or re-add your atlases after
> an update).

---

## Curation and summary

```bash
metatlas2.sh jupyter
```

This starts JupyterLab in the container and prints the address to open. Open the generated
curation notebook in
`projects/targeted_outputs/<owner>/<user>/<project_name>/RTA<N>/TGA<M>/`, run the GUI cell,
click **Open Dash App**, curate, then run the summary cell. See
[manual_curation_and_summary.md](manual_curation_and_summary.md).

---

## Google Drive upload (optional)

Install rclone on the host and run `rclone config` to create a Google Drive remote. Then set
`GENERAL.gdrive_subfolder: <FOLDER_ID>` and `upload_to_gdrive: true` in the config.
`~/.config/rclone` is made available to the container. Without a matching rclone remote,
the upload step only logs a warning.

---

## NERSC-only commands

`submit` (NERSC's Slurm wrapper), `update-tags` (edits the atlas sheet) and `convert-raw`
(raw file conversion) run only on NERSC. On Dori, use your own sbatch script instead of
`submit` (see [portable_hpc.md](portable_hpc.md#run-as-a-batch-job)).

---

## Troubleshooting

| Message | Fix |
|---|---|
| `METATLAS_DATA_DIR is not set` | Add `export METATLAS_DATA_DIR=...` to `~/.bashrc` (`~/.zshrc` on macOS) and open a new terminal. |
| `no container runtime found` | Install Docker (laptop), or use a system with Apptainer. |
| `uses 'tags', but local (non-NERSC) runs cannot access the centralized atlas sheet` | Replace `ATLAS.tags` with `ATLAS.uid` ([Atlases](#atlases-use-uids-not-tags)). |
| `--config takes a file name in $METATLAS_DATA_DIR/configs, not a path` | Move the file into `$METATLAS_DATA_DIR/configs/` and pass only its name. |
| `Unknown owner '...'. Expected one of: ['jgi', 'egsb']` | `GENERAL.owner` (and the `raw_data/<owner>/` folder) must be `jgi` or `egsb`. |
| `Raw data directory not found` | Check that the `.h5` files are in `$METATLAS_DATA_DIR/raw_data/<owner>/<project_name>/`. |
| `Main database not found` | The download failed, or you used `--skip-db-update` before any DB was downloaded. Re-run without `--skip-db-update`. |
| `Could not parse short project name` | The project name needs at least 5 underscore-separated fields. |
| The notebook asks you to select a kernel | Open it from `metatlas2.sh jupyter`, which registers the `metatlas2` kernel. |

Runtime-specific problems are covered in [portable_laptop.md](portable_laptop.md#troubleshooting)
and [portable_hpc.md](portable_hpc.md#troubleshooting).

---

## For maintainers: publishing the main database

Portable-mode users get the database from Zenodo, not from NERSC. Publish a new version
whenever the NERSC main database changes in a way they need: a schema change, or new
compounds, atlases or MS/MS references. On NERSC:

```bash
export ZENODO_ACCESS_TOKEN=...      # token with deposit:write and deposit:actions
scripts/upload_main_db_to_zenodo.sh
```

The script publishes a new version and updates `ZENODO_MAIN_DB_DOI` in `scripts/metatlas2.sh`.
Commit and push that change; users download the new database on their next command.
