# Manual Curation and Analysis Summary

After running `metatlas2.sh run` (or `submit`), a Jupyter curation notebook is generated for each targeted analysis (when `create_curation_notebooks` is `true`, the default). Opening this notebook and running the cells sequentially launches an interactive curation GUI and — once curation is complete — runs all summary exports of the results.

---

## Step 1: Open the generated notebook

Curation notebooks are written to the `TGA<M>/` directory inside the project output directory:

```
$METATLAS_DATA_DIR/projects/targeted_outputs/<owner>/<user>/<project_name>/RTA<N>/TGA<M>/
    CurationNotebook__HILIC-POS-ISTDsEtc__<project_name>.ipynb
    CurationNotebook__HILIC-NEG-ISTDsEtc__<project_name>.ipynb
    QueryNotebook__<project_name>.ipynb
    ...
```

The notebook filename follows the pattern `CurationNotebook__{CHROM}-{POL}-{ATLAS_NAME}__{project_name}.ipynb`, where `ATLAS_NAME` is the 4th-level key from the `TARGETED_ANALYSES` config (e.g., `EMA`). One curation notebook is generated per targeted analysis entry. A single `QueryNotebook__<project_name>.ipynb` is also generated for Parquet-based downstream queries (see [parquet_query.md](parquet_query.md)).

Open the curation notebook in NERSC JupyterHub. The kernel is pre-set in the notebook metadata to the image the workflow ran with: **metatlas2 (latest)**, or **metatlas2 (<tag>)** if `metatlas2.sh --image <tag>` was used. If prompted to select a kernel, choose that one. If it is not listed, run `install_kernels.sh` from a NERSC terminal and refresh the JupyterHub page.
> **Note:** The metatlas2 kernels run inside a Shifter container, not on the NERSC host system. This means all Python packages and system libraries come from the container image, ensuring a consistent environment across all users. The container automatically mounts NERSC filesystems at the same paths, so your data files are directly accessible. For technical details about the containerized architecture, see [codebase_overview.md](codebase_overview.md#container-based-deployment). If you need to use the local repository to define the JupyterLab kernel (e.g., for development or to bypass a bug), select `metatlas2 (dev - local repo)` from the kernel dropdown.


The notebook has eight cells:

| Cell | Type | Purpose |
|---|---|---|
| 1 | Markdown | Header — project name, input atlas tags and UID |
| 2 | Code | Imports — loads required libraries and sets up logging |
| 3 | Markdown | "Step 0: Set Run Parameters" |
| 4 | Code | **Parameters cell** — `RUN_PARAMS`, `OVERRIDE_PARAMS` and `DB_ERR` |
| 5 | Markdown | "Step 1: Manual Curation GUI" |
| 6 | Code | **GUI cell** — launches the interactive curation Dash app |
| 7 | Markdown | "Step 2: Analysis Summary" |
| 8 | Code | **Summary cell** — exports all summary files after curation |

---

## Step 2: (Optional) Override parameters

The parameters cell contains both a `RUN_PARAMS` dictionary (pre-filled at notebook generation time — do not edit) and an `OVERRIDE_PARAMS` dictionary. Any parameter in `OVERRIDE_PARAMS` set to a non-`None` value will override the corresponding value from the analysis configuration file (e.g., `analysis.yaml`) for this GUI session only. Leave a parameter as `None` to use the config value.

The purpose of this cell is to further filter the results or update the GUI interface (e.g., increase `ms2_min_score` to be more strict, change `gui_lcmsruns_colors` to change LCMS run file color displays in MS1 plots) without having to rerun a new targeted analysis.

```python
OVERRIDE_PARAMS = {
    # Analysis parameters
    'ms1_min_peak_intensity':       None,  # current value: 100000.0
    'ms1_min_num_points':           None,  # current value: 5
    'ms2_min_score':                None,  # current value: 0.25
    'ms2_min_matching_frags':       None,  # current value: 1
    'remove_unided_compounds':      None,  # current value: True
    'remove_flagged_compounds':     None,  # current value: True
    'apply_istd_curation_to_ref':   None,  # current value: True
    'apply_cross_polarity_curation': None, # current value: True
    'upload_to_gdrive':             None,  # current value: True
    'skip_outputs':                 None,  # current value: None
    # GUI parameters
    'gui_width':                    None,
    'gui_height':                   None,
    'gui_require_all_evaluated':    None,  # current value: True
    'gui_max_ms2_markers':          None,  # current value: 500
    'gui_lcmsruns_colors':          None,  # current value: {'ISTD': 'blue', ...}
    'note_options_overrides':       None,
}
```

> **Note:** `apply_istd_curation_to_ref` (same name as the config key) controls whether ISTD curation decisions are propagated to the same compounds in `REF`-category analyses.

---

## Step 3: Run the GUI cell

Run the GUI cell. The Dash app launches in a background thread and a clickable link is displayed in the cell output:

```
▶ Open Dash App ↗
```

- **On NERSC JupyterHub:** The link is a JupyterHub proxy URL (e.g., `/user/<username>/proxy/8050/`; the app uses the first free port from 8050 upward). Click it to open the curation GUI in a new browser tab within your JupyterHub session.
- **Off NERSC, from `metatlas2.sh jupyter`:** The link is `http://localhost:<port>/` (8050, or the next free port up to 8069). On a laptop, click it. On Dori or another cluster, the port must also be in your SSH tunnel (see [portable_hpc.md](portable_hpc.md#7-curate-and-summarize)).

The GUI cell blocks until you click **Save & exit** in the GUI. Do not run the Summary cell until the GUI cell has finished executing.

---

## GUI layout

### Controls

| Element | Location | Description |
|---|---|---|
| **Save & exit** | Header, top right | Opens a confirmation dialog; confirming flushes all outstanding changes to the database and shuts down the Dash app. |
| **Hotkeys** / **Figure guide** | Header, top right | Show the active hotkey map and a guide to the plots. |
| Dropdown | Left panel | Select any compound by name or index. |
| **Identification notes** | Left panel | Identification note from the atlas, displayed for analyst reference. |
| **Analyst notes** | Left panel | Free-text note saved with the compound (not used in scoring). |
| **MS1 quality** | Left panel | Radio — set the MS1 evaluation outcome (see [below](#ms1-quality-options)). |
| **MS2 quality** | Left panel | Radio — score the MS2 match (see [below](#ms2-quality-options)). |
| **Other notes** | Left panel | Checklist (multi-select) — flag additional observations (see [below](#other-notes-options)). |
| **◀ Prev / Next ▶** | Toolbar under the MS1 plot | Navigate between compounds (hotkeys `j`/`k` or ←/→). |
| **Accept suggestions** | Toolbar under the MS1 plot | Set the RT bounds to the suggested bounds (hotkey `n`). Notes are not changed. |
| **Snap to isomer** | Toolbar under the MS1 plot | Cycle RT bounds to the next overlapping isomer's window (hotkey `m`). |
| **Prev MS2 / Next MS2** | Under the MS2 plot | Cycle through available MS2 scans for this compound (hotkeys `l`/`;` or ↑/↓). |

### Plots

| Plot | Description |
|---|---|
| **MS1 EIC** | Extracted ion chromatogram for the compound across all included LCMS runs. Vertical lines show the atlas RT peak (purple), the current RT bounds (green; solid = min, dashed = max, draggable), and the suggested RT bounds (orange; solid = min, dashed = max). Isomer windows are shaded (red if overlapping, otherwise blue) and MS2 scans are marked with triangles. Drag the green lines or use the hotkeys `a`, `s`, `d`, and `f` to adjust the peak window. |
| **MS2 Spectra** | Mirror plot of the current MS2 scan (query, top) against the best-matching reference spectrum (bottom). If no reference match exists, the raw MS2 spectrum is shown. If there are no MS2 scans in the RT window, the panel says so. |

---

The option lists below are the defaults for owner `jgi`. Owner `egsb` uses different option sets, and `note_options_overrides` can replace any of them; the in-GUI **Hotkeys** button always shows the active map.

## MS1 quality options

| Option | Hotkey | Meaning |
|---|---|---|
| `keep` | `p` | Compound peak is present and acceptable. |
| `remove` | `q` | No peak or peak is not usable — compound will be excluded from the post-curation atlas by default (can be kept with configuration parameter `remove_flagged_compounds` set to `False`). |

---

## MS2 quality options

| Option | Hotkey | Meaning |
|---|---|---|
| `no selection` | `0` | Not yet evaluated. |
| `-1.0, poor match, should remove` | `w` | MS2 hit is present but clearly incorrect — compound should be removed. |
| `0.0, no match or no MSMS collected` | `e` | No MS2 data or no library match. |
| `0.5, partial or putative match of fragments` | `r` | Some fragment ions match but confidence is limited. |
| `1.0, good match` | `t` | Strong library match. |
| `0.5, co-isolated precursor, partial match` | `y` | Co-isolated precursor resulting in a partial fragmentation match. |
| `1.0, co-isolated precursor, good match` | `u` | Co-isolated precursor resulting in a good fragmentation match. |
| `0.5, single ion match, no evidence` | `i` | Only one fragment matched (could be incorrect or precursor), but no additional evidence. |
| `1.0, single ion match, ISTD/ref evidence` | `o` | Only one fragment matched but supported by ISTD or reference standard evidence. |

---

## Other notes options

Any number of these can be selected.

| Option | Hotkey | Meaning |
|---|---|---|
| `unresolvable isomers` | `1` | Peak cannot be separated from a co-eluting isomer. |
| `poor peak shape` | `2` | Peak is detected but has poor chromatographic shape. |
| `potential rt shifting` | `3` | RT may be drifting across experiment. |
| `high ppm diff` | `4` | m/z error is higher than expected for this compound. |
| `noisy or high background` | `5` | MS1 EIC plot is noisy or background/blank is high. |
| `needs review` | `6` | Flag for further general review, usually accompanies a description in the analyst notes box. |
| `contains refstd files` | `7` | Reference standard runs are present for this compound. |

---

## Keyboard shortcuts

All hotkeys are active when focus is on the GUI page (not in a text input field).

| Key | Action |
|---|---|
| `j` / ← | Previous compound |
| `k` / → | Next compound |
| `n` | Accept suggested RT bounds |
| `m` | Snap to isomer |
| `l` / ↑ | Previous MS2 scan |
| `;` / ↓ | Next MS2 scan |
| `a` `s` / `d` `f` | Move rt_min / rt_max left or right |
| `p`, `q` | MS1 quality options |
| `0`, `w`–`o` | MS2 quality options |
| `1`–`7` | Other notes options |

---

## Adjusting RT bounds

Drag the green vertical RT-min and RT-max lines in the MS1 EIC plot to adjust the peak integration window, or use the hotkeys `a`, `s`, `d`, and `f` to move the rt_min left or right and rt_max left or right, respectively, by a default of 0.05 minutes per click. You can also use the `m` or `n` hotkeys to snap the rt_min and rt_max to the closest isomer and the suggested rt bounds (orange vertical lines), respectively. Changes are saved to the database automatically when you navigate to the next compound or click **Save & exit**.

---

## Step 4: Save & exit

Click **Save & exit** in the top-right corner of the GUI when curation is complete, then confirm in the "Save and exit?" dialog. This flushes all unsaved changes to the database, shuts down the Dash app server, and unblocks the GUI cell so it finishes executing. You can then safely close the browser tab and return to the notebook.

> **Important:** Always click **Save & exit** before running the Summary cell. The GUI cell does not finish executing until **Save & exit** is clicked — the Summary cell cannot be run while the GUI cell is still blocking. If any compound curation data could not be saved to the database (e.g., due to a database lock), a warning is printed in the cell output and the `DB_ERR` variable will be non-empty. Do **not** run the Summary cell if `DB_ERR` is non-empty — resolve the error first and re-curate the affected compounds. With `gui_require_all_evaluated: true` (the default), the GUI blocks moving to the next compound until MS1 and MS2 quality are selected, and the summary stops with an error if any compound still has an unset MS1 or MS2 note (MS2 is not required when MS1 is `remove`).

---

## Step 5: Run the Summary cell

Run the Summary cell after the GUI cell has finished executing. The Summary cell calls `wfs.run_analysis_summary()`, which:

1. Checks `DB_ERR` — if any compound curation data failed to save during the GUI session, the summary is aborted immediately with an error message listing the affected compounds.
2. Creates a post-curation (`MANUALLY_CURATED`) atlas from the analyst's accepted identifications.
3. Runs all summary export functions (described below).
4. Optionally uploads outputs to Google Drive (if `upload_to_gdrive: true` in the config). For JGI projects the cell then shows the Jira release template (chromatography, analysis, polarity and Drive link). The same text, for every owner, is in the hover note of the **Upload** cell of the analysis's row in the "Metabolomics_Tracking" sheet.
5. Changes group ownership of the project output folder to the shared `metatlas` group.

The GUI cell and the Summary cell record their outcome on the progress tracker:

- **Curation** is marked done after **Save & exit**, or failed if `DB_ERR` is non-empty.
- **Summary** and **Upload** are marked done or failed. Upload is `na` when `upload_to_gdrive` is off.

See [progress_tracking.md](progress_tracking.md).

All summary files are written to the analysis results output directory: `TGA<M>/<CHROM>-<POL>-<ATLAS_NAME>/`.

---

## Summary outputs

All files are written to the analysis results output directory (`TGA<M>/<CHROM>-<POL>-<ATLAS_NAME>/`) unless noted otherwise.

### Filename metadata

`<POL>_additional_info/<POL>_filenames_with_metadata.csv` lists the H5 runs matching the extraction
filters using the current filename classification, including runs without
detected MS1 signal. It records each filename, its reclassified `file_type`, its
`boxplot_group`, and the six data-sheet header labels. If classification rules
have changed, the listed runs can differ from those originally extracted. A
group can be listed even if it is omitted from boxplots (for example, QC groups)
or has no measured data. Existing files are preserved unless the summary is run
with overwrite enabled.

### Identification figures

**One PDF per compound** in `<POL>_identification_figures_with_msms_mirror_plots/`, named `<index>_<label>_<pol>_<adduct>_<mz>_<rt>.pdf`.

Each figure is a 3-row × 4-column layout:

```
┌─────────────────┬────────────────┬────────────────┬───────────┐
│ Best MS2 mirror │ 2nd best MS2   │ 3rd best MS2   │ Structure │  Row 1
├─────────────────┼────────────────┼────────────────┴───────────┤
│ EIC (linear)    │ EIC (log₁₀)    │ Compound info table        │  Row 2
├─────────────────┴────────────────┴────────────────────────────┤
│         Top-3 MS2 hit table                                   │  Row 3
└───────────────────────────────────────────────────────────────┘
```

- **Row 1:** Mirror plots for the top 3 MS2 hits (query spectrum above, reference below).
- **Row 1, column 4:** Molecular structure drawn from SMILES (RDKit); falls back to InChI, then InChIKey label.
- **Row 2:** EIC traces colour-coded by `gui_lcmsruns_colors`, and a table of theoretical vs. measured m/z and RT.
- **Row 3:** Metrics for the top 3 MS2 hits.

### EIC and TIC thumbnails

- EICs: **one PDF per compound** in each of `<POL>_additional_info/<POL>_compound_EIC_chromatograms_sharedY/` and `..._independentY/` (shared vs. independent y-axis scaling).
- TICs: `<POL>_additional_info/<POL>_sample_TIC_total_chromatograms_sharedY.pdf` and `..._independentY.pdf`.

### Compound metric plots

`<POL>_additional_info/<POL>_compound_peak_heights.pdf` and `<POL>_compound_rt_peaks.pdf`.

### Identification summary table

**One Excel file** named `FinalIdentifications__<CHROM>-<POL>-<ATLAS_NAME>__<project_name>.xlsx`.

One row per compound with the following column groups:

| Column group | Contents |
|---|---|
| Compound metadata | Name, formula, adduct, polarity, chromatography, InChIKey |
| Atlas reference values | Atlas m/z, atlas RT peak, atlas RT min/max |
| Best MS1 measurements | Best measured m/z, RT, ppm error, RT error |
| MS2 identification | Best cosine score, number of matching fragments, reference compound name |
| Quality scores | `msms_quality` (−1/0/0.5/1), `mz_quality` (0/0.5/1), `rt_quality` (0/0.5/1), `total_score` |
| MSI level | See [below](#msi-confidence-levels) |
| Curation notes | MS1 note, MS2 note, other note, analyst notes, identification notes |
| Overlapping compounds | Co-eluting / isobaric compounds detected in the same atlas |

### Boxplots

**One PDF per compound** in each of six folders — three metrics × two y-axis scales (linear and log₁₀):

| Folder | Metric |
|---|---|
| `<POL>_boxplot_peak_height/`, `<POL>_boxplot_peak_height_log/` | MS1 peak height |
| `<POL>_additional_info/<POL>_boxplot_rt_peak/`, `..._rt_peak_log/` | Measured RT peak |
| `<POL>_additional_info/<POL>_boxplot_mz_centroid/`, `..._mz_centroid_log/` | Measured m/z centroid |


### Quantitative data sheets

CSV files in `<POL>_data_sheets/`:

| File | Contents |
|---|---|
| `<POL>_peak_height.csv`, `<POL>_peak_area.csv`, `<POL>_rt_peak.csv`, `<POL>_rt_centroid.csv`, `<POL>_mz_peak.csv`, `<POL>_mz_centroid.csv` | Per-compound, per-run values |
| `<POL>_peak_height_filtered.csv`, `<POL>_peak_height_filter_summary.tsv` | Filtered peak heights and the filtering summary |
| `<POL>_group_mean_log_fold_changes.csv` | Log₂ fold changes computed from filtered peak heights |

### Best MS2 hit fragment ions CSV

**`<POL>_data_sheets/<POL>_best_ms2_hit_fragment_ions.csv`** — one row per compound, including compounds with no hits. Columns: `compound_id`, then for the top 3 hits from different files `hit_<n>_filename`, `hit_<n>_scan_rt`, `hit_<n>_mz_measured`, `hit_<n>_score`, `hit_<n>_spectrum`, `hit_<n>_mz_array`, `hit_<n>_intensity_array` (n = 1–3). Fragments below 1×10⁴ intensity are filtered out.

### Other files

`targeted_analysis_readme.txt` and the `CompoundAtlas__*-CURATED__*.csv` atlas export. Any output can be suppressed with the `skip_outputs` parameter.

### Metabomap

`TGA<M>/metabomap/merged_peak_heights.tsv` and `group_mean_log_fold_changes.tsv` — positive and negative mode merged. Owner `jgi` only, and only once the other polarity's `<POL>_peak_height_filtered.csv` exists.

### Analysis Parquet files

**Parquet output files** written to `$METATLAS_DATA_DIR/projects/parquet_outputs/` — unified compound-level and compound-file-level data in Parquet format for downstream programmatic analysis (owner `jgi` only). These can be queried using the `QueryNotebook__<project_name>.ipynb` notebook generated in the `TGA<M>/` directory (see [parquet_query.md](parquet_query.md)).

---

## MSI confidence levels

The identification summary table assigns `msi_level` from the MS2, m/z and RT quality scores:

| `msi_level` | Criteria |
|---|---|
| `REMOVE, INVALIDATED BY BAD MSMS MATCH` | MS2 quality = −1 |
| `putative` | Median of the available scores < 1, or no scores available |
| `Exceeds Level 1` | Total score = 3 |
| `Level 1` | Otherwise |

Individual quality score thresholds:

| Metric | Score 1.0 | Score 0.5 | Score 0.0 |
|---|---|---|---|
| **m/z** | ppm ≤ 5 or Δm/z ≤ 0.0015 Da | ppm ≤ 10 | ppm > 10 |
| **RT (C18, not lipid)** | RT error ≤ 0.25 min | RT error ≤ 0.5 min | RT error > 0.5 min |
| **RT (all other, e.g. HILIC)** | RT error ≤ 0.5 min | RT error ≤ 2.0 min | RT error > 2.0 min |
| **MS2** | From the MS2 quality selection (−1, 0, 0.5 or 1.0) | — | — |

---

## Skipping manual curation (automated pipeline)

If manual curation is not required, pass `--skip-curation` to `metatlas2.sh run` or `metatlas2.sh submit`. This applies automatic curation defaults and runs the analysis summary for every analysis immediately after auto-identification (a failure in one analysis is logged and the others continue):

- `ms1_notes` → `"keep"` (only where not already set)
- `ms2_notes` → `"0.5, curation skipped, putative match"` (only where not already set)
- `analyst_notes` → appends `"(manual curation skipped)"`
- the `gui_require_all_evaluated` check is skipped

The summary outputs are identical to the manual curation path. Curation notebooks are still written but need not be run.
