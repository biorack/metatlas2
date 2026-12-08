# Running a targeted analysis on Dori or another HPC cluster (Apptainer)

On clusters without Docker or Shifter, `metatlas2.sh` uses **Apptainer** (or Singularity),
which Dori provides. The workflow, data layout and config rules are the same as on a laptop;
see [portable_mode.md](portable_mode.md) for background on any step.

Any cluster with Apptainer 1.0+ (or Singularity 3.6+) on `PATH` works the same way. Dori
details below that you may need to adapt elsewhere are marked *(Dori)*.

---

## One-time setup

### 1. Get `metatlas2.sh`

On a login node:

```bash
git clone https://github.com/biorack/metatlas2.git ~/metatlas2
```

### 2. Choose a data folder

Use group or scratch storage with room for your raw data, results and the ~2.5 GB container
image: **not** your home directory, which is usually small. Add these lines to `~/.bashrc`
and open a new shell:

```bash
export METATLAS_DATA_DIR="/clusterfs/jgi/groups/<group>/<you>/metatlas_data"   # (Dori) adjust
export PATH="${HOME}/metatlas2/scripts:${PATH}"
```

### 3. Download the image and database (on a login node)

```bash
metatlas2.sh get-atlases query --chromatography HILICZ --polarity POS
```

The first command converts the image for Apptainer (this can take several minutes) and downloads the main
database, then lists atlases. Run it on a **login node**: compute nodes may not have internet
access. Later commands reuse the converted image in `$METATLAS_DATA_DIR/.apptainer/`, and
check for a new one only when the registry can be reached.

---

## Running an analysis

### 4. Copy your raw data

Copy the project's `.h5` files from NERSC to
`$METATLAS_DATA_DIR/raw_data/<owner>/<project_name>/` (`<owner>` is `jgi` or `egsb`):

```bash
mkdir -p "${METATLAS_DATA_DIR}/raw_data/jgi"
rsync -av --include='*/' --include='*.h5' --exclude='*' \
    <nersc_user>@dtn01.nersc.gov:/global/cfs/cdirs/metatlas/raw_data/jgi/20260101_JGI_XX_000000_MYPROJECT_HILICZ_TESTXXXX \
    "${METATLAS_DATA_DIR}/raw_data/jgi/"
```

For large projects, Globus is faster.

### 5. Write the analysis config

```bash
mkdir -p "${METATLAS_DATA_DIR}/configs"
cp ~/metatlas2/configs/example_configs/analyses/jgi_default_hilicz_config.yaml \
   "${METATLAS_DATA_DIR}/configs/my_analysis.yaml"
```

Edit `my_analysis.yaml`: set `GENERAL.owner`, put atlas UIDs in every `ATLAS` block
(`uid: ...`, from `get-atlases query`), set `upload_to_gdrive: false`, and set
`GENERAL.max_workers` to the number of CPUs you will request. See
[The analysis config](portable_mode.md#the-analysis-config).

### 6. Run interactively

Don't run analyses on a login node. Start an interactive job, then run as on a laptop:

```bash
salloc --cpus-per-task=8 --mem=64G --time=03:00:00   # (Dori) add the account/partition/QOS you use
metatlas2.sh run \
    --config my_analysis.yaml \
    --project 20260101_JGI_XX_000000_MYPROJECT_HILICZ_TESTXXXX
```

The config is passed by file name only. All `run` options are described in
[run_targeted_analysis.md](run_targeted_analysis.md).

### Run as a batch job

`metatlas2.sh submit` is NERSC-only. On Dori, put the same command in your own sbatch script:

```bash
#!/bin/bash
#SBATCH --job-name=metatlas2
#SBATCH --cpus-per-task=8
#SBATCH --mem=64G
#SBATCH --time=03:00:00
#SBATCH --output=metatlas2_%j.log
# (Dori) add the #SBATCH lines for your account, partition and QOS

export METATLAS_DATA_DIR="/clusterfs/jgi/groups/<group>/<you>/metatlas_data"
export PATH="${HOME}/metatlas2/scripts:${PATH}"

metatlas2.sh run \
    --config my_analysis.yaml \
    --project 20260101_JGI_XX_000000_MYPROJECT_HILICZ_TESTXXXX
```

Submit it with `sbatch run_metatlas2.sh`. If the job's node can't reach the internet, it uses
the image and database already downloaded in step 3.

### 7. Curate and summarize

The curation GUI runs in your browser, connected to Dori through an SSH tunnel.

1. On Dori, start JupyterLab, preferably inside an interactive job (`salloc` as in step 6):
   ```bash
   metatlas2.sh jupyter
   ```
   It prints a URL with a one-time token, and the tunnel command to run, for example:
   ```
   http://localhost:8889/lab?token=3f9c...
   ssh -L 8889:n0123:8889 -L 8050:n0123:8050 you@<login host>
   ```
2. On your laptop, run the printed `ssh -L ...` command, replacing `<login host>` with the Dori
   login host you normally use. Keep it open while you work.
3. Open the URL (with the token) in your laptop's browser. Open the curation notebook, run the
   GUI cell, click **Open Dash App**, curate, click **Save & exit**, then run the summary cell.
   See [manual_curation_and_summary.md](manual_curation_and_summary.md).

If the GUI cell says the app is on a port other than 8050 (another user may hold 8050 on a
shared node), add `-L <port>:<node>:<port>` to your tunnel command.

> **Security on shared nodes**: JupyterLab requires its token, so only you can use it. The
> curation GUI (Dash) has no login, and while it is open, other users of the cluster who can
> reach that node and port can view it. Click **Save & exit** when you finish curating, and
> stop JupyterLab (Ctrl+C) when you are done.

---

## Troubleshooting

### `no container runtime found`
Check `which apptainer singularity`. On some clusters you must `module load apptainer` first.

### Disk quota exceeded during the first run
Apptainer's cache defaults to your home directory. `metatlas2.sh` puts it in
`$METATLAS_DATA_DIR/.apptainer/cache` unless you have set `APPTAINER_CACHEDIR` yourself. Make
sure `METATLAS_DATA_DIR` is on group or scratch storage. If the problem is `/tmp` on the login
node, set `export APPTAINER_TMPDIR=$METATLAS_DATA_DIR/.apptainer/tmp` (and create it).

### `could not pull ghcr.io/biorack/metatlas2:latest and no local copy exists`
The node has no internet access. Run step 3 on a login node first.

### `Warning: could not check ... in the registry (offline?)`
Expected on compute nodes without internet: the run uses the image you already have.

### A cluster has both Docker and Apptainer
`metatlas2.sh` prefers Docker. Set `export METATLAS2_RUNTIME=apptainer` to choose Apptainer.

### The tunnel connects, but the page does not load
Check that the node name and port in your `ssh -L` command match what `metatlas2.sh jupyter`
printed, and that the JupyterLab job is still running.

For other messages, see [portable_mode.md](portable_mode.md#troubleshooting).
