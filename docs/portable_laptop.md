# Running a targeted analysis on your laptop (Docker)

This guide runs the full targeted workflow (setup, RT alignment, auto-identification,
curation, summary) on a macOS, Linux or Windows (WSL 2) machine. Apple silicon and Intel
Macs are both supported. For background on any step, see [portable_mode.md](portable_mode.md).

---

## One-time setup

### 1. Install Docker

- **macOS / Windows**: install [Docker Desktop](https://www.docker.com/products/docker-desktop)
  and start it. On Windows, enable WSL 2 integration and run every command below inside WSL.
- **Linux**: install [Docker Engine](https://docs.docker.com/engine/install/). If you later see
  `docker: permission denied`, run `sudo usermod -aG docker $USER`, then log out and back in.

Then give Docker enough resources. Docker Desktop limits containers to part of your
machine: open **Settings → Resources** and set **Memory** to at least 16 GB (more for large
projects) and **CPUs** to most of your cores. `metatlas2.sh run` prints how much it can use
and warns below 8 GB.

Check: `docker --version`

### 2. Get `metatlas2.sh`

```bash
git clone https://github.com/biorack/metatlas2.git ~/metatlas2
```

### 3. Choose a data folder

Pick a folder with room for your raw data and results, then add these lines to `~/.zshrc`
(macOS) or `~/.bashrc` (Linux/WSL) and open a new terminal:

```bash
export METATLAS_DATA_DIR="${HOME}/metatlas_data"
export PATH="${HOME}/metatlas2/scripts:${PATH}"
```

On Windows, keep the data folder inside the WSL file system (for example under `~`), not
under `/mnt/c/`, which is much slower.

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

### 5. Find your atlas UIDs

The first `metatlas2.sh` command downloads the image (~2.5 GB) and the main database, so it
takes a few minutes. Later commands start in seconds.

```bash
metatlas2.sh get-atlases query --chromatography HILICZ --polarity POS
metatlas2.sh get-atlases query --chromatography HILICZ --polarity NEG
```

Note the UIDs of the QC, ISTD and reference atlases you want. To use your own atlas instead,
see [Atlases](portable_mode.md#atlases-use-uids-not-tags).

### 6. Write the analysis config

```bash
mkdir -p "${METATLAS_DATA_DIR}/configs"
cp ~/metatlas2/configs/example_configs/analyses/jgi_default_hilicz_config.yaml \
   "${METATLAS_DATA_DIR}/configs/my_analysis.yaml"
```

Edit `my_analysis.yaml`: set `GENERAL.owner`, put the UIDs from step 5 in every `ATLAS` block
(`uid: ...`), set `upload_to_gdrive: false`, and set `GENERAL.max_workers` to the number of
CPUs Docker can use. See [The analysis config](portable_mode.md#the-analysis-config).

### 7. Run

Pass the config by file name only:

```bash
metatlas2.sh run \
    --config my_analysis.yaml \
    --project 20260101_JGI_XX_000000_MYPROJECT_HILICZ_TESTXXXX
```

This runs project setup, RT alignment and auto-identification, and writes curation notebooks
to `$METATLAS_DATA_DIR/projects/targeted_outputs/<owner>/<user>/<project_name>/RTA0/TGA0/`.
All `run` options (`--rt-align-num`, `--analysis-num`, `--analysis-subset`,
`--skip-curation`, …) are described in [run_targeted_analysis.md](run_targeted_analysis.md).

### 8. Curate and summarize

```bash
metatlas2.sh jupyter
```

Open `http://localhost:8889/lab` (use `--port PORT` if 8889 is taken). Open the curation
notebook, run the GUI cell, click **Open Dash App** (`http://localhost:8050/`), curate, click
**Save & exit**, then run the summary cell. See
[manual_curation_and_summary.md](manual_curation_and_summary.md).

You can keep JupyterLab open while you re-run `metatlas2.sh run` in another terminal.

---

## Troubleshooting

### `Cannot connect to the Docker daemon`
Start Docker Desktop (or `sudo systemctl start docker` on Linux) and try again.

### The run is killed, or stops with no error message
Docker ran out of memory. Raise **Memory** in Docker Desktop → Settings → Resources, or lower
`GENERAL.max_workers`.

### GUI not reachable at `localhost:8050`
- The GUI starts from the curation notebook, not from `metatlas2.sh run`.
- If 8050 is busy, the app uses the next free port (up to 8069): use the link the cell prints.
- On a remote Linux machine, forward the ports: `ssh -L 8889:localhost:8889 -L 8050:localhost:8050 user@host`
  (VS Code Remote SSH does this automatically).

### `port is already allocated` when starting `jupyter`
Another JupyterLab from `metatlas2.sh jupyter` (or the sandbox) is still running and holds the
GUI ports 8050–8069. Use the one that is running, or stop it with Ctrl+C first. If a different
program is using port 8889, start JupyterLab with `--port 8890`.

For other messages, see [portable_mode.md](portable_mode.md#troubleshooting).
