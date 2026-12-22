# Initial Setup

Complete these steps **once** on any new NERSC account before running any metatlas2 workflow (adding compounds, adding atlases, or running a targeted analysis).

Not on NERSC? Use [portable_laptop.md](portable_laptop.md) (Docker) or [portable_hpc.md](portable_hpc.md) (Dori and other HPC, Apptainer) instead.

---

## New analyst setup (NERSC)

These steps walk a brand-new analyst through everything needed to run metatlas2 on NERSC from scratch.

### 1. Set `METATLAS_DATA_DIR` and add `scripts/` to your PATH

`METATLAS_DATA_DIR` must point to the root of the shared metatlas data directory on the NERSC Community File System (CFS). All workflow paths (raw data, databases, project outputs) are derived from this variable.

Add the following lines to your `~/.bashrc` on NERSC:

```bash
echo 'export METATLAS_DATA_DIR="/global/cfs/cdirs/metatlas"' >> ~/.bashrc
echo 'export PATH="/global/common/software/m2650/metatlas2/scripts:${PATH}"' >> ~/.bashrc
source ~/.bashrc
```

`/global/common/software/m2650/metatlas2` is the production clone: msdata keeps it on `main`, in step with the `latest` image (see [raw_data_ingest.md](raw_data_ingest.md#production-deployment)). If your `~/.bashrc` still puts `/global/cfs/cdirs/metatlas/tools/metatlas2/scripts` on `PATH`, replace it: that is a development checkout, and its branch changes.

### 2. Install Jupyter kernel specs

The metatlas2 Jupyter kernels must be registered in your personal account before you can open curation notebooks in JupyterHub. Run this command from a NERSC login node terminal:

```bash
install_kernels.sh
```

This registers the `metatlas2` (latest image) and `metatlas2-dev` (latest image + the shared repository source at `/global/cfs/cdirs/metatlas/tools/metatlas2`) Jupyter kernels in your `~/.local/share/jupyter/kernels/` directory. Run this once. To also register a kernel pinned to a specific image tag, run `install_kernels.sh --tag <tag>` (e.g. `--tag sha-a1b2c3d`); `metatlas2.sh --image <tag> ...` does this automatically the first time it is used with a new tag.

> **Note:** `install_kernels.sh` requires `METATLAS_DATA_DIR` to be set (step 1) and `jupyter` to be available. On NERSC, `jupyter` is available in the default Python environment — no module load is needed.

### 3. Access JupyterHub

Curation notebooks are opened and run in NERSC JupyterHub:

1. Go to [https://jupyter.nersc.gov](https://jupyter.nersc.gov) in your browser.
2. Log in with your NERSC credentials (username + password + OTP).
3. Select **Login Node** or **Exclusive CPU node** to start up the interface. 

### Setup is complete!

You can now run any metatlas2 workflow. See the relevant doc for each command:

- [add_compounds_to_db.md](add_compounds_to_db.md) — add compounds to the main database (Note: DO NOT use unless you have run a validated reference standard on the JGI instruments)
- [add_atlases_to_db.md](add_atlases_to_db.md) — add custom atlases to the main database (selected by UID)
- [run_targeted_analysis.md](run_targeted_analysis.md) — run the full targeted analysis workflow
- [manual_curation_and_summary.md](manual_curation_and_summary.md) — curate identifications and export results

---

## Administrator setup (shared installation)

Note: STOP HERE if you are not the owner of the metatlas2 GitHub repository.

Run these steps once on behalf of all analysts. The container image (`ghcr.io/biorack/metatlas2`) is public, so pulling it needs no registry login.

### 1. Production clone

msdata owns the production clone and its schedule. Follow [raw_data_ingest.md](raw_data_ingest.md#production-deployment): it creates `/global/common/software/m2650/metatlas2`, pulls the image and installs `scripts/deploy/msdata.scrontab`, whose `update_prod` job keeps the clone and the image on `main` (it replaces the old `pull_latest.sh` cron job).

### 2. Shared development checkout

`/global/cfs/cdirs/metatlas/tools/metatlas2` is the shared development checkout used by the `metatlas2-dev` kernel. Nothing scheduled runs from it. Keep its directories setgid on the shared group, so files that `git` rewrites stay readable to the group:

```bash
git clone https://github.com/biorack/metatlas2.git /global/cfs/cdirs/metatlas/tools/metatlas2
chgrp -R <shared_group> /global/cfs/cdirs/metatlas/tools/metatlas2
chmod -R g+rX /global/cfs/cdirs/metatlas/tools/metatlas2
find /global/cfs/cdirs/metatlas/tools/metatlas2 -type d -exec chmod g+s {} +
```

Once the production clone is on analysts' PATH and the image is in the shifter cache, analysts only need to complete the **New analyst setup** steps above (set env vars, run `install_kernels.sh`) once per account.

---