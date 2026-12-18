# Running a Targeted Analysis Workflow

`metatlas2.sh run` (module `metatlas2.targeted.run_targeted_analysis`) is the main entry point for the metatlas2 pre-curation workflow. It orchestrates three sequential stages:

1. **Project Setup** — creates a project output directory, project database, and retrieves raw LCMS run files on disk.
2. **RT Alignment** — fits a polynomial retention-time correction model using QC compounds and QC LCMS run files and applies it to all target atlases supplied in the analysis configuration file (unless an `--analysis-subset` flag is provided).
3. **Auto Identification** — extracts MS1/MS2 data, scores any MS2 hits against a reference library, applies RT-aligned peak windows, and generates Jupyter notebooks for manual curation via a GUI.

The script can be run directly (`run` subcommand) or submitted as a Slurm batch job (`submit` subcommand). An optional `--skip-curation` flag bypasses the manual GUI step and applies automatic curation defaults, then runs the analysis summary directly.

---

## Prerequisites

Complete the one-time environment setup described in [initial_setup.md](initial_setup.md) before running this workflow. If you are running **outside NERSC**, follow [portable_laptop.md](portable_laptop.md) (Docker) or [portable_hpc.md](portable_hpc.md) (Dori and other HPC, Apptainer) instead. Additionally:

- The main metatlas database contains the compounds referenced by the centralized atlas sheet. New compounds still need to be added with `metatlas2.sh add-compounds` (see [add_compounds_to_db.md](add_compounds_to_db.md)); analysis atlas records are generated from the shared Google Sheet when the project is set up.
- Each `ATLAS` section must specify exactly one selector: `tags` to use matching rows from the shared centralized atlas Google Sheet, or `uid` to reuse an atlas already in the main database. Tag-based configs need sheet access and configured service-account credentials, so they only work on NERSC; off NERSC (portable mode) a config with `tags` stops with an error. UID-based configs work everywhere.
- LCMS run data files in `.h5` format are present at the expected path under `$METATLAS_DATA_DIR/raw_data/<owner>/<project_name>/`. See [Raw data file placement](#raw-data-file-placement) below. Note: you may want to check first that there were no failed file conversions - in the raw data directory for your project, there should be equal numbers of .raw, .h5, and .mzML files and no files with the suffix .failed or .progress.
- For tag selectors, the configured tags must select at least one row for each chromatography/polarity combination. Project setup filters the sheet, creates or reuses a normal atlas record in the main database, and saves the selected tags and resulting UID in the project config snapshot. For UID selectors, setup verifies that the atlas exists and matches the configured chromatography, polarity, and category. Downstream workflow stages use the resolved UID, so later sheet edits do not change an existing project.

Custom atlases that are not in the shared sheet can be added first with `metatlas2.sh add-atlases`; use the resulting atlas UID in the analysis config. The UID is validated against the main database during project setup.

---

## Raw data file placement

Raw LCMS data must be in `.h5` (HDF5) format. Place all files for a project directly in:

```
$METATLAS_DATA_DIR/raw_data/<owner>/<project_name>/
```

- `<owner>` must match the `GENERAL.owner` field in your analysis config YAML (e.g. `jgi`, `egsb`). This dictates where the raw files are searched for, and where the results are stored.
- `<project_name>` must match the `--project` argument passed to `metatlas2.sh run` **exactly**.

### Project name format

The project name must contain **at least 5 underscore-delimited fields**. The 5th field (index 4) is extracted as the short name used in log filenames and output directory labels:

```
20260101_JGI_XX_000000_MYPROJECT_HILICZ_TESTXXXX
│         │   │  │      └── field[4]: short name (used in log/output filenames)
│         │   │  └── field[3]
│         │   └── field[2]
│         └── field[1]
└── field[0]: date
```

A minimal valid project name: `20260101_JGI_XX_000000_MYPROJECT`

> **Note:** This naming convention matches the NERSC LCMS project directory convention. If your project name does not follow this format, `metatlas2.sh run` will fail with a `ValueError` during path setup.

---

## Command-line usage

### Run directly

```bash
metatlas2.sh run \
    --config analysis.yaml \
    --project 20260101_JGI_XX_000000_MYPROJECT_HILICZ_TESTXXXX \
    [--rt-align-num 0] \
    [--analysis-num 0] \
    [--analysis-subset HILICZ-POS-ISTD-ISTDsEtc,HILICZ-POS-REF-EMA] \
    [--overwrite] \
    [--skip-rt-align] \
    [--skip-curation] \
    [--custom_analysis] \
    [--log-to-stdout]
```

### Submit as a Slurm job

```bash
metatlas2.sh submit \
    --config analysis.yaml \
    --project 20260101_JGI_XX_000000_MYPROJECT_HILICZ_TESTXXXX \
    [--rt-align-num 0] \
    [--analysis-num 0] \
    [--analysis-subset HILICZ-POS-ISTD-ISTDsEtc,HILICZ-POS-REF-EMA] \
    [--overwrite] \
    [--skip-rt-align] \
    [--skip-curation] \
    [--custom_analysis] \
    [--account m2650] \
    [--qos regular] \
    [--constraint cpu] \
    [--cpus 8] \
    [--mem 128G] \
    [--time 00:30:00]
```

The `submit` subcommand is NERSC only (on Dori, see [portable_hpc.md](portable_hpc.md#run-as-a-batch-job)). It writes a Slurm batch script to a temporary file and immediately calls `sbatch` on it from the login node; `sbatch` prints the job ID. The job's stdout/stderr go to `auto_id_slurm_<jobid>.log`/`.err` in the project output directory. To pin the job to a specific image, use the wrapper flag: `metatlas2.sh --image sha-a1b2c3d submit ...`. `--dev` does not apply to the batch job.

---

## Arguments

### Shared arguments (`run` and `submit`)

| Argument | Required | Default | Description |
|---|---|---|---|
| `--config` | Yes | — | The analysis YAML config file. On NERSC, a path (absolute, or relative to your current directory). Off NERSC, the file must be in `$METATLAS_DATA_DIR/configs/` and you pass only its name (e.g. `--config analysis.yaml`); see [portable_mode.md](portable_mode.md#config-files-are-passed-by-name). |
| `--project` | Yes | — | Project name. Must match the name of the raw data subdirectory under `$METATLAS_DATA_DIR/raw_data/<owner>/`. |
| `--rt-align-num` | No | `0` | RT alignment iteration number. Increment this to run a new alignment attempt while preserving previous results. |
| `--analysis-num` | No | `0` | Analysis iteration number. Increment to run multiple analysis passes under the same RT alignment. |
| `--analysis-subset` | No | None | Comma-separated list of `CHROM-POL-CATEGORY-NAME` entries to process (e.g. `HILICZ-POS-ISTD-ISTDsEtc,HILICZ-NEG-ISTD-ISTDsEtc`), matching the four `TARGETED_ANALYSES` keys (case-insensitive). RT alignment is also limited to the listed chromatographies. When omitted, all targeted analyses in the config are processed. |
| `--overwrite` | No | `False` | Overwrite the project database if it already exists during setup. |
| `--skip-rt-align` | No | `False` | Skip the RT Alignment stage. Reference atlases are copied into the project DB as RT-aligned without applying a model. |
| `--skip-curation` | No | `False` | Skip the manual curation GUI step after auto-identification. Applies automatic curation defaults and runs the analysis summary directly. |
| `--custom_analysis` | No | `False` | Mark this RTA/TGA as a custom analysis, the same as `GENERAL.custom_analysis: true`. It then appears on the Custom tab of the progress tracker instead of Targeted (see [progress_tracking.md](progress_tracking.md#custom-analyses)). `--custom-analysis` also works. |
| `--log-to-stdout` | No | `False` | Write log output to stdout in addition to the project log file (`run` only; ignored by `submit`). |

### Additional `submit`-only arguments

| Argument | Default | Description |
|---|---|---|
| `--account` | `m2650` | NERSC account/project to charge (e.g., `m1234`). |
| `--qos` | `regular` | Slurm QOS partition. |
| `--constraint` | `cpu` | Node constraint (e.g., `cpu` for Perlmutter CPU nodes). |
| `--cpus` | `8` | Number of CPUs to request. |
| `--mem` | `128G` | Memory to request (e.g. `64G`, `128G`). |
| `--time` | `00:30:00` | Wall-clock time limit (`HH:MM:SS`). If you use the --skip-curation flag, suggested to increase to 03:00:00 |

The Python CLI also has `--image`, `--output` and `--script-only`, but through `metatlas2.sh` they are set by the wrapper: `--image` is consumed as the wrapper flag (above), and `--output`/`--script-only` are always overridden so the wrapper can run `sbatch` on the host.

---

## Output directory structure

All outputs are written under a versioned directory derived from the project name and iteration numbers:

```
$METATLAS_DATA_DIR/projects/targeted_outputs/<owner>/<user>/<project_name>/
├── <project_name>.duckdb                          # Project database
├── <shortname>_RTA<N>_TGA<M>.log                 # Run log (<shortname> = 5th field of the project name)
└── RTA<rt_align_num>/
    ├── rt_alignment_results/                      # RT alignment model plots, diagnostics and
    │                                              #   CompoundAtlas__<CHROM>-<POL>-<NAME>-ALIGNED__<project>.csv
    └── TGA<analysis_num>/
        ├── auto_id_slurm_<jobid>.log              # Slurm stdout (submit mode only)
        ├── auto_id_slurm_<jobid>.err              # Slurm stderr (submit mode only)
        ├── CurationNotebook__<CHROM>-<POL>-<NAME>__<project>.ipynb  # One per targeted analysis
        ├── QueryNotebook__<project>.ipynb         # Parquet query notebook (one per RTA/TGA)
        └── <CHROM>-<POL>-<NAME>/                 # One subdirectory per targeted analysis
            ├── CompoundAtlas__<CHROM>-<POL>-<NAME>-AUTOIDED__<project>.csv  # after auto identification
            ├── CompoundAtlas__<CHROM>-<POL>-<NAME>-CURATED__<project>.csv   # after the summary
            └── (summary files, figures, CSVs)     # Written after running the Summary cell
```

> **Notebook naming:** Curation notebooks are named `CurationNotebook__{CHROM}-{POL}-{ATLAS_NAME}__{project_name}.ipynb`, where `CHROM` is the canonical chromatography (a `HILICZ` config key gives `HILIC`) and `ATLAS_NAME` is the 4th-level key from the `TARGETED_ANALYSES` config (e.g., `EMA`, `ISTDsEtc`). The `QueryNotebook__{project_name}.ipynb` is a single notebook per RTA/TGA run that spans all targeted analyses and is used for Parquet-based downstream queries (see [parquet_query.md](parquet_query.md)).

Incrementing `--rt-align-num` creates a new `RTA<N>/` branch; incrementing `--analysis-num` creates a new `TGA<N>/` subdirectory within that `RTA` branch.

---

## Config file: `analysis.yaml`

The analysis config drives all three workflow stages. It has four top-level sections: `GENERAL`, `GUI`, `RT_ALIGNMENT`, and `TARGETED_ANALYSES`.

```yaml
GENERAL:
  owner: <owner_name>           # jgi or egsb — output directory path and filename-parsing rules
  msms_refs_path:               # Optional: path to a custom .jsonl (JSON Lines) MS2 reference file
  msms_refs_db_filter:          # Optional: filter MS2 refs by database name (e.g. metatlas)
  gdrive_subfolder:             # Optional: Google Drive folder ID for uploads
  max_workers:                  # Optional: max parallel workers for data extraction
  custom_analysis: false        # Optional: true marks a custom analysis (Custom tab of the progress tracker)

GUI:
  gui_require_all_evaluated: false
  gui_max_ms2_markers: 500
  gui_lcmsruns_colors:
    ISTD: blue
    QC: orange
    EXCTRL: red
  note_options_overrides:       # Optional: override default MS1/MS2/other note options
    ms1_notes:
    ms2_notes:
    other_notes:

RT_ALIGNMENT:
  <CHROMATOGRAPHY>:
    ATLAS:
      tags: [<qc_tag>, <optional_second_tag>] # all tags required; [[<tag_a>], [<tag_b>]] for either; blank for every row; or: uid: <existing_qc_atlas_uid>
      polarity: <POS_or_NEG>
    PARAMS:
      ...

TARGETED_ANALYSES:
  <CHROMATOGRAPHY>:
    <POLARITY>:
      <ATLAS_CATEGORY>:          # ISTD, REF or QC
        <ATLAS_NAME>:
          ATLAS:
            tags: [<tag>, <optional_second_tag>] # all tags required; [[<tag_a>], [<tag_b>]] for either; blank for every row; or: uid: <existing_atlas_uid>
          PARAMS:
            ...
```

> **Note:** The `TARGETED_ANALYSES` section uses a **four-level hierarchy**: chromatography → polarity → atlas category → atlas name. The atlas category must be `ISTD`, `REF` or `QC` (case-insensitive); any other value is an error. The atlas name (e.g. `EMA`, `ISTDsEtc`) is free text and allows multiple named variants of the same category to coexist (e.g. different filtering parameters for the same atlas, or multiple reference atlases such as `REF/EMA` and `REF/NLDM`). The `--analysis-subset` flag uses the format `CHROM-POL-CATEGORY-NAME` (e.g. `HILIC-POS-ISTD-ISTDsEtc`; `HILIC` and `HILICZ` are both accepted).

Each `ATLAS` mapping must contain exactly one of `tags` or `uid`. Atlas tag selectors use exact tokens, and the configured chromatography and polarity further restrict the selection:

- **One tag or a flat list (AND):** `tags: [EMA, production]` selects only rows that have **every** listed tag (here, EMA compounds also tagged production).
- **A list of lists (OR):** `tags: [[ProtAA], [COCONUT]]` selects rows matching **any one** inner list. Each inner list is itself AND, so `tags: [[EMA, production], [ProtAA]]` selects rows with both EMA and production, plus all ProtAA rows. A row that matches more than one list is included once.

- **Blank (every row):** `tags:` with no value (or `tags: []`) selects every row of the centralized atlas sheet for the configured chromatography and polarity, with no tag filter. The project config snapshot records this as `tags: ["*"]`; `"*"` can also be written directly but cannot be combined with other tags.

Do not mix bare tags and lists at the same level (e.g. `[EMA, [ProtAA]]` is an error). For RT alignment, polarity is specified explicitly under `RT_ALIGNMENT.<CHROMATOGRAPHY>.ATLAS`. Setup records the selected tag(s) and resolved atlas UID in the project config snapshot. The curation notebook displays tags when used and always displays the input UID.

---

### `GENERAL` section

| Key | Type | Default | Description |
|---|---|---|---|
| `owner` | string | `jgi` | `jgi` or `egsb` (lowercased). Determines the raw data and output directory paths (`targeted_outputs/<owner>/<user>/<project>/`) and the filename rules used to [categorize runs](#lcms-file-categorization). |
| `msms_refs_path` | string | `null` | Path to a custom JSON Lines MS2 reference file (one object per line with `database`, `polarity` (`positive`/`negative`), `inchi_key`, `mz`, `intensities`). When set, it is used instead of the main database `msms_refs` table. |
| `msms_refs_db_filter` | string | `null` | Filter MS2 reference spectra by database name (e.g. `metatlas`). Applied to both file and database sources. |
| `gdrive_subfolder` | string | `null` | Google Drive folder ID for optional output uploads. |
| `max_workers` | int | `null` | Maximum number of parallel worker processes for data extraction. `null` uses 2 workers; values are capped at the CPU count. |
| `custom_analysis` | bool | `false` | `true` marks this RTA/TGA as a custom analysis, as does the `--custom_analysis` flag (either one is enough). The value is saved with the RTA/TGA's config, so curation and summary events from its notebooks are marked custom too. It only affects the [progress tracker](progress_tracking.md#custom-analyses). |

---

### `GUI` section

| Key | Type | Default | Description |
|---|---|---|---|
| `gui_require_all_evaluated` | bool | `true` | Require all compounds to have an MS2 note selection before the summary cell can run. |
| `gui_max_ms2_markers` | int | `500` | Maximum MS2 scan markers (triangles) drawn on the EIC plot per compound. Scans at the same RT (to 0.001 min) share one marker; if more distinct RTs fall in the plotted span, the best-scoring are drawn and a warning is logged. The MS2 spectrum panel is not capped: every scan in the RT window can be stepped through, best hit score first. |
| `gui_lcmsruns_colors` | dict | `{}` | Map from a filename substring (e.g. `ISTD`, `QC`) to a color. The first key found in a run's filename (case-insensitive) sets its trace color in the GUI and the summary identification figures; unmatched runs are gray. |
| `gui_width` | float | `null` | Optional GUI width override in inches. |
| `gui_height` | float | `null` | Optional GUI height override in inches. |
| `note_options_overrides` | dict | `{}` | Override default note options for `ms1_notes`, `ms2_notes`, or `other_notes`. |

---

### `RT_ALIGNMENT` section

One entry per chromatographic method. The tag selector must identify the QC compounds from the centralized atlas sheet, and polarity is required.

```yaml
RT_ALIGNMENT:
  HILICZ:
    ATLAS:
      tags: [QCv7]
      polarity: POS
    PARAMS:
      include_lcmsruns:
        - QC
      exclude_lcmsruns:
        - NEG
      use_existing_rt_alignment: false
      model_type: polynomial
      apply_model_to_min_max: true
      atlas_extra_time: 2.0
      ms1_mz_tolerance_ppm: 5.0
      ms1_min_peak_intensity: 0
      ms1_min_num_points: 0
      min_compounds_for_modeling: 2
      r2_threshold: 0.5
      exclude_inchikeys:
        - OVRNDRQMDRJTHS-ZEUBEQSHSA-N
      upload_to_gdrive: false
```

#### `RT_ALIGNMENT` PARAMS reference

| Parameter | Type | Default | Description |
|---|---|---|---|
| `include_lcmsruns` | list of strings | `["QC"]` | LCMS run categories to be used for alignment. See category method [below](#lcms-file-categorization). |
| `exclude_lcmsruns` | list of strings | `[]` | LCMS run categories to be excluded from alignment. See category method [below](#lcms-file-categorization). |
| `use_existing_rt_alignment` | bool | `false` | Set true to reuse atlases created from a previous alignment (matching RTA number), or false to create a new model and atlases from scratch. |
| `model_type` | string | `polynomial` | Type of RT correction model to use for atlas alignment. Options: `polynomial` (2nd-degree), `linear`, `median_offset`. All three models are always built and saved for comparison; this parameter selects which one is applied. |
| `apply_model_to_min_max` | bool | `true` | Apply the correction to `rt_min` and `rt_max` in addition to `rt_peak`. |
| `atlas_extra_time` | float | `2.0` | Time (min) added to atlas `rt_min`/`rt_max` for initial peak detection during alignment. |
| `ms1_mz_tolerance_ppm` | float | `5.0` | m/z tolerance for EIC extraction (ppm). |
| `ms1_min_peak_intensity` | float | `0.0` | Minimum peak intensity required for a compound to be included in model fitting. |
| `ms1_min_num_points` | int | `0` | Minimum number of MS1 data points required across the peak window. |
| `min_compounds_for_modeling` | int | `2` | Minimum number of compounds with observations needed before a model is fitted. |
| `r2_threshold` | float | `0.5` | Minimum expected R² of the selected model; a warning is logged if the fit falls below it. |
| `exclude_inchikeys` | list of strings | `[]` | InChIKeys of compounds to exclude from model fitting (e.g. compounds with erratic RT behaviour). |
| `upload_to_gdrive` | bool | `false` | Upload RT alignment results to Google Drive after completion. |
| `only_keep_data_in_feature` | bool | `true` | Only retain data points within the RT feature window (reduces memory usage). |
| `rt_peak_source` | string | `median` | Which observed RT peaks the model is fitted to: `min`, `median` or `max` across the QC files, or the name of a single QC file. |

---

### `TARGETED_ANALYSES` section

One entry per `CHROMATOGRAPHY / POLARITY / ATLAS_CATEGORY / ATLAS_NAME` combination. Under `ATLAS`, specify exactly one of `tags` or `uid`. Tags select corresponding compounds from the centralized atlas sheet; the resulting atlas is saved to the main database and referenced by UID downstream. A UID selects an existing main-database atlas directly.

```yaml
TARGETED_ANALYSES:
  HILICZ:
    POS:
      ISTD:
        ISTDsEtc:
          ATLAS:
            tags: [ISTDsEtc]
          PARAMS:
            include_lcmsruns:
            exclude_lcmsruns:
              data_extraction:
                - QC
                - NEG
              gui:
              id_sheet:
              chromatograms:
              id_plots:
              data_sheets:
            apply_alignment: true
            remove_unided_compounds: false
            remove_flagged_compounds: false
            only_keep_data_in_feature: false
            apply_istd_curation_to_ref: true
            apply_cross_polarity_curation: false
            suggested_min_conf: 0.75
            atlas_extra_time: 0.5
            extract_extra_time:
            ms1_min_peak_intensity: 0
            ms1_min_num_points: 0
            ms1_mz_tolerance_ppm: 5.0
            ms2_min_num_scans: 0
            ms2_min_precursor_intensity: 0
            ms2_min_score: 0
            ms2_min_matching_frags: 0
            ms2_mz_tolerance_ppm: 20.0
            ms2_frag_mz_tolerance: 0.05
            ms2_top_n_scans_per_compound_file:
            create_curation_notebooks: true
            upload_to_gdrive: false
            skip_outputs:
```

To use a custom atlas already added to the main database, replace `tags` with its UID:

```yaml
ATLAS:
  uid: <atlas-uid>
```

#### `TARGETED_ANALYSES` PARAMS reference

**Workflow flags**

| Parameter | Type | Default | Description |
|---|---|---|---|
| `apply_alignment` | bool | `true` | Apply the RT alignment correction to the atlas before data extraction. When `false`, the reference atlas is registered as RT-aligned without applying the model. |
| `create_curation_notebooks` | bool | `true` | Generate Jupyter notebooks for manual compound curation. |
| `remove_unided_compounds` | bool | `true` | Remove compounds with no MS1 signal during auto identification. |
| `remove_flagged_compounds` | bool | `true` | Remove compounds that were flagged as "remove" during manual GUI analysis. |
| `apply_istd_curation_to_ref` | bool | `true` | Apply ISTD curation decisions to the same compounds in `REF`-category analyses of the same polarity. |
| `apply_cross_polarity_curation` | bool | `true` | Apply curation decisions from one polarity to the same compound in the opposite polarity. |
| `upload_to_gdrive` | bool | `true` | Upload summary outputs to Google Drive after completion. |
| `skip_outputs` | list or null | `null` | Output types to skip during summary generation: `final_id_sheet`, `id_figures`, `eic_thumbnails`, `tic_thumbnails`, `compound_metric_plots`, `boxplots`, `data_sheets`, `best_ms2_hits_csv`, `peak_height_filtered_csv`, `log_fold_changes_csv`, `metabomap`, `analysis_parquet`, `targeted_analysis_readme`. |

**Run filtering**

`include_lcmsruns` and `exclude_lcmsruns` filter which LCMS runs are used at each step.

| Parameter | Type | Description |
|---|---|---|
| `include_lcmsruns` | list of strings | LCMS run categories to be included for data extraction. Applied globally across all steps. When `null`, all categories are included (`experimental`, `istd`, `exctrl`, `txctrl`, `refstd`, `injbl`, `qc`, `qc-c18qu`); use `exclude_lcmsruns.data_extraction` to drop e.g. QC runs. Categories are determined by substrings in filenames using the logic described in the section [below](#lcms-file-categorization). |
| `exclude_lcmsruns` | dict of lists | Per-step exclusion filters. Keys are `data_extraction`, `gui`, `id_sheet`, `chromatograms`, `id_plots`, `data_sheets`. Each value is a list of LCMS run categories to exclude at that step. A step left blank or omitted uses its default (see below); give a list to override it, or `[]` to exclude nothing. |

The `exclude_lcmsruns` step keys are:

| Step key | Default exclusions | Affected output |
|---|---|---|
| `data_extraction` | none | Which runs have EIC/MS2 data extracted. |
| `gui` | `INJBL` | Which runs are shown in the curation GUI and used for every GUI calculation: the measured RT/m/z, RT-bound suggestions and EIC traces computed when the curation container is created, values recomputed when the RT window is edited, and curation transferred from ISTD or opposite-polarity compounds. |
| `id_sheet` | `INJBL`, `REFSTD` | Which runs are used for the identification sheet (measured RT/m/z, `max_intensity`, best MS2 hit) and the best-MS2-hit fragment CSV. These are also the measured values stored with the curated atlas and in the parquet compound tables. |
| `chromatograms` | `INJBL` | Which runs are plotted in the EIC and TIC thumbnails. |
| `id_plots` | `INJBL`, `REFSTD` | Which runs are used for the identification figures (EICs, MS2 hits, measured RT/m/z in the info table) and for all compound metric plots (`compound_peak_heights.pdf`, `compound_rt_peaks.pdf`, boxplots). |
| `data_sheets` | `INJBL` | Which runs appear in the exported data sheets, and so in the filtered peak-height, log-fold-change and metabomap outputs built from them. |

Every step computes its measured values from its own runs only. The analysis parquet `compound_file` table keeps every extracted run and has a `file_type` column for filtering at query time.

**Measured RT and m/z**

Everywhere a compound's measured RT (`rt_peak`, `rt_measured`) or m/z (`mz`, `mz_measured`) is calculated, the same method is used:

1. For each run, within the active RT window: the peak height (maximum intensity), the RT of the highest-intensity point, and the intensity-weighted m/z centroid.
2. The measured RT and m/z are the means of those per-run RTs and centroids over the 3 runs with the highest peak heights (all runs if there are 3 or fewer). If the number of valid values differs from the number of valid peak heights, the mean of all valid values is used instead.

The active RT window depends on the stage: the extraction window and then the final (re-centred or suggested) bounds when the curation container is created, the analyst's bounds in the GUI, and the curated bounds in the summary.

**MS1 parameters**

| Parameter | Type | Default | Description |
|---|---|---|---|
| `ms1_mz_tolerance_ppm` | float | `5.0` | m/z tolerance for EIC extraction (ppm). |
| `atlas_extra_time` | float | `0.5` | Extra time (min) added to atlas `rt_min`/`rt_max` for the `in_feature` tag boundary. |
| `extract_extra_time` | float or null | `null` | Optional wider RT padding (min) used only for the HDF5 pre-filter step. When `null`, uses `atlas_extra_time`. |
| `ms1_min_peak_intensity` | float | `1e5` | Minimum peak intensity required for a compound to be retained. |
| `ms1_min_num_points` | int | `5` | Minimum number of MS1 data points required across the peak window. |
| `only_keep_data_in_feature` | bool | `false` | Only retain data points within the RT feature window. |
| `ms2_top_n_scans_per_compound_file` | int or empty | empty | Keep at most N MS2 scans per compound per file after hit detection, ranked by best hit score, then summed fragment intensity (which orders scans without hits). Leave empty to keep every scan. |
| `suggested_min_conf` | float | `0.75` | Minimum confidence threshold for auto-suggested RT bounds. |

**MS2 / identification parameters**

| Parameter | Type | Default | Description |
|---|---|---|---|
| `ms2_min_score` | float | `0.25` | Minimum cosine similarity score for an MS2 hit to be accepted. |
| `ms2_min_matching_frags` | int | `1` | Minimum number of matching fragment ions required. |
| `ms2_frag_mz_tolerance` | float | `0.05` | Fragment ion m/z tolerance (Da) for MS2 matching. |
| `ms2_mz_tolerance_ppm` | float | `20.0` | Precursor m/z tolerance (ppm) for MS2 scan matching. |
| `ms2_min_num_scans` | int | `1` | Minimum number of MS2 scans required for a compound to be retained. |
| `ms2_min_precursor_intensity` | float | `0.0` | Minimum precursor intensity for an MS2 scan to be used. |

**GUI parameters**

> **Note:** GUI parameters (`gui_require_all_evaluated`, `gui_max_ms2_markers`, `gui_lcmsruns_colors`) are set globally in the top-level `GUI` section of the config, not per-analysis. They can be overridden at runtime via the `OVERRIDE_PARAMS` cell in the curation notebook.

---

## LCMS File Categorization

Each run's category is taken from fields of its file name (underscore-separated; field numbers count from 1). The chosen field is split on `-`, and the pattern must appear as whole, consecutive segments (case-insensitive). Rules are checked in order and the first match wins; the rule set depends on `GENERAL.owner`.

| Owner | Order | Category | Field checked | Required segment(s) |
|---|---|---|---|---|
| `jgi` | 1 | `qc-c18qu` | run metadata (15) | `QC-C18QU` |
| `jgi` | 2 | `qc` | run metadata (15) | `QC` |
| `jgi` | 3 | `istd` | run metadata (15) | `ISTD` |
| `jgi` | 4 | `injbl` | run metadata (15) | `InjBl` |
| `jgi` | 5 | `exctrl` | sample name (13) | `ExCtrl` |
| `jgi` | 6 | `refstd` | sample number (12) | `RefStd` |
| `egsb` | 1–5 | `qc`, `istd`, `injbl`, `exctrl`, `txctrl` | sample name (13) | `QC`, `ISTD`, `InjBl`, `ExCtrl`, `TxCtrl` |
| `egsb` | 6 | `refstd` | sample number (12) | `RefStd` |
| both | last | `experimental` | — | no rule matched |

The category names used in `include_lcmsruns` and `exclude_lcmsruns` are case-insensitive and must match these labels exactly. `RT_ALIGNMENT` `include_lcmsruns`/`exclude_lcmsruns` and `exclude_lcmsruns.data_extraction` also accept the polarity tokens `POS`, `NEG` and `FPS`. RT alignment always drops files whose names contain `c18qu`.

## Typical workflows

### First run for a new project

```bash
# 1. Add the compounds you're trying to identify to the database, if necessary (usually not used unless new reference standards are curated)
metatlas2.sh add-compounds --input_csv compounds.csv

# 2. For tag selectors, confirm the tags select the intended rows in the shared centralized sheet.
#    For a custom atlas, first add it with `metatlas2.sh add-atlases` and set `ATLAS.uid`.

# 3. Run the full pre-curation workflow
metatlas2.sh run \
    --config analysis.yaml \
    --project 20260101_JGI_XX_000000_MYPROJECT_HILICZ_TESTXXXX \
    --rt-align-num 0 \
    --analysis-num 0 \
    [--other-flags]

```
### Re-running auto identification only, e.g., with new filtering parameters in the config YAML (skip alignment)

```bash
metatlas2.sh run \
    --config analysis.yaml \
    --project 20260101_JGI_XX_000000_MYPROJECT_HILICZ_TESTXXXX \
    --rt-align-num 0 \
    --analysis-num 1 \
    --skip-rt-align
```

### Running only a subset of atlases

```bash
metatlas2.sh run \
    --config analysis.yaml \
    --project 20260101_JGI_XX_000000_MYPROJECT_HILICZ_TESTXXXX \
    --rt-align-num 0 \
    --analysis-num 0 \
    --analysis-subset HILICZ-POS-ISTD-ISTDsEtc,HILICZ-POS-REF-EMA
```

### Skipping manual curation (automated pipeline only, passed directly to analysis summary)

```bash
metatlas2.sh run \
    --config analysis.yaml \
    --project 20260101_JGI_XX_000000_MYPROJECT_HILICZ_TESTXXXX \
    --rt-align-num 0 \
    --analysis-num 0 \
    --skip-curation
```

### Submitting to Slurm

```bash
metatlas2.sh submit \
    --config analysis.yaml \
    --project 20260101_JGI_XX_000000_MYPROJECT_HILICZ_TESTXXXX \
    --qos regular \
    --cpus 16 \
    --mem 128G \
    --time 00:30:00
```

---

## Notes

- Increment `--rt-align-num` whenever you want to redo the RT alignment from scratch while keeping previous results intact.
- Increment `--analysis-num` to run another auto-identification pass under the same RT alignment (e.g., with different MS2 thresholds).
- The `--analysis-subset` flag accepts `CHROM-POL-CATEGORY-NAME` entries separated by commas (e.g. `HILICZ-POS-REF-EMA,HILICZ-NEG-REF-EMA`). Each must match the chromatography, polarity, atlas-category and atlas-name keys of an entry in `TARGETED_ANALYSES` (case-insensitive); entries that match nothing are silently ignored.
- If `use_existing_rt_alignment: true` is set in the config, the RT alignment stage reads the previously generated RT-aligned atlases, even if `--skip-rt-align` is not passed.
- JupyterLab notebooks are generated in the `TGA<N>/<atlas_label>/` directory for manual curation analysis at the end of this workflow. Open them to manually curate identifications and export final results.
- The `--skip-curation` flag is useful for automated pipelines where manual review is not required. It applies default curation decisions (keeping all auto-identified compounds) and runs the analysis summary immediately after auto-identification.
- Each stage (setup, RT alignment, auto identification, curation, summary, upload) records its progress for the "Metabolomics_Tracking" sheet. Each RTA/TGA gets its own rows there. See [progress_tracking.md](progress_tracking.md).