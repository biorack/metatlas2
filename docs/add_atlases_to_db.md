# Adding Atlases to the Database

`metatlas2.sh add-atlases` reads atlas tables from TSV/CSV files (listed in a YAML config), validates them, and writes them as input atlases to the central metatlas DuckDB database.

Most analyses do not need this step. In an `analysis.yaml`, each `ATLAS` section selects its atlas in one of two ways:

- `tags`: rows from the shared master atlas Google Sheet are selected by tag, and project setup creates (or reuses) the atlas record in the main database. Edit the sheet rows and their tags (see [update_centralized_atlas_tags.md](update_centralized_atlas_tags.md)) to change what is selected. Tags work on NERSC only.
- `uid`: an atlas that already exists in the main database is used directly. Use `add-atlases` to create such an atlas for a custom compound list that is not in the sheet, or off NERSC, where tags are not available (see [portable_mode.md](portable_mode.md#atlases-use-uids-not-tags)).

---

## Prerequisites

Complete the one-time environment setup described in [initial_setup.md](initial_setup.md) before running this command. Compounds referenced by InChIKey should already be in the main database (see [add_compounds_to_db.md](add_compounds_to_db.md)); use `--custom` for rows whose InChIKey is not in the database. Each atlas input file (TSV or CSV) must contain at minimum the required columns described [below](#atlas-input-file-format).

---

## Command-line usage

```bash
metatlas2.sh add-atlases --config_path create_atlases.yaml
```

For analyst-defined compounds without database InChIKeys, add `--custom`:

```bash
metatlas2.sh add-atlases --config_path create_atlases.yaml --custom
```

The `metatlas2.sh` wrapper runs the command inside a container: Shifter on NERSC, Docker or Apptainer elsewhere. On NERSC, `--config_path` is an ordinary path (absolute, or relative to your current directory). Off NERSC, only `$METATLAS_DATA_DIR` is visible to the container: put the config file in `$METATLAS_DATA_DIR/configs/` and pass only its name (`--config_path create_atlases.yaml`), and give every atlas file it lists as an absolute path inside `$METATLAS_DATA_DIR`. See [portable_mode.md](portable_mode.md#config-files-are-passed-by-name).

The log is written to `$METATLAS_DATA_DIR/logs/add_atlases_to_db.log` and echoed to stdout.

### Arguments

| Argument | Required | Default | Description |
|---|---|---|---|
| `--config_path` | Yes | — | Path to the atlas YAML config file (see [below](#config-file-create_atlasesyaml); example: `configs/example_configs/atlases/jgi_production_atlases.yaml`). |
| `--custom` | No | Off | Allow atlas rows without a database-matching InChIKey. Rows with recognized keys continue to reference their existing compounds; missing or unrecognized keys are stored as unique custom compounds with blank InChIKeys. |

---

## Config file: `create_atlases.yaml`

The config file has a single top-level section, `ATLASES`, nested four levels deep:

```yaml
ATLASES:
  <CHROMATOGRAPHY>:          # e.g. HILICZ, C18
    <POLARITY>:              # POS or NEG
      <ATLAS_CATEGORY>:      # QC, ISTD or REF
        <ATLAS_NAME>:        # short free-text name, e.g. QCv7, ISTDsEtc, EMA
          path: /path/to/atlas_table.tsv
          desc: Human-readable short description of the atlas
```

| Level | Key | Description |
|---|---|---|
| 1 | Chromatography | The LC method (e.g. `HILICZ`, `C18`). Should match the chromatography keys used in `analysis.yaml`. |
| 2 | Polarity | `POS` (positive ion mode) or `NEG` (negative ion mode). |
| 3 | Atlas category | Must be `QC` (RT-alignment compounds), `ISTD` (internal standards) or `REF` (target/reference compounds such as EMA); case-insensitive. Any other value is an error. |
| 4 | Atlas name | Short free-text name stored as the atlas name (e.g. `QCv7`, `EMA`). Several names can sit under one category. |

Each atlas entry has two fields:

| Field | Required | Description |
|---|---|---|
| `path` | Yes (key must be present) | Absolute path to the atlas TSV/CSV file. If the value is empty (null), the entry is skipped. |
| `desc` | No | Short description stored in the database. |

### Example

```yaml
ATLASES:
  HILICZ:
    POS:
      QC:
        QCv7:
          path: /data/atlases/HILICZ/HILICZ_QCv7_POS.tsv
          desc: JGI QC compounds used for RT alignment
      ISTD:
        ISTDsEtc:
          path: /data/atlases/HILICZ/HILICZ_ISTD_POS.tsv
          desc: JGI internal standard compounds
      REF:
        EMA:
          path: /data/atlases/HILICZ/HILICZ_EMA_POS.tsv
          desc: JGI experimental metabolite compounds
        NLDM:
          path: /data/atlases/HILICZ/HILICZ_NLDM_POS.tsv
          desc: Second reference atlas, same category
    NEG:
      QC:
        QCv7:
          path:       # empty — skipped
```

---

## Atlas input file format

Each file must be a **tab-separated (TSV)** or **comma-separated (CSV)** table. Note: files with any extension other than `.csv` are read as TSV.

### Required columns

| Column | Description |
|---|---|
| `inchi_key` | Standard InChIKey identifier (e.g. `BPGDAMSIGCZZLK-UHFFFAOYSA-N`). Required unless `--custom` is used. |
| `label` | Canonical compound name used for display. |
| `rt_peak` | Expected retention time at peak apex (minutes). |
| `mz` | Expected precursor m/z value. |
| `adduct` | Ion adduct (e.g. `[M+H]+`, `[M-H]-`, `[M+NH4]+`). |

With `--custom`, the `inchi_key` column may be omitted or cells may be blank.
Nonblank keys found in the compounds table are still linked to those existing
compounds. A nonblank key that is not found is treated as keyless; each such
row receives its own compound record and UID. The other required atlas columns,
including `label`, remain required. Key-based metadata and MS/MS reference
lookups are skipped for rows with blank InChIKeys, while UID-based workflow
processing continues normally.

The optional `compound_name` column stores vendor-provided naming and does not
replace `label`. Legacy files with only `compound_name` use it as the label.

### Optional columns

If absent, defaults are applied automatically:

| Column | Default | Description |
|---|---|---|
| `rt_min` | `rt_peak − 0.5` | Lower RT bound for peak detection (minutes). |
| `rt_max` | `rt_peak + 0.5` | Upper RT bound for peak detection (minutes). |
| `mz_tolerance` | `5.0` | m/z tolerance in ppm. |

### Additional optional columns

These are stored in the database if present but are not required for validation:

| Column | Description |
|---|---|
| `inchi` | Full InChI string. |
| `smiles` | SMILES string. |
| `formula` | Molecular formula. |
| `mono_isotopic_molecular_weight` | Monoisotopic molecular weight (Da). |
| `identification_notes` | Notes about the compound's expected peak characteristics, displayed in the curation GUI. |
| `confidence` | Identification confidence level. |

---

## What the command does

1. Loads and validates the config file (`NewAtlasesConfig.from_yaml()`). An invalid atlas category, a missing `path` key, or an atlas file that does not exist stops the command before any database writes.
2. For each atlas entry with a non-empty `path`:
   a. Reads the TSV/CSV file and validates required columns.
   b. Applies default values for `rt_min`, `rt_max`, and `mz_tolerance` if absent.
   c. Constructs an `Atlas` object and validates it (checks for valid m/z and RT values, required adduct, etc.).
   d. Saves the atlas to the main DuckDB database.
   If one atlas fails, the error is logged and the remaining atlases are still processed.
3. Logs a summary line with each new atlas UID, name, and compound count.

---

## Retrieving atlas UIDs

After running the command, atlas UIDs are printed in log output like:

```
Created new atlas: QCv7 (UID: atlas-ipt-hilicz-pos-qc-qcv7-<user>-<yyyymmdd>-<32 hex characters>) - 42 compounds
```

Put the UID in an analysis config as `ATLAS: {uid: <atlas-uid>}`. To find UIDs later, use `get-atlases query` ([below](#looking-up-atlases-and-database-tables)).

---

## Related subcommands

### `add-msms-refs`: add MS/MS reference spectra

```bash
metatlas2.sh add-msms-refs --config_path msms_refs.yaml
```

The config lists one or more tab-separated metatlas `.tab` exports (example: `configs/example_configs/msms/jgi_production_msms_refs.yaml`):

```yaml
MSMS_REFS:
  - path: /path/to/msms_refs.tab
    database_filter: metatlas   # optional: import only rows whose `database` column matches
```

Each file is read by column name: `database`, `id`, `name`, `spectrum`, `precursor_mz`, `polarity`, `adduct`, `fragmentation_method`, `collision_energy`, `instrument`, `instrument_type`, `formula`, `exact_mass`, `inchi_key`, `inchi`, `smiles` (`id` is stored as `ref_id`; `formula`, `exact_mass`, `inchi` and `smiles` are not stored, since refs link to `compounds` by `inchi_key`; empty or `\N` means missing). `spectrum` is a list-of-lists literal, `[[mz, ...], [intensity, ...]]`. Fragments at or above `precursor_mz + 2.5` are dropped, and rows with an empty or unparsable spectrum are skipped. A missing source file is logged and skipped. The log is written to `$METATLAS_DATA_DIR/logs/add_msms_refs_to_db.log`.

### Looking up atlases and database tables

```bash
# List atlases in the main DB (all filters optional, case-insensitive partial matches)
metatlas2.sh get-atlases query --chromatography HILICZ --polarity POS --atlas_category QC

# Export atlases by UID to CSV
metatlas2.sh get-atlases fetch --atlas_uids UID1,UID2 --output_path /path/to/output_dir

# Export a whole main-DB table to CSV
metatlas2.sh get-db-table --table-name atlases --output_path /path/to/atlases.csv
```

| Command | Argument | Description |
|---|---|---|
| `get-atlases query` | `--chromatography`, `--polarity`, `--atlas_category`, `--atlas_name`, `--created_by` | Optional filters. Prints UID, name, chromatography, polarity, category, creator and date for each matching atlas. |
| `get-atlases fetch` | `--atlas_uids` (required) | Comma-separated atlas UIDs. |
| | `--output_path` | A `.csv` file (one UID), a comma-separated list of files (one per UID), or a directory (writes `<uid>.csv`). Default: `$HOME/<uid>.csv` (off NERSC: `$METATLAS_DATA_DIR/exports/<uid>.csv`). |
| `get-db-table` | `--table-name` (required) | Table to export; an unknown name lists the available tables. |
| | `--output_path` | Destination CSV. Default: `$HOME/<table_name>_export.csv` (off NERSC: `$METATLAS_DATA_DIR/exports/`). |
| all three | `--database_path` | Use a different DuckDB file instead of the main DB under `$METATLAS_DATA_DIR`. |

Off NERSC, an `--output_path` must be an absolute path inside `$METATLAS_DATA_DIR`; without one, files go to `$METATLAS_DATA_DIR/exports/`.

---

## Notes

- Only atlases with a non-empty `path` are processed; entries with null paths are skipped. This lets one config template cover all atlas inputs.
- By design, re-running the command with the same config creates new atlases with new UIDs. Atlases are not deduplicated; only compounds are.
- All atlases created by this command are stored with `atlas_stage = "INPUT"`.
