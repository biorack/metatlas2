## Overview

**metatlas2** is a containerized Python package designed for high-throughput targeted metabolomics analysis. It allows a user to identify compounds from a formatted atlas that in their samples through automated peak detection, retention time correction, and interactive manual curation, generating a summary report, figures, and quantitative tables such as peak height and area.

### Key Features

- **Compound and Atlas Management**: Centralized DuckDB database for Compounds and reference Atlases with PubChem metadata integration. Also stores all completed Projects with metadata (e.g., Project database location on disk) to facilitate meta-analyses.
- **Automated RT Alignment**: Polynomial, linear, or median offset retention time correction using a subset of LCMSRun files (i.e., quality control samples) and a subset of Compounds (e.g., a pre-defined Atlas with historical RTs for quality controlled Compounds)
- **MS1 and MS2 Data Extraction**: Automated MS1 and MS2 data extraction and matching to user-defined reference compounds (i.e., an Atlas of Compounds)
- **MS2 Hit Detection**: Automated extracted MS2 spectral matching against a reference libraries of MSMS data
- **Interactive Curation GUI**: Jupyter notebook and Dash application interactive interfaces for manual peak review, validation, and notes storage
- **Batch Processing**: Support for SLURM cluster submission or real-time runs on a dedicated HPC node or local machine
- **Container-Based Deployment**: Reproducible environment using Shifter (NERSC), Docker (laptops) or Apptainer (Dori and other HPC) containers
- **Flexible Configuration**: Standardized, YAML-based configuration for creating new Compounds, Atlases, and Analyses

### Workflow Stages for a Typical Targeted Analysis

| # | Stage | Interface | Description |
|---|-------|-----------|-------------|
| 1 | **Project Setup** | CLI | Initialize Project file system locations and database, retrieve and store LCMSRun files from disk |
| 2 | **RT Alignment** | CLI | Fit and apply retention time correction models to empirical data |
| 3 | **Auto Identification** | CLI | Extract MS1/MS2 data from LCMSRun files and score MS2 hits against MSMS reference database |
| 4 | **Manual Curation** | JupyterLab NB | Interactive GUI-based peak review and validation to select retention time windows and vet MS2 data |
| 5 | **Analysis Summary** | JupyterLab NB/CLI | Export validated results and summary statistics after curation |

---

## Quick Start

### First-Time Setup (NERSC Production)

For new users or new machines, complete the one-time setup:

```bash
# Set environment variables (ideally in .bashrc)
export METATLAS_DATA_DIR="/global/cfs/cdirs/metatlas"
export PATH="/global/common/software/m2650/metatlas2/scripts:${PATH}"   # production clone, kept on main

# Install Jupyter kernel specs
install_kernels.sh
```

See **[initial_setup.md](docs/initial_setup.md)** for complete setup instructions.

### Running a Workflow

```bash
# 1. (Only if needed) Add compounds to the main database
#    ONLY add compounds from reference standards that you have annotated
metatlas2.sh add-compounds \
    --input_csv compounds.csv

# 2. (Only for custom atlases) Add an atlas to the main database, then select it
#    with `ATLAS.uid` in the analysis config. Atlases in the shared master atlas
#    sheet are selected with `ATLAS.tags` instead and need no separate step.
metatlas2.sh add-atlases \
    --config_path create_atlases.yaml

# 3. Run targeted analysis (will generate notebooks for manual curation)
metatlas2.sh run \
    --config analysis.yaml \
    --project 20260101_JGI_XX_000000_MYPROJECT_HILICZ_TESTXXXX \
    --rt-align-num 0 \
    --analysis-num 0
```

On NERSC, file arguments are ordinary paths (absolute or relative to your current directory). Off NERSC, they are file names in `$METATLAS_DATA_DIR/configs/`.

See **[add_compounds_to_db.md](docs/add_compounds_to_db.md)**, **[add_atlases_to_db.md](docs/add_atlases_to_db.md)**, and **[run_targeted_analysis.md](docs/run_targeted_analysis.md)** for complete details.

### Running off NERSC (portable mode)

You need only your `.h5` files and an analysis config; the image and database are downloaded
automatically.

- **Laptop or workstation (Docker)**: [portable_laptop.md](docs/portable_laptop.md)
- **Dori or another HPC cluster (Apptainer)**: [portable_hpc.md](docs/portable_hpc.md)
- **Developing code (Docker sandbox)**: [sandbox_development.md](docs/sandbox_development.md)

[portable_mode.md](docs/portable_mode.md) covers what they have in common.

### Managing centralized atlas tags

See **[update_centralized_atlas_tags.md](docs/update_centralized_atlas_tags.md)** for
instructions on managing tags in the shared Google Sheet.

---

## Documentation

### Getting Started

| Document | Description |
|----------|-------------|
| **[initial_setup.md](docs/initial_setup.md)** | Complete first-time setup instructions for analysts and administrators (NERSC) |
| **[portable_laptop.md](docs/portable_laptop.md)** | Run a targeted analysis on your laptop with Docker |
| **[portable_hpc.md](docs/portable_hpc.md)** | Run a targeted analysis on Dori or another HPC cluster with Apptainer |
| **[portable_mode.md](docs/portable_mode.md)** | Reference for running off NERSC: inputs, data folder, config rules, troubleshooting |

### User Guides

| Document | Description |
|----------|-------------|
| **[add_compounds_to_db.md](docs/add_compounds_to_db.md)** | Add compounds to the central database with PubChem metadata retrieval |
| **[add_atlases_to_db.md](docs/add_atlases_to_db.md)** | Create and manage reference atlases for targeted analysis |
| **[update_centralized_atlas_tags.md](docs/update_centralized_atlas_tags.md)** | Retrieve and update tags in the centralized atlas Google Sheet |
| **[run_targeted_analysis.md](docs/run_targeted_analysis.md)** | Main workflow execution: project setup, RT alignment, and auto identification |
| **[manual_curation_and_summary.md](docs/manual_curation_and_summary.md)** | Interactive GUI for manual peak curation and summary generation |
| **[standards_annotation_workflow.md](docs/standards_annotation_workflow.md)** | Analyst guide to standards annotation, review, alignment, and atlas/MS/MS deposition |
| **[untargeted_workflow.md](docs/untargeted_workflow.md)** | Automated untargeted pipeline: LIMS project discovery, MZmine, GNPS2 FBMN, zip/Google Drive upload |
| **[progress_tracking.md](docs/progress_tracking.md)** | The "Metabolomics_Tracking" sheet: automatic progress of targeted, untargeted and standards-annotation runs |
| **[raw_data_ingest.md](docs/raw_data_ingest.md)** | Raw file conversion (.raw → .mzML → .h5), LIMS file-table sync, S3 archive and their email reports |
| **[production_checks.md](docs/production_checks.md)** | Checking production after a deploy: automated checks, then ingest, untargeted and targeted test runs |

### Developer Resources

| Document | Description |
|----------|-------------|
| **[sandbox_development.md](docs/sandbox_development.md)** | Developer sandbox: test code changes end to end on a small dataset with Docker |
| **[codebase_overview.md](docs/codebase_overview.md)** | Programmer-oriented reference: module structure, workflow phases, and key classes |
| **[database_schema.md](docs/database_schema.md)** | Complete database schema documentation including table structures and relationships |
| **[parquet_query.md](docs/parquet_query.md)** | Parquet output layout and querying MS1/MS2 data |
| **[development_and_testing.md](docs/development_and_testing.md)** | System test setup, fixture generation, CI/CD pipeline, and code quality tools |

---